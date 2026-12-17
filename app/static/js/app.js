(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);

  const log = $('log');
  const form = $('form');
  const input = $('input');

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

  const BASE_TITLE = 'AnonChat';

  const TIPS = [
    'Say hi. There is a real person on the other side.',
    'You can hit Next any time, no hard feelings.',
    'Keep it kind. Strangers remember tone, not names.',
    'Do not share anything you would not shout in a cafe.',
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

  function addMessage(text, mine, id) {
    const el = document.createElement('div');

    el.className = 'bubble ' + (mine ? 'mine' : 'theirs');
    el.dataset.time = clock();

    if (id !== undefined) {
      el.dataset.id = String(id);
    }

    el.textContent = text;
    append(el);
  }

  function clearLog() {
    log.textContent = '';
    typingEl = null;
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

    if (el) el.classList.add('failed');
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
        restrictionMessage = f.text || 'This IP is temporarily restricted from chatting.';
        break;

      default:
        addNotice(f.text || 'Something went wrong.');
    }
  }

  function handleFrame(f) {
    if (f.type === 'msg') {
      hideTyping();
      addMessage(String(f.text ?? ''), false);
      bumpUnread();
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

    if (send({ type: 'msg', text, id })) {
      addMessage(text, true, id);
    } else {
      addMessage(text, true, id);
      markFailed(id);
    }

    input.focus({ preventScroll: true });
  });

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
