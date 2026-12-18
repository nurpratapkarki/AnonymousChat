import { state } from './state.js';

export function addGestures(row, targets, messageId, { setReply, openPicker }) {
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
