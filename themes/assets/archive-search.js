(() => {
const C = /*CFG*/, q = document.getElementById('arh-q'), res = document.getElementById('arh-res'), days = document.getElementById('arh-days');
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const count = (n, f) => n + ' ' + (n % 10 === 1 && n % 100 !== 11 ? f[0] : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? f[1] : f[2]);
const T = {а:'a',б:'b',в:'v',г:'g',д:'d',ђ:'dj',е:'e',ё:'e',ж:'z',з:'z',и:'i',й:'j',ј:'j',к:'k',л:'l',љ:'lj',м:'m',н:'n',њ:'nj',о:'o',п:'p',р:'r',с:'s',т:'t',ћ:'c',у:'u',ф:'f',х:'h',ц:'c',ч:'c',џ:'dz',ш:'s',щ:'s',ъ:'',ы:'y',ь:'',э:'e',ю:'ju',я:'ja',đ:'dj'};
const norm = s => String(s || '').toLowerCase().replace(/./g, c => T[c] ?? c)
  .normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9]+/g, ' ');
const date = (a, b) => { const d = x => x.slice(8) + '.' + x.slice(5, 7) + '.'; return (a === b ? d(b) : d(a) + '–' + d(b)) + b.slice(0, 4); };
let rows = null;
async function load() {
  if (rows) return rows;
  const get = f => fetch('/arhiv/idx/' + f + '.json').then(r => r.ok ? r.json() : []).catch(() => []);
  const months = await get('months');
  const parts = await Promise.all(['live', ...months].map(get));
  const seen = new Set();
  rows = parts.flatMap((p, i) => p.map(r => ({...r, live: i === 0}))).filter(r => !seen.has(r.k) && seen.add(r.k));
  rows.forEach(r => { r.hn = ' ' + norm(r.ru + ' ' + r.sr); r.hs = ' ' + norm((r.s && r.s.ru || '') + ' ' + (r.s && r.s.sr || '')); });
  return rows;
}
let timer;
async function search() {
  const text = q.value.trim(), words = norm(text).split(' ').filter(w => w.length >= 2);
  history.replaceState(null, '', text ? '?q=' + encodeURIComponent(text) : location.pathname);
  if (!words.length) { res.hidden = true; days.hidden = false; return; }
  const all = await load();
  if (q.value.trim() !== text) return;
  const found = [];
  for (const r of all) {
    let score = 0, ok = true;
    for (const w of words) {
      if (r.hn.includes(' ' + w)) score += 3; else if (r.hn.includes(w)) score += 2;
      else if (r.hs.includes(w)) score += 1; else { ok = false; break; }
    }
    if (ok) found.push([score, r]);
  }
  found.sort((x, y) => y[0] - x[0] || (y[1].b > x[1].b ? 1 : y[1].b < x[1].b ? -1 : 0));
  days.hidden = true; res.hidden = false;
  res.innerHTML = found.length ? '<ol class="dtop">' + found.slice(0, 60).map(([, r]) => {
    const name = C.lang === 'sr' ? (r.sr || r.ru) : r.ru, sum = r.s && r.s[C.lang];
    return '<li><div><a href="/' + C.lang + '/arhiv/tema/#' + esc(r.k) + '">' + esc(name) + '</a><p class="meta">' + count(r.n, C.news) + ' · '
      + date(r.a, r.b) + (r.live ? ' · ' + esc(C.live_now) : '') + '</p>' + (sum ? '<p class="snip">' + esc(sum) + '</p>' : '') + '</div></li>';
  }).join('') + '</ol>' : '<p class="lead">' + esc(C.found_none) + '</p>';
}
q.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(search, 150); });
q.addEventListener('focus', load, {once: true});
const start = new URLSearchParams(location.search).get('q');
if (start) { q.value = start; search(); }
})();
