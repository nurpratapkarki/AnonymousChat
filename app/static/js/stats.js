import { $, ticker } from './dom.js';

const STATS_MS = 4000;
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

export async function pullStats() {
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

export function startStatsPolling() {
  return setInterval(() => {
    if (!document.hidden) pullStats();
  }, STATS_MS);
}
