const now = Date.now();
function timeText(iso) {
  const at = new Date(iso), m = Math.round((now - at) / 60000);
  if (m < 0) return at.toLocaleTimeString('ru', { timeZone: 'Europe/Belgrade', hour: '2-digit', minute: '2-digit' });
  return m < 60 ? m + ' MIN' : m < 24 * 60 ? Math.floor(m / 60) + ' HOURS' : at.getDate() + '.' + (at.getMonth() + 1) + '.';
}
document.querySelectorAll('time.time').forEach(t => t.textContent = timeText(t.getAttribute('datetime')));
// выделили часть заголовка мышью — это не клик по ссылке
document.addEventListener('click', ev => {
  const a = ev.target.closest('a.head'), sel = getSelection();
  if (a && !sel.isCollapsed && a.contains(sel.anchorNode)) ev.preventDefault();
});
document.querySelectorAll('.wrap .seg button').forEach(b => b.addEventListener('click', () => {
  document.querySelectorAll('.wrap .seg button').forEach(x => x.setAttribute('aria-pressed', x === b));
  document.querySelectorAll('[data-view]').forEach(v => v.hidden = !v.dataset.view.split(' ').includes(b.dataset.show));
  window.resetChips?.();  // другой вид — фильтр разделов снимается
  window.big?.update();  // большая тема (big-theme.js) строит свои списки сама
}));
// «По сюжетам»: в свёрнутом сюжете — EP_FIRST свежих новостей из тех, что проходят фильтр разделов (secOn) и поиск
// (qHit), без заголовков дней; «Ещё» раскрывает остальные по дням. Число новостей — сколько проходят. Сюжет, в котором
// не осталось ни одной, прячется; при поиске сюжеты с находками раскрыты
const EP_FIRST = 3;
window.layoutEps = layoutEps;
function layoutEps() {
  const box = document.querySelector('[data-view=eps]');
  if (!box || window.big) return;
  const [one, few, many] = box.dataset.forms.split('|');
  const news = n => n + ' ' + (n % 10 === 1 && n % 100 !== 11 ? one : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? few : many);
  box.querySelectorAll('section.ep').forEach(ep => {
    const rows = [...ep.querySelectorAll('li[data-s]')];
    const ok = rows.filter(r => (!window.secOn || window.secOn.has(r.dataset.s)) && (!window.qHit || window.qHit(r)));
    const open = ep.dataset.open === '1' || !!window.qHit;
    rows.forEach(r => r.hidden = true);
    ok.forEach((r, i) => r.hidden = !open && i >= EP_FIRST);
    ep.querySelectorAll('.items').forEach(ul => {
      const any = !!ul.querySelector('li[data-s]:not([hidden])'), h = ul.previousElementSibling;
      ul.hidden = !any;
      if (h && h.matches('h3.group')) h.hidden = !any || !open;
    });
    ep.hidden = !ok.length;
    ep.querySelector('.k').textContent = news(ok.length);
    const more = ep.querySelector('.ep-more');
    more.hidden = ok.length <= EP_FIRST || !!window.qHit;
    more.textContent = open ? box.dataset.less + ' ↑' : box.dataset.more + ' ' + news(ok.length - EP_FIRST) + ' ↓';
  });
}
document.addEventListener('click', ev => {
  const b = ev.target.closest('.ep-more');
  if (!b || window.big) return;
  const ep = b.closest('section.ep'), closing = ep.dataset.open === '1';
  ep.dataset.open = closing ? '0' : '1';
  layoutEps();
  if (closing && ep.getBoundingClientRect().top < 0) ep.scrollIntoView();  // свернули длинный — назад к его началу
});
layoutEps();
// фильтр на странице темы — только в виде «По времени» (в «По сторонам» стороны и так колонками), как в общей ленте: «Все» или выбранные разделы. Первый клик по разделу оставляет
// только его, следующие добавляют или убирают; убрали последний — снова «Все»
const chips = document.querySelectorAll('.chips button.chip');
if (chips.length) {
  const ids = [...chips].map(c => c.dataset.s).filter(Boolean);
  let on = new Set(ids);
  const apply = next => {
    on = next.size ? next : new Set(ids);
    const all = on.size === ids.length;
    chips.forEach(c => c.setAttribute('aria-pressed', c.dataset.s ? !all && on.has(c.dataset.s) : all));
    document.querySelectorAll('.items li[data-s]').forEach(r => r.hidden = !on.has(r.dataset.s));
    // день без новостей выбранных разделов — без заголовка
    document.querySelectorAll('[data-view=time] .items').forEach(ul => {
      const h = ul.previousElementSibling, empty = !ul.querySelector('li[data-s]:not([hidden])');
      ul.hidden = empty;
      if (h && h.matches('h3.group')) h.hidden = empty;
    });
    window.secOn = all ? null : on;
    layoutEps();
    window.big?.sections(window.secOn);
  };
  window.resetChips = () => { if (on.size !== ids.length) apply(new Set(ids)); };
  chips.forEach(c => c.addEventListener('click', () => {
    const all = on.size === ids.length, s = c.dataset.s;
    if (!s) return apply(new Set(ids));
    if (all) return apply(new Set([s]));
    const next = new Set(on);
    next.has(s) ? next.delete(s) : next.add(s);
    apply(next);
  }));
}
