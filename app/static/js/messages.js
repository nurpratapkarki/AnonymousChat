import {
  input,
  log,
  replyAuthorEl,
  replyTextEl,
  replyingEl,
} from './dom.js';
import { addGestures } from './gestures.js';
import { append, scrollDown } from './log.js';
import {
  closePickers,
  REACTION_EMOJI,
  toggleReaction,
  openPicker,
} from './reactions.js';
import { state } from './state.js';

function clock() {
  return new Date().toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function setReply(id) {
  if (!state.paired || !state.messageTexts.has(id)) return;
  state.replyTarget = id;
  const bubble = state.messageNodes.get(id);
  replyAuthorEl.textContent = bubble.classList.contains('mine') ? 'you' : 'stranger';
  replyTextEl.textContent = state.messageTexts.get(id);
  replyingEl.hidden = false;
  input.focus({ preventScroll: true });
}

async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fall through to the fallback below.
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

function buildReplyRef(replyTo, fromMe) {
  if (!replyTo || !state.messageTexts.has(replyTo)) return null;

  const targetIsMine = state.messageNodes.get(replyTo).classList.contains('mine');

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
  quoted.textContent = state.messageTexts.get(replyTo);
  quote.appendChild(quoted);

  ref.append(label, quote);
  return ref;
}

export function addMessage(text, mine, messageId, replyTo, clientId, send) {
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
      toolButton('Reply', '↩', () => setReply(messageId)),
    );

    const picker = document.createElement('div');
    picker.className = 'msg-picker';
    picker.setAttribute('role', 'group');
    picker.setAttribute('aria-label', 'Message actions');

    for (const emoji of REACTION_EMOJI) {
      const button = toolButton('React with ' + emoji, emoji, () => {
        toggleReaction(messageId, emoji, send);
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
    addGestures(row, [bubble, replyRef].filter(Boolean), messageId, {
      setReply,
      openPicker,
    });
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

  if (!replyRef && last && last === row.previousElementSibling &&
      last.classList.contains(side) && gap < 60 * 1000) {
    last.classList.add('has-next');
    row.classList.add('has-prev');
    scrollDown();
  }

  if (messageId) {
    state.messageNodes.set(messageId, bubble);
    state.messageTexts.set(messageId, text);
  }
}
