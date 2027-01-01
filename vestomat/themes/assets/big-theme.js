// Большая тема (theme_page.BIG_FROM): на странице — только свежие новости каждого списка, остальные — в news.json рядом.
// Он загружается один раз — по «Ещё», фильтру разделов или поиску, — и списки дальше строятся из него, порциями.
// Список — [data-list]: «time», «c:раздел» или «e:номер сюжета». Не загрузился — остаются свежие и кнопка повтора
(() => {
const C = /*BIG*/, $$ = s => [...document.querySelectorAll(s)];
const note = document.getElementById('big-note'), sample = document.querySelector('.items li.item').cloneNode(true);
const plural = n => n + ' ' + (n % 10 === 1 && n % 100 !== 11 ? C.news[0] : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? C.news[1] : C.news[2]);
let data = null, loading = null, query = '', on = null;  // on — выбранные разделы, null — все

const lists = $$('[data-list]').map(box => {
  const [kind, key] = box.dataset.list.split(':'), more = box.nextElementSibling;
  const less = more.cloneNode();
  less.hidden = true;
  less.textContent = C.less + ' ↑';
  less.style.marginLeft = '14px';
  more.after(less);
  const list = { box, kind, key, more, less, view: box.closest('[data-view]'), part: box.closest('section'),
    first: C.first[kind], shown: C.first[kind], rows: new Map() };
  more.addEventListener('click', () => { list.shown = data ? list.shown + C.portion : list.first + C.portion; update(true); });
  less.addEventListener('click', () => {  // свернули длинный — назад к его началу
    list.shown = list.first;
    fill(list);
    if (list.part.getBoundingClientRect().top < 0) list.part.scrollIntoView();
  });
  label(list, +more.dataset.n);
  return list;
});

function label(list, left) {
  list.more.hidden = left <= 0;
  list.more.textContent = C.more + ' ' + (left > C.portion ? C.portion + ' ' + C.of + ' ' + left : plural(left)) + ' ↓';
}

function load() {
  return loading ||= fetch(C.src).then(r => { if (!r.ok) throw new Error(r.status); return r.json(); }).then(d => {
    const at = new Map();
    const news = d.news.map(([url, title, source, day, when, section, ep, plate], i) => {
      at.set(url, i);
      return { url, title, source: d.sources[source], day: d.days[day], when, section: d.sections[section], ep: String(ep), plate };
    });
    // строки, что уже на странице, остаются теми же: с раскрытой плашкой и отметкой «прочитано»
    for (const list of lists) for (const li of list.box.querySelectorAll('li.item')) {
      const i = at.get(li.querySelector('a.head').getAttribute('href'));
      if (i !== undefined) list.rows.set(news[i], li);
    }
    data = news;
  }).catch(error => { loading = null; throw error; });
}

// новая строка — копия первой строки страницы: разметка одна и та же, что у сборки (reader.py, row)
function makeRow(n) {
  const li = sample.cloneNode(true), time = li.querySelector('time'), head = li.querySelector('a.head'), src = li.querySelector('.src');
  li.hidden = false;
  li.dataset.s = n.section;
  time.setAttribute('datetime', n.when);
  time.textContent = timeText(n.when);
  head.setAttribute('href', n.url);
  src.querySelector('.dot').style.background = `var(--c-${n.section})`;
  src.lastChild.nodeValue = n.source;
  head.lastChild.nodeValue = n.title;
  window.wireRow?.(li, { title: n.title, lang: 'sr', src: n.source, ...n.plate });
  return li;
}

function fill(list) {
  const { kind, key, rows } = list, active = query || on;
  const mine = data.filter(n => (kind === 'time' || (kind === 'c' ? n.section : n.ep) === key) && (!on || on.has(n.section))
    && (!query || (n.text ??= normText(timeText(n.when) + n.source + n.title)).includes(query)));
  const shown = query ? Math.max(list.shown, C.portion) : list.shown;
  const byDays = kind === 'time' || (kind === 'e' && shown > list.first), out = [];
  let ul = null, day = null;
  for (const n of mine.slice(0, shown)) {
    if (!ul || (byDays && n.day !== day)) {
      if (byDays) out.push(Object.assign(document.createElement('h3'), { className: 'group', textContent: day = n.day }));
      out.push(ul = Object.assign(document.createElement('ul'), { className: 'items' }));
    }
    if (!rows.has(n)) rows.set(n, makeRow(n));
    const li = rows.get(n);
    li.hidden = false;
    ul.append(li);
  }
  list.box.replaceChildren(...out);
  label(list, mine.length - shown);
  list.less.hidden = kind === 'time' || !!query || list.shown <= list.first;
  if (list.part) list.part.hidden = !!active && !mine.length;
  if (kind === 'e') list.part.querySelector('.k').textContent = plural(mine.length);
}

// need — нужны все новости; без фильтра и поиска хватает тех, что на странице
async function update(need) {
  if (!data) {
    if (!need && !query && !on) return note.hidden = true;
    note.textContent = C.loading;
    note.hidden = false;
    try {
      await load();
    } catch {
      const retry = Object.assign(document.createElement('button'), { type: 'button', className: 'ep-more', textContent: C.retry });
      retry.addEventListener('click', () => update(true));
      note.replaceChildren(C.failed + ' ', retry);
      return;
    }
  }
  note.hidden = true;
  lists.filter(list => !list.view.hidden).forEach(fill);
}

window.big = { update, search: q => { query = q; update(); }, sections: ids => { on = ids; update(); } };
})();
