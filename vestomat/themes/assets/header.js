(() => {
const CFG = /*CFG*/;
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};
store.set('lang', CFG.lang);  // главная по ссылкам из шапки откроется на языке этой страницы
const C2L = { А:"A",Б:"B",В:"V",Г:"G",Д:"D",Ђ:"Đ",Е:"E",Ж:"Ž",З:"Z",И:"I",Ј:"J",К:"K",Л:"L",Љ:"Lj",М:"M",Н:"N",Њ:"Nj",О:"O",П:"P",Р:"R",С:"S",Т:"T",Ћ:"Ć",У:"U",Ф:"F",Х:"H",Ц:"C",Ч:"Č",Џ:"Dž",Ш:"Š" };
for (const [c, l] of Object.entries(C2L)) C2L[c.toLowerCase()] = l.toLowerCase();
const L2C = {};
for (const [c, l] of Object.entries(C2L)) L2C[l] = c;
Object.assign(L2C, { LJ: "Љ", NJ: "Њ", DŽ: "Џ", Q: "Ку", W: "В", X: "Кс", Y: "И", q: "ку", w: "в", x: "кс", y: "и" });
const toLatin = s => s.replace(/[Ѐ-ӿ]/g, (ch, i) => {
  const l = C2L[ch];
  if (!l) return ch;
  if (l.length === 2 && ch === ch.toUpperCase()) {
    const next = s[i + 1] || "";
    if (next && next === next.toUpperCase() && next !== next.toLowerCase()) return l.toUpperCase();
  }
  return l;
});
const KEEP_LATIN = new Set(["Ctrl", "RSS", "EN", "RU", "SR", "BIRN", "RFE", "RL", "Lat", "Vestomat"]);
const toCyrillic = s => s.replace(/[A-Za-zČĆŽŠĐčćžšđ]+/g, w => KEEP_LATIN.has(w) ? w
  : w.replace(/Lj|LJ|lj|Nj|NJ|nj|Dž|DŽ|dž|[A-Za-zČĆŽŠĐčćžšđ]/g, ch => L2C[ch] ?? ch));
const norm = window.normText = s => toLatin(s).toLowerCase().replace(/đ/g, "dj").normalize("NFD").replace(/[̀-ͯ]/g, "");

// алфавит: Original — как написали издания, Lat / Ћир — всё латиницей или кириллицей (выбор общий с главной)
let mode = CFG.lang === 'sr' ? store.get('script', 'orig') : 'orig';
const originals = new WeakMap();
const q = document.getElementById('q'), placeholder = q.placeholder;
function applyScript() {
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, { acceptNode: n =>
    n.parentElement.closest('script, style, #lang') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
  for (let n; (n = walk.nextNode());) {
    if (!originals.has(n)) originals.set(n, n.nodeValue);
    const text = originals.get(n);
    // кнопки алфавита — как на главной: кириллицей «Оригинал», в остальных режимах как есть («Ћир» не латинизируем)
    if (n.parentElement.closest('#script')) { n.nodeValue = mode === 'cyr' ? toCyrillic(text) : text; continue; }
    const cyr = (text.match(/[Ѐ-ӿ]/g) || []).length;
    n.nodeValue = mode === 'lat' ? toLatin(text) : mode === 'cyr' && cyr <= text.length / 3 ? toCyrillic(text) : text;
  }
  q.placeholder = mode === 'cyr' ? toCyrillic(placeholder) : placeholder;
  document.querySelectorAll('#script button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.v === mode)));
  if (CFG.lang === 'sr') document.documentElement.lang = mode === 'cyr' ? 'sr-Cyrl' : 'sr-Latn';
}
window.applyScript = applyScript;  // плашки (PLATE_SCRIPT) появляются позже — их текст переписывается тем же алфавитом
document.getElementById('script')?.addEventListener('click', e => {
  const v = e.target.closest('button')?.dataset.v;
  if (v) { mode = v; store.set('script', v); applyScript(); }
});

// курс, погода, воздух и «обновлено» — свежие, из той же сборки, что и главная
const locale = CFG.lang === 'ru' ? 'ru' : 'sr-Latn-RS';
const AQI_LEVELS = [[20, "#50f0e6"], [40, "#50ccaa"], [60, "#f0e641"], [80, "#ff5050"], [100, "#960032"], [Infinity, "#7d2181"]];
function weatherIcon(code, day) {
  if (code <= 1) return day ? "☀️" : "🌙";
  if (code === 2) return day ? "⛅" : "☁️";
  if (code === 3) return "☁️";
  if (code === 45 || code === 48) return "🌫️";
  if ((code >= 71 && code <= 77) || code === 85 || code === 86) return "🌨️";
  if (code >= 95) return "⛈️";
  return "🌧️";
}
function plural(n, [one, few, many]) {
  const m10 = n % 10, m100 = n % 100;
  return m10 === 1 && m100 !== 11 ? one : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? few : many;
}
const el = (tag, attrs, ...kids) => { const x = document.createElement(tag); Object.assign(x, attrs); x.append(...kids); return x; };
fetch('/version.json?t=' + Date.now(), { cache: 'no-store' }).then(r => r.json()).then(v => {
  const info = v.info || {}, parts = [];
  const num = x => new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(x);
  if (info.rates) {
    const day = new Intl.DateTimeFormat(locale, { timeZone: 'Europe/Belgrade', day: 'numeric', month: 'short' })
      .format(new Date(info.rates.date)).replace(/\.$/, '');
    const title = CFG.rateHint + ' ' + day;
    parts.push(el('span', { title }, '€ ' + num(info.rates.EUR), el('span', { className: 'unit' }, ' ' + CFG.din)));
    parts.push(el('span', { title }, '₽ ' + num(info.rates.RUB), el('span', { className: 'unit' }, ' ' + CFG.din)));
  }
  if (info.weather) {
    const t = Math.round(info.weather.temp);
    parts.push(el('span', {}, `${CFG.city} ${t > 0 ? '+' : ''}${t}° ${weatherIcon(info.weather.code, info.weather.day)}`));
  }
  if (info.air) {
    const level = AQI_LEVELS.findIndex(([max]) => info.air.aqi < max);
    const dot = el('span', { className: 'dot' });
    dot.style.background = AQI_LEVELS[level][1];
    parts.push(el('span', { title: `${CFG.airHint}: ${Math.round(info.air.aqi)}, PM2.5 ${Math.round(info.air.pm25)} µg/m³` },
      `${CFG.air}: ${CFG.aqi[level]}`, dot));
  }
  document.getElementById('info').replaceChildren(...parts.flatMap((p, i) => i ? [' · ', p] : [p]));
  if (v.generated) {
    const time = new Intl.DateTimeFormat(locale, { timeZone: 'Europe/Belgrade', hour: '2-digit', minute: '2-digit' }).format(new Date(v.generated));
    document.getElementById('updated').replaceChildren(el('b', {}, 'Vestomat'),
      ` · ${CFG.updated} ${time}` + (v.outlets ? ` · ${v.outlets} ${plural(v.outlets, CFG.outlets)}` : ''));
  }
  applyScript();
}).catch(() => {});

// поиск — по новостям этой страницы: лишние строки, дни, стороны и темы прячутся
const qInput = document.getElementById('q'), qClear = document.getElementById('q-clear');
const hit = (node, q) => node && norm(node.textContent).includes(q);
function search() {
  const q = norm(qInput.value.trim());
  qClear.hidden = !qInput.value;
  document.querySelectorAll('.wrap .items li').forEach(li => li.hidden = !!q && !hit(li, q));
  document.querySelectorAll('.wrap article.story').forEach(a => {
    const title = q && hit(a.querySelector('h2'), q);
    if (title) a.querySelectorAll('li').forEach(li => li.hidden = false);
    a.hidden = !!q && !title && !a.querySelector('li:not([hidden])');
  });
  document.querySelectorAll('.wrap details.more').forEach(d => d.open = !!q);
  document.querySelectorAll('.wrap section.col').forEach(s => s.hidden = !!q && !s.querySelector('li:not([hidden])'));
  document.querySelectorAll('.wrap h3.group').forEach(h => {
    const ul = h.nextElementSibling;
    if (ul && ul.tagName === 'UL') h.hidden = !!q && !ul.querySelector('li:not([hidden])');
  });
  window.qHit = q ? (li => hit(li, q)) : null;  // «По сюжетам» раскладывает свои новости сам (layoutEps)
  if (window.layoutEps) layoutEps();
  window.big?.search(q);  // большая тема: поиск по всем новостям, а не только по тем, что на странице
}
qInput.addEventListener('input', search);
qInput.addEventListener('keydown', e => { if (e.key === 'Escape' && qInput.value) { qInput.value = ''; search(); } });
qClear.addEventListener('click', () => { qInput.value = ''; search(); qInput.focus(); });
if (qInput.value) search();
// ↑ — как на главной: на телефоне шапка не липнет, и кнопка появляется, когда шапка уехала за верх экрана
const toTop = document.getElementById('to-top'), header = document.querySelector('header.site');
toTop.addEventListener('click', () => scrollTo({ top: 0, behavior: 'smooth' }));
const onScroll = () => { toTop.hidden = getComputedStyle(header).position === 'sticky' || header.getBoundingClientRect().bottom > 0; };
addEventListener('scroll', onScroll, { passive: true });
addEventListener('resize', onScroll);
onScroll();
applyScript();
})();
