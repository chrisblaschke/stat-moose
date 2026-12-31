'use strict';
// Source links are separate tap targets; following one doesn't change the checkbox.
function reasonNote(g) {
  if (!g.why) return '';
  const confidence = g.hand ? 'Hand-checked' : g.confirmed ? 'Confirmed' : 'Likely';
  const kind = {blow:'Blowout', pull:'Pulled', inj:'Early exit'}[g.tag];
  const link = g.source ? ` · <a href="${esc(g.source)}" target="_blank" rel="noopener">${g.supporting || !g.confirmed ? 'Evidence' : 'Source'}</a>` : '';
  return `<small class="why">${kind ? kind+' · ' : ''}${esc(g.why)} · ${confidence}${link}</small>`;
}

function reasonCounts() {
  if (uneven()) return '';
  const games = [...D.a.games, ...D.b.games], out = games.filter(g => !keep(g, st));
  const auto = out.filter(g => picked(st.over, g) === undefined), manual = out.length - auto.length;
  const confirmed = auto.filter(g => g.confirmed).length, likely = auto.length - confirmed;
  const totals = out.length ? `Left out: ${confirmed} confirmed, ${likely} likely${manual ? `, ${manual} by hand` : ''}. ` : '';
  const checking = !window.DATA && games.some(g => g.review);
  const missing = games.some(g => g.s < 2003) ? 'Exit checks start in 2002–03. ' : '';
  return `${totals}${missing}<span id="reasonStatus" role="status">${checking ? 'Checking game reports…' : D.reviewError ? 'Some reports unavailable.' : ''}</span>`;
}

async function checkReasons(data, request) {
  if (uneven()) return;
  const queue = [data.a, data.b].flatMap(p => p.games.filter(g => g.review).map(g => [p.bio.id, g]));
  if (!queue.length) return;
  // Investigate potential exclusions first. Keep the original page and all manual choices usable.
  queue.sort(([,a], [,b]) => Number(a.review === 'blow') - Number(b.review === 'blow'));
  let dirty = false, update;
  function refresh() {
    update = null;
    if (request !== run || !dirty) return;
    if (ui.busy()) {
      update = setTimeout(refresh, 500);
      return;
    }
    render();
    dirty = false;
  }
  async function worker() {
    while (queue.length && request === run) {
      const [pid, g] = queue.shift();
      try {
        const params = new URLSearchParams({s:g.s, ty:g.ty, check:g.review});
        const r = await fetch(`/api/reasons/${pid}/${g.id}?${params}`);
        if (!r.ok) throw Error();
        const found = await r.json();
        if (found.tag && !g.hand && (!g.confirmed || found.confirmed)) {
          Object.assign(g, found);
          dirty = true;
        } else if (g.hand && found.tag === g.tag && found.source) {
          g.source = found.source;
          g.supporting = !found.confirmed;
          dirty = true;
        }
      } catch { data.reviewError = true; }
      delete g.review;
      if (dirty && !update) update = setTimeout(refresh, 750);
    }
  }
  await Promise.all([worker(), worker(), worker()]);
  if (request !== run) return;
  if (dirty) {
    clearTimeout(update);
    refresh();
    return;
  }
  const status = $('#reasonStatus');
  if (status) status.textContent = data.reviewError ? 'Some reports unavailable.' : '';
}
