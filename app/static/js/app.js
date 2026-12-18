(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);

  const log = $('log');
  const form = $('form');
  const input = $('input');
  const replyingEl = $('replying');
  const replyAuthorEl = $('reply-author');
  const replyTextEl = $('reply-text');
  const replyCancel = $('reply-cancel');

  const sendBtn = $('send');
  const nextBtn = $('next');
  const exitBtn = $('exit');

  const statusEl = $('status');
  const dot = $('dot');
  const ticker = $('ticker');

  const TYPING_SEND_MS = 2000;
  const TYPING_HIDE_MS = 3000;
  const CONFIRM_MS = 3000;
  const STATS_MS = 4000;

  const BASE_TITLE = 'OnlineWStrangers';

  const TIPS = [
    'Say hi. There is a real person on the other side.',
    'You can hit Next any time, no hard feelings.',
    'Keep it kind. Strangers remember tone, not names.',
    'Do not share anything you would not shout in a cafe.',
    'You can reply to a specific message by swiping right on it.',
    'You can react to a message by tapping the ☺ button.',
    'You can copy a message by tapping the ⧉ button.',
    'Be respectful. Harassment will get you blocked.',
  ];

  let ws = null;
  let paired = false;
  let leaving = false;
  let restrictionMessage = '';

  let lastTypingSent = 0;
  let typingEl = null;

  let hideTimer = null;
  let confirmTimer = null;
  let statsTimer = null;

  let msgId = 0;
  let unread = 0;
  const messageNodes = new Map();
  const messageTexts = new Map();
  const messageReactions = new Map();
  let replyTarget = null;
  let messageKey = Date.now().toString(36) + '-' + Math.random().toString(36).slice(2);

  const wsUrl = () =>
    (location.protocol === 'https:' ? 'wss://' : 'ws://') +
    location.host + '/ws';

  const clock = () =>
    new Date().toLocaleTimeString([], {
      hour: '2-digit',
      minute: '2-digit'
    });

  /* ---------- MOBILE VIEWPORT / KEYBOARD ---------- */

  let viewportFrame = 0;
  let wasAtBottomBeforeResize = true;

  function isNearBottom() {
    return log.scrollHeight - log.scrollTop - log.clientHeight < 100;
  }

  function syncViewport() {
    const vv = window.visualViewport;

    const height = vv ? vv.height : window.innerHeight;
    const top = vv ? vv.offsetTop : 0;

    document.documentElement.style.setProperty(
      '--app-height',
      Math.max(0, Math.round(height)) + 'px'
    );

    document.documentElement.style.setProperty(
      '--app-top',
      Math.max(0, Math.round(top)) + 'px'
    );
  }

  function handleViewportChange() {
    wasAtBottomBeforeResize = isNearBottom();

    cancelAnimationFrame(viewportFrame);
    syncViewport();

    viewportFrame = requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        if (wasAtBottomBeforeResize || document.activeElement === input) {
          scrollDown(false);
        }
      });
    });
  }

  syncViewport();

  window.addEventListener('resize', handleViewportChange, { passive: true });
  window.addEventListener('orientationchange', handleViewportChange, { passive: true });

  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', handleViewportChange, { passive: true });
    window.visualViewport.addEventListener('scroll', handleViewportChange, { passive: true });
  }

  /* ---------- LIVE TICKER ---------- */

  const nf = new Intl.NumberFormat();

  const STAT_FIELDS = {
    online: 's-online',
    chatting: 's-chatting',
    waiting: 's-waiting',
    messages_per_minute: 's-rate',
    messages_total: 's-total',
  };

  function setStat(id, value) {
    const el = $(id);
    const text = nf.format(Number(value) || 0);

    if (el.textContent === text) return;

    el.textContent = text;
    el.classList.remove('bump');
    void el.offsetWidth;
    el.classList.add('bump');
  }

  async function pullStats() {
    try {
      const r = await fetch('/api/stats', { cache: 'no-store' });
      if (!r.ok) throw new Error('Stats request failed');

      const s = await r.json();

      for (const [key, id] of Object.entries(STAT_FIELDS)) {
        setStat(id, s[key] ?? 0);
      }

      ticker.classList.remove('stale');
    } catch {
      ticker.classList.add('stale');
    }
  }

  /* ---------- LOG HELPERS ---------- */

  function setStatus(text, state) {
    statusEl.textContent = text;
    dot.dataset.state = state;
  }

  function scrollDown(smooth = true) {
    log.scrollTo({
      top: log.scrollHeight,
      behavior: smooth && !window.matchMedia('(prefers-reduced-motion: reduce)').matches
        ? 'smooth'
        : 'auto'
    });
  }

  function append(el) {
    if (typingEl) {
      log.insertBefore(el, typingEl);
    } else {
      log.appendChild(el);
    }

    scrollDown();
    return el;
  }

  function addNotice(text) {
    const el = document.createElement('div');
    el.className = 'notice';
    el.textContent = text;
    append(el);
  }

  function addWaitingCard() {
    const el = document.createElement('div');
    el.className = 'waiting-card';

    const radar = document.createElement('div');
    radar.className = 'radar';

    for (let i = 0; i < 3; i++) {
      radar.appendChild(document.createElement('i'));
    }

    const heading = document.createElement('h2');
    heading.textContent = 'Looking for someone to talk to';

    const paragraph = document.createElement('p');
    paragraph.textContent = TIPS[Math.floor(Math.random() * TIPS.length)];

    el.append(radar, heading, paragraph);
    append(el);
  }

  const REACTION_EMOJI = ['❤️', '😂', '👍', '😮', '😢'];

  function setReply(id) {
    if (!paired || !messageTexts.has(id)) return;
    replyTarget = id;
    const bubble = messageNodes.get(id);
    replyAuthorEl.textContent = bubble.classList.contains('mine') ? 'you' : 'stranger';
    replyTextEl.textContent = messageTexts.get(id);
    replyingEl.hidden = false;
    input.focus({ preventScroll: true });
  }

  function clearReply() {
    replyTarget = null;
    replyingEl.hidden = true;
    replyAuthorEl.textContent = '';
    replyTextEl.textContent = '';
  }

  function getReactions(id) {
    if (!messageReactions.has(id)) messageReactions.set(id, { mine: null, theirs: null });
    return messageReactions.get(id);
  }

  function renderReactions(id) {
    const bubble = messageNodes.get(id);
    if (!bubble) return;

    const row = bubble.closest('.message-row');
    const list = row.querySelector('.reaction-list');
    const state = getReactions(id);
    const stick = isNearBottom();
    list.textContent = '';

    for (const emoji of REACTION_EMOJI) {
      const count = Number(state.mine === emoji) + Number(state.theirs === emoji);
      if (!count) continue;

      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'reaction-chip' + (state.mine === emoji ? ' selected' : '');
      chip.textContent = count > 1 ? emoji + ' ' + count : emoji;
      chip.setAttribute('aria-label', emoji + ', ' + count + ' reactions');
      chip.addEventListener('click', () => toggleReaction(id, emoji));
      list.appendChild(chip);
    }

    list.hidden = !list.childElementCount;

    row.querySelectorAll('.msg-picker [data-emoji]').forEach((button) => {
      button.setAttribute('aria-pressed', String(button.dataset.emoji === state.mine));
    });

    if (stick) scrollDown(false);
  }

  // One reaction per person: a new emoji replaces the old, the same one removes it.
  function toggleReaction(id, emoji) {
    if (!paired || !messageNodes.has(id)) return;

    const state = getReactions(id);
    const active = state.mine !== emoji;
    if (!send({ type: 'reaction', message_id: id, emoji, active })) return;

    state.mine = active ? emoji : null;
    renderReactions(id);
  }

  function closePickers(except) {
    log.querySelectorAll('.message-row.picker-open').forEach((row) => {
      if (row !== except) row.classList.remove('picker-open', 'below');
    });
  }

  function openPicker(row) {
    if (!paired) return;
    closePickers(row);
    const space = row.getBoundingClientRect().top - log.getBoundingClientRect().top;
    row.classList.toggle('below', space < 52);
    row.classList.add('picker-open');
  }

  // Copies text and says whether it worked. The modern clipboard API only
  // exists on https pages (and localhost), so fall back to the old method.
  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch {
        /* fall through to the fallback below */
      }
    }

    const previous = document.activeElement;
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.setAttribute('aria-hidden', 'true');
    area.style.cssText =
      'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;font-size:16px;';
    document.body.appendChild(area);

    let ok = false;
    try {
      area.select();
      area.setSelectionRange(0, text.length);
      ok = document.execCommand('copy');
    } catch {
      ok = false;
    }

    area.remove();
    if (previous && previous.focus) previous.focus({ preventScroll: true });
    return ok;
  }

  function toolButton(label, text, onClick) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = text;
    button.title = label;
    button.setAttribute('aria-label', label);
    button.addEventListener('click', onClick);
    return button;
  }

  /* ---------- MESSENGER-STYLE REPLY REFERENCE ---------- */

  // Small curved reply arrow shown next to the "replied to" line.
  function replyIcon() {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');

    const path = document.createElementNS(ns, 'path');
    path.setAttribute('d', 'M10 9V5l-7 7 7 7v-4.1c5 0 8.5 1.6 11 5.1-1-5-4-10-11-11z');
    svg.appendChild(path);

    return svg;
  }

  function replyLabelText(fromMe, targetIsMine) {
    if (fromMe) {
      return targetIsMine ? 'You replied to yourself' : 'You replied to Stranger';
    }
    return targetIsMine ? 'Stranger replied to you' : 'Stranger replied to themselves';
  }

  // Builds the label and the quoted bubble that sit above a reply.
  // Returns null when the message being replied to is not known.
  function buildReplyRef(replyTo, fromMe) {
    if (!replyTo || !messageTexts.has(replyTo)) return null;

    const targetIsMine = messageNodes.get(replyTo).classList.contains('mine');

    const ref = document.createElement('div');
    ref.className = 'reply-ref';

    const label = document.createElement('div');
    label.className = 'reply-label';
    const labelText = document.createElement('span');
    labelText.textContent = replyLabelText(fromMe, targetIsMine);
    label.append(replyIcon(), labelText);

    const quote = document.createElement('div');
    quote.className = 'reply-quote';
    const quoted = document.createElement('span');
    quoted.className = 'reply-quote-text';
    quoted.textContent = messageTexts.get(replyTo);
    quote.appendChild(quoted);

    ref.append(label, quote);
    return ref;
  }

  function addMessage(text, mine, messageId, replyTo, clientId) {
    const side = mine ? 'mine' : 'theirs';
    const row = document.createElement('div');
    row.className = 'message-row ' + side;
    row.dataset.time = clock();

    const wrap = document.createElement('div');
    wrap.className = 'bubble-wrap';

    const bubble = document.createElement('div');
    bubble.className = 'bubble ' + side;
    bubble.dataset.time = clock();
    if (Number.isInteger(clientId)) bubble.dataset.id = String(clientId);

    // The quoted message lives above the bubble, not inside it.
    const replyRef = buildReplyRef(replyTo, mine);
    if (replyRef) row.classList.add('has-reply');

    const body = document.createElement('div');
    body.className = 'message-text';
    body.textContent = text;
    bubble.appendChild(body);
    wrap.appendChild(bubble);

    const reactions = document.createElement('div');
    reactions.className = 'reaction-list';
    reactions.hidden = true;

    if (replyRef) row.appendChild(replyRef);
    row.append(wrap, reactions);

    if (messageId) {
      const tools = document.createElement('div');
      tools.className = 'msg-tools';
      tools.append(
        toolButton('React', '☺', () => {
          if (row.classList.contains('picker-open')) closePickers();
          else openPicker(row);
        }),
        toolButton('Reply', '↩', () => setReply(messageId))
      );

      const picker = document.createElement('div');
      picker.className = 'msg-picker';
      picker.setAttribute('role', 'group');
      picker.setAttribute('aria-label', 'Message actions');

      for (const emoji of REACTION_EMOJI) {
        const button = toolButton('React with ' + emoji, emoji, () => {
          toggleReaction(messageId, emoji);
          closePickers();
        });
        button.dataset.emoji = emoji;
        button.setAttribute('aria-pressed', 'false');
        picker.appendChild(button);
      }

      picker.appendChild(toolButton('Reply', '↩', () => {
        closePickers();
        setReply(messageId);
      }));
      const copyButton = toolButton('Copy', '⧉', async () => {
        const ok = await copyText(text);

        // Show the result for a moment so the tap clearly did something
        copyButton.textContent = ok ? '✓' : '✕';
        copyButton.setAttribute('aria-label', ok ? 'Copied' : 'Copy failed');

        setTimeout(() => {
          closePickers();
          copyButton.textContent = '⧉';
          copyButton.setAttribute('aria-label', 'Copy');
        }, 800);
      });
      picker.appendChild(copyButton);

      wrap.append(tools, picker);
      addGestures(row, [bubble, replyRef].filter(Boolean), messageId);
    }

    const now = Date.now();
    const last = [...log.querySelectorAll('.message-row')].pop();
    const gap = last ? now - Number(last.dataset.sent) : 0;
    row.dataset.sent = now;

    if (gap >= 10 * 60 * 1000) {
      const stamp = document.createElement('div');
      stamp.className = 'time-separator';
      stamp.textContent = row.dataset.time;
      append(stamp);
    }

    append(row);

    // Group quick back-to-back messages from the same person.
    // A reply starts its own group so its quoted bubble has room.
    if (!replyRef && last && last === row.previousElementSibling &&
        last.classList.contains(side) && gap < 60 * 1000) {
      last.classList.add('has-next');
      row.classList.add('has-prev');
      scrollDown();
    }

    if (messageId) {
      messageNodes.set(messageId, bubble);
      messageTexts.set(messageId, text);
    }
  }

  // Touch: long-press opens the picker, swipe right replies.
  // The gesture can start on the bubble or on the quoted bubble above it,
  // and the whole row (quote, bubble, reactions) slides together.
  function addGestures(row, targets, messageId) {
    let timer = null;
    let start = null;
    let touch = false;

    const reset = () => {
      clearTimeout(timer);
      start = null;
      row.style.transform = '';
    };

    const onDown = (event) => {
      touch = event.pointerType !== 'mouse';
      if (!touch) return;
      reset();
      start = { x: event.clientX, y: event.clientY };
      timer = setTimeout(() => {
        start = null;
        openPicker(row);
        if (navigator.vibrate) navigator.vibrate(12);
      }, 430);
    };

    const onMove = (event) => {
      if (!start) return;
      const dx = event.clientX - start.x;
      const dy = event.clientY - start.y;
      if (Math.abs(dx) > 10 || Math.abs(dy) > 10) clearTimeout(timer);
      row.style.transform = dx > 10 && Math.abs(dy) < 42
        ? 'translateX(' + Math.min(dx, 64) + 'px)'
        : '';
    };

    const onUp = (event) => {
      const swiped = start &&
        event.clientX - start.x > 58 &&
        Math.abs(event.clientY - start.y) < 42;
      reset();
      if (swiped) setReply(messageId);
    };

    const onContext = (event) => {
      if (touch) event.preventDefault();
    };

    for (const target of targets) {
      target.addEventListener('pointerdown', onDown);
      target.addEventListener('pointermove', onMove, { passive: true });
      target.addEventListener('pointerup', onUp);
      target.addEventListener('pointercancel', reset);
      target.addEventListener('contextmenu', onContext);
    }
  }

  document.addEventListener('pointerdown', (event) => {
    closePickers(event.target.closest('.message-row'));
  });

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closePickers();
  });

  function clearLog() {
    log.textContent = '';
    typingEl = null;
    messageNodes.clear();
    messageTexts.clear();
    messageReactions.clear();
    clearReply();
    clearTimeout(hideTimer);
  }

  function showTyping() {
    if (!typingEl) {
      typingEl = document.createElement('div');
      typingEl.className = 'bubble typing';
      typingEl.setAttribute('aria-label', 'Stranger is typing');

      for (let i = 0; i < 3; i++) {
        typingEl.appendChild(document.createElement('i'));
      }
    }

    log.appendChild(typingEl);
    scrollDown();

    clearTimeout(hideTimer);
    hideTimer = setTimeout(hideTyping, TYPING_HIDE_MS);
  }

  function hideTyping() {
    clearTimeout(hideTimer);

    if (typingEl) {
      typingEl.remove();
      typingEl = null;
    }
  }

  function markFailed(id) {
    if (!Number.isInteger(id)) return;

    const el = log.querySelector(
      '.bubble.mine[data-id="' + id + '"]'
    );

    if (el) {
      el.classList.add('failed');
      el.closest('.message-row').classList.add('failed');
    }
  }

  /* ---------- NEXT BUTTON ---------- */

  function resetNext() {
    clearTimeout(confirmTimer);
    nextBtn.classList.remove('danger');
    nextBtn.textContent = 'Next';
  }

  function armNext() {
    nextBtn.classList.add('danger');
    nextBtn.textContent = 'Sure?';
    confirmTimer = setTimeout(resetNext, CONFIRM_MS);
  }

  function setPaired(value) {
    resetNext();

    paired = value;
    if (!value) clearReply();
    input.disabled = !value;
    sendBtn.disabled = !value;

    input.placeholder = value
      ? 'Type a message…'
      : 'Waiting for a stranger…';

    /*
      Do not autofocus on touch devices.
      Opening the keyboard automatically can shrink/jump the viewport
      and hide the initial chat messages.
    */
    if (value && !window.matchMedia('(pointer: coarse)').matches) {
      input.focus();
    }
  }

  /* ---------- UNREAD MESSAGES ---------- */

  function bumpUnread() {
    if (!document.hidden) return;

    unread += 1;
    document.title = '(' + unread + ') ' + BASE_TITLE;
  }

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) {
      unread = 0;
      document.title = BASE_TITLE;
      pullStats();
    }
  });

  /* ---------- INCOMING FRAMES ---------- */

  function handleSystem(f) {
    switch (f.event) {
      case 'waiting':
        clearLog();
        setPaired(false);
        setStatus('Looking for a stranger…', 'waiting');
        addWaitingCard();
        break;

      case 'connected':
        clearLog();
        setPaired(true);
        setStatus('Chatting with a stranger', 'connected');
        addNotice(f.text || 'You are now connected.');
        break;

      case 'partner_left':
        hideTyping();
        setPaired(false);
        setStatus('Stranger left. Press Next to find someone new.', 'left');
        addNotice(f.text || 'The stranger left the chat.');
        break;

      case 'rate_limited':
        markFailed(f.id);
        addNotice(f.text || 'You are sending messages too quickly.');
        break;

      case 'moderation_warning':
        if (!f.delivered) markFailed(f.id);
        addNotice(f.text || 'Please keep the chat respectful.');
        break;

      case 'restricted':
        if (!f.delivered) markFailed(f.id);
        restrictionMessage = f.text || 'You are temporarily blocked from chatting.';
        break;

      default:
        addNotice(f.text || 'Something went wrong.');
    }
  }

  function handleFrame(f) {
    if (f.type === 'msg') {
      hideTyping();
      addMessage(
        String(f.text ?? ''),
        false,
        typeof f.message_id === 'string' ? f.message_id : undefined,
        typeof f.reply_to === 'string' ? f.reply_to : undefined
      );
      bumpUnread();
    } else if (f.type === 'reaction') {
      if (!messageNodes.has(f.message_id) || !REACTION_EMOJI.includes(f.emoji) ||
          typeof f.active !== 'boolean') return;

      const state = getReactions(f.message_id);
      const actor = f.actor === 'mine' ? 'mine' : 'theirs';

      if (f.active) state[actor] = f.emoji;
      else if (state[actor] === f.emoji) state[actor] = null;

      renderReactions(f.message_id);
    } else if (f.type === 'typing') {
      if (paired) showTyping();
    } else if (f.type === 'system') {
      handleSystem(f);
    }
  }

  /* ---------- WEBSOCKET ---------- */

  function send(obj) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(obj));
      return true;
    }
    return false;
  }

  function onClosed(code) {
    const kicked = code === 1008;
    const restricted = Boolean(restrictionMessage);

    hideTyping();
    setPaired(false);

    setStatus(
      leaving
        ? 'You left the chat'
        : restricted
          ? 'Chat restricted'
          : kicked
          ? 'Disconnected: too many messages'
          : 'Disconnected',
      leaving ? 'left' : 'off'
    );

    if (!leaving) {
      addNotice(
        restricted
          ? restrictionMessage
          : kicked
          ? 'You were disconnected for sending messages too fast.'
          : 'Connection lost.'
      );
    }

    restrictionMessage = '';
    nextBtn.textContent = 'New chat';
    nextBtn.disabled = false;
    exitBtn.disabled = true;
    input.placeholder = 'Press New chat to start';

    ws = null;
  }

  function connect() {
    leaving = false;
    restrictionMessage = '';

    clearLog();
    setPaired(false);
    setStatus('Connecting…', 'waiting');

    nextBtn.textContent = 'Next';
    nextBtn.disabled = true;
    exitBtn.disabled = true;

    let sock;

    try {
      sock = new WebSocket(wsUrl());
    } catch {
      setStatus('Unable to connect', 'off');
      nextBtn.textContent = 'Retry';
      nextBtn.disabled = false;
      addNotice('Could not create a WebSocket connection.');
      return;
    }

    ws = sock;

    sock.onopen = () => {
      if (sock !== ws) return;
      nextBtn.disabled = false;
      exitBtn.disabled = false;
    };

    sock.onmessage = (e) => {
      if (sock !== ws) return;

      let f;
      try {
        f = JSON.parse(e.data);
      } catch {
        return;
      }

      handleFrame(f);
    };

    sock.onerror = () => {
      if (sock === ws) {
        setStatus('Connection error', 'off');
      }
    };

    sock.onclose = (e) => {
      if (sock === ws) onClosed(e.code);
    };
  }

  function exitChat() {
    leaving = true;
    send({ type: 'exit' });
  }

  /* ---------- USER ACTIONS ---------- */

  nextBtn.addEventListener('click', () => {
    if (!(ws && ws.readyState === WebSocket.OPEN)) {
      connect();
      return;
    }

    if (paired && !nextBtn.classList.contains('danger')) {
      armNext();
      return;
    }

    resetNext();
    send({ type: 'next' });
  });

  exitBtn.addEventListener('click', exitChat);

  form.addEventListener('submit', (e) => {
    e.preventDefault();

    const text = input.value.trim();
    if (!text) return;

    input.value = '';
    lastTypingSent = 0;

    if (text === '/next') {
      send({ type: 'next' });
      return;
    }

    if (text === '/exit') {
      exitChat();
      return;
    }

    if (!paired) return;

    const id = ++msgId;
    const messageKeyId = messageKey + '-' + id;
    const replyTo = replyTarget;

    if (send({
      type: 'msg',
      text,
      id,
      message_id: messageKeyId,
      ...(replyTo ? { reply_to: replyTo } : {})
    })) {
      addMessage(text, true, messageKeyId, replyTo, id);
    } else {
      addMessage(text, true, messageKeyId, replyTo, id);
      markFailed(id);
    }

    clearReply();
    input.focus({ preventScroll: true });
  });

  replyCancel.addEventListener('click', clearReply);

  input.addEventListener('input', () => {
    if (!paired || !input.value.trim()) return;

    const now = Date.now();

    if (now - lastTypingSent >= TYPING_SEND_MS) {
      lastTypingSent = now;
      send({ type: 'typing' });
    }
  });

  input.addEventListener('focus', () => {
    /*
      Wait for the mobile keyboard animation to begin, then keep the
      newest messages visible without scrolling the whole document.
    */
    setTimeout(() => {
      syncViewport();
      scrollDown(false);
    }, 250);
  });

  /* ---------- INITIALIZATION ---------- */

  pullStats();

  statsTimer = setInterval(() => {
    if (!document.hidden) pullStats();
  }, STATS_MS);

  connect();

  window.addEventListener('pagehide', () => {
    clearInterval(statsTimer);
    clearTimeout(hideTimer);
    clearTimeout(confirmTimer);
    cancelAnimationFrame(viewportFrame);
  });
})();