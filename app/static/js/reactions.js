import { log } from './dom.js';
import { isNearBottom, scrollDown } from './log.js';
import { state } from './state.js';

export const REACTION_EMOJI = ['❤️', '😂', '👍', '😮', '😢'];

export function getReactions(id) {
  if (!state.messageReactions.has(id)) {
    state.messageReactions.set(id, { mine: null, theirs: null });
  }
  return state.messageReactions.get(id);
}

export function renderReactions(id, send) {
  const bubble = state.messageNodes.get(id);
  if (!bubble) return;

  const row = bubble.closest('.message-row');
  const list = row.querySelector('.reaction-list');
  const reactionState = getReactions(id);
  const stick = isNearBottom();
  list.textContent = '';

  for (const emoji of REACTION_EMOJI) {
    const count = Number(reactionState.mine === emoji) + Number(reactionState.theirs === emoji);
    if (!count) continue;

    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'reaction-chip' + (reactionState.mine === emoji ? ' selected' : '');
    chip.textContent = count > 1 ? emoji + ' ' + count : emoji;
    chip.setAttribute('aria-label', emoji + ', ' + count + ' reactions');
    chip.addEventListener('click', () => toggleReaction(id, emoji, send));
    list.appendChild(chip);
  }

  list.hidden = !list.childElementCount;

  row.querySelectorAll('.msg-picker [data-emoji]').forEach((button) => {
    button.setAttribute('aria-pressed', String(button.dataset.emoji === reactionState.mine));
  });

  if (stick) scrollDown(false);
}

export function toggleReaction(id, emoji, send) {
  if (!state.paired || !state.messageNodes.has(id)) return;

  const reactionState = getReactions(id);
  const active = reactionState.mine !== emoji;
  if (!send({ type: 'reaction', message_id: id, emoji, active })) return;

  reactionState.mine = active ? emoji : null;
  renderReactions(id, send);
}

export function closePickers(except) {
  log.querySelectorAll('.message-row.picker-open').forEach((row) => {
    if (row !== except) row.classList.remove('picker-open', 'below');
  });
}

export function openPicker(row) {
  if (!state.paired) return;
  closePickers(row);
  const space = row.getBoundingClientRect().top - log.getBoundingClientRect().top;
  row.classList.toggle('below', space < 52);
  row.classList.add('picker-open');
}
