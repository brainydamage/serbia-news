(() => {
const PLATE = /*PLATE*/;
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};
// алфавит плашки — как в оригинале: латиницу или кириллицу ставит applyScript шапки, как и всему тексту страницы
const state = { lang: PLATE.lang, script: "orig", leads: store.get("leads", "ai"), dev: store.get("dev", false),
  read: new Set(store.get("read", [])), open: null };
function markRead(url) {
  state.read.add(url);
  store.set("read", [...state.read].slice(-3000));
}
const HOVER = matchMedia("(hover: hover)").matches, FRESH_MS = 3 * 3600e3;
let now = Date.now();
function track(path, title) {
  window.goatcounter?.count?.({ path, title, event: true });
}
const newsPath = (kind, item) => `${kind}/${item.url.replace(/^https?:\/\/(www\.)?/, "").replace(/[?#].*$/, "")}`;
const trackNews = (kind, item) => track(newsPath(kind, item), item.ru?.title || item.title);
const toTop = document.getElementById("to-top"), header = document.querySelector("header.site");
let stickyHeight = 0;
const measureSticky = () => {
  const s = getComputedStyle(header);
  stickyHeight = s.position === "sticky" ? parseFloat(s.top) + header.getBoundingClientRect().height : 0;
};
addEventListener("resize", measureSticky);
measureSticky();
/*CODE*/
function wireRow(li, d) {
  const head = li.querySelector("a.head"), url = head.getAttribute("href");
  const item = { url, title: d.title, summary: d.summary, lang: d.lang, ru: d.ru, tx: d.tx };
  const src = { name: d.src, section: li.dataset.s, lang: d.lang };
  if (state.read.has(url)) li.classList.add("read");
  const flag = reportFlag(item, src);
  if (flag) head.after(flag);
  wirePlate(li, head, item, src, null);
}
window.wireRow = wireRow;  // строки, догруженные на странице большой темы (big-theme.js)
for (const li of document.querySelectorAll(".items li.item")) {
  const d = PLATE.items[li.querySelector("a.head").getAttribute("href")];
  if (d) wireRow(li, d);
}
// по-сербски латиницей или кириллицей: новый текст плашки переписываем тем же алфавитом, что и страницу
if (PLATE.lang === "sr") {
  let queued = false;
  new MutationObserver(() => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; window.applyScript?.(); });
  }).observe(document.body, { childList: true, subtree: true });  // и окно жалобы — оно в body
}
})();
