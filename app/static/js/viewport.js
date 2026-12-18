import { input } from './dom.js';
import { isNearBottom, scrollDown } from './log.js';

let viewportFrame = 0;
let wasAtBottomBeforeResize = true;

export function syncViewport() {
  const vv = window.visualViewport;

  const height = vv ? vv.height : window.innerHeight;
  const top = vv ? vv.offsetTop : 0;

  document.documentElement.style.setProperty(
    '--app-height',
    Math.max(0, Math.round(height)) + 'px',
  );

  document.documentElement.style.setProperty(
    '--app-top',
    Math.max(0, Math.round(top)) + 'px',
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

export function initViewport() {
  syncViewport();

  window.addEventListener('resize', handleViewportChange, { passive: true });
  window.addEventListener('orientationchange', handleViewportChange, { passive: true });

  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', handleViewportChange, { passive: true });
    window.visualViewport.addEventListener('scroll', handleViewportChange, { passive: true });
  }

  input.addEventListener('focus', () => {
    setTimeout(() => {
      syncViewport();
      scrollDown(false);
    }, 250);
  });
}

export function cancelViewportFrame() {
  cancelAnimationFrame(viewportFrame);
}
