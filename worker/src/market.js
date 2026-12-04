// Монитор рынка Polymarket «Следующий премьер Сербии» (личный, к сайту не относится): все кандидаты события.
// Каждые 2 минуты (cron в wrangler.toml → scheduled) присылает в Telegram:
//   👤 сделки опытных игроков (WATCH: кошельки с лучшим результатом на сербских рынках, отбор 03.12.2026) по любому
//      кандидату, «Да» и «Нет», покупки и продажи; меньше MIN_WATCH_USD за раз — нет;
//   💰 крупные сделки кого угодно — от BIG_USD;
//   📈 / 📉 цена «Да» кандидата сдвинулась за час на JUMP (дешёвые, до 10¢, — ещё и вдвое, но не меньше чем на JUMP_CHEAP);
//      по каждому кандидату не чаще раза в JUMP_COOLDOWN;
//   🆕 на рынке появился новый кандидат (Polymarket переименовал заготовку «Person X» — так 26.10 появился Саичич).
// POST /market {items: [{url, source, title, ru, date}]} — от сборки (build.py, market_news): свежие новости о выборе
//   премьера и кандидатах, с ценами лидеров.
// Бот: «/poly» — цены кандидатов и что держат игроки из списка; «/poly_here» в любом чате с ботом — слать монитор туда;
//   «/alert Фриц < 12» — 🔔 один раз, когда цена «Да» кандидата дойдёт до порога (см. alertCommand), KV "market_alerts".
// Куда: MARKET_CHAT_ID, без него — чат, где сказали «/poly_here» (KV "market_chat"); пока такого нет, монитор молчит, только
// запоминает увиденное — чат жалоб не засоряем. Состояние — KV "market": какие сделки уже прислали, когда
// была последняя тревога о цене каждого кандидата, известные кандидаты. Пишем в KV, только когда есть что прислать:
// лимит записей KV общий с остальным worker.

const EVENT_ID = "655483";
const EVENT_URL = "https://polymarket.com/event/next-prime-minister-of-serbia-20260629223938642";
const GAMMA_API = "https://gamma-api.polymarket.com";
const DATA_API = "https://data-api.polymarket.com/v2";
const CLOB_API = "https://clob.polymarket.com";

// ник → кошелёк. Почему они — справа (результат на сербских политических рынках на 03.12.2026)
export const WATCH = {
  X1234567: "0x23483ad0a5dac45f24915f7a4351c8c2650bc794", // 561 сделка с апреля, плюс на 6 событиях из 10
  "0x5ar": "0x5f9ce1a75bf6406ba464f831b9e38fe98ce4f2bd", // ночь выборов 25.10 (+$24k за 2,5 часа), Саичич
  Gohst: "0x2d4bf8f846bf68f43b9157bf30810d334ac6ca7a", // «Нет» Вучичу-премьеру по 19¢ (+$27k), «Нет» Шошкичу по 39¢
  "0xc47c": "0xc47c9c4c0fa94798e28acaa752d337880f93fa04", // «Нет» Вучичу-премьеру по 43¢
  Dekii: "0x9924be9003ff836e1b2372a327671f5d6d1c86d3", // 481 сделка, плюс на 3 событиях из 3; дешёвые «Да» на малоизвестных
  ZT2b: "0xbc3c2a3d080988c00041d68a70eaa098c48e33e6", // 343 сделки по Сербии; «Да» Шошкичу по 11¢
  mamboNB5: "0x1c00ba291e7f9c2a229b8b8bdf717dbfdb5e7af4", // плюс на 4 событиях из 4
  QubiBg: "0x9b43f18a489080d170fd17d9dbd5e8c8ab64a7cb", // +$20k, 138 сделок
  "drugi.mlaz": "0x9c4c9eec3e58002b3f4f449f3a00c0e845719173", // +$19k, плюс на 3 событиях из 4
  Maki777: "0xf84f76dffa64a443452bee55d2399b45e1895c5c", // +$30k, плюс на 4 событиях из 6
  "88888x88888": "0x640b954ebc87c7b68749c763d8f611c3421554b5", // +$307k на Сербии: «Студенческая листа», «Нет» Вучичу-премьеру
  izcikagamoji: "0xa8e32b4e1a98defbf1c562ae0ac1e12a105aade8", // +$87k: «Нет» Вучичу-премьеру и «Объединённой Сербии»
  rangic: "0x9c8219755968955b0518d52cfe5d4380a772a6c1", // самый крупный держатель «Да» Шошкичу (14k долей по 39¢)
};

const MIN_WATCH_USD = 20;
const BIG_USD = 1000;
const JUMP = 0.05;
const JUMP_CHEAP = 0.02;
const JUMP_COOLDOWN = 30 * 60;
const PRICED = 0.02; // за ценой следим у кандидатов от стольких; остальные — копеечные лотерейные билеты
const MAX_PRICED = 12; // и не больше стольких: запросов к истории цен — по одному на кандидата
const LOOKBACK = 20 * 60; // сделки за столько секунд назад: cron бывает с опозданием, а сделка появляется в API не сразу
const KEEP = 300;
const MAX_MESSAGES = 8; // сколько последних сделок помним, чтобы не прислать дважды

const NAMES = Object.fromEntries(Object.entries(WATCH).map(([nick, w]) => [w, nick]));

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

// data-api отвечает 429, если спрашивать часто: адреса Cloudflare у него общие с чужими worker. 04.12 так пропали позиции в
// /poly и сделки в cron — поэтому один повтор с паузой, а запросы к data-api — по одному (serial). Больше повторов нельзя:
// на бесплатном тарифе за запуск — не больше 50 запросов наружу, а у cron их и так ~35.
// 451 — Polymarket не пускает из страны, где Cloudflare запустил cron (место каждый раз своё, 04.12 так был примерно
// каждый четвёртый запуск): дальше не спрашиваем, следующий запуск через 2 минуты догонит — сделки берём за LOOKBACK
const BLOCKED = "451";

async function api(url) {
  for (let attempt = 0; ; attempt++) {
    const response = await fetch(url, { headers: { "User-Agent": "vestomat-market" } });
    if (response.status === 429 && attempt < 1) {
      await sleep(1500 * (attempt + 1));
      continue;
    }
    if (!response.ok) throw new Error(`${response.status} ${url.split("?")[0]}`);
    return response.json();
  }
}

// как Promise.allSettled, но по очереди и с паузой между запросами; после 451 остальные не спрашиваем
async function serial(items, fn) {
  const out = [];
  for (const [i, item] of items.entries()) {
    if (out.some(r => r.reason?.message?.startsWith(BLOCKED))) {
      out.push({ status: "rejected", reason: out.find(r => r.reason).reason });
      continue;
    }
    if (i) await sleep(250);
    try {
      out.push({ status: "fulfilled", value: await fn(item) });
    } catch (reason) {
      out.push({ status: "rejected", reason });
    }
  }
  return out;
}

export async function marketChat(env) {
  return env.MARKET_CHAT_ID || (await env.REPORTS.get("market_chat")) || "";
}

// «/poly_here»: монитор — в этот чат. Сказать может только участник чата жалоб (или он сам, если чат жалоб — личка с ботом):
// иначе любой, кто добавит бота к себе, увёл бы уведомления
export async function bindChat(env, telegram, message) {
  const user = String(message.from?.id || "");
  let allowed = user && user === String(env.TELEGRAM_CHAT_ID);
  if (!allowed && user) {
    const member = await telegram(env, "getChatMember", { chat_id: env.TELEGRAM_CHAT_ID, user_id: Number(user) });
    allowed = ["creator", "administrator", "member"].includes(member?.status);
  }
  const reply = text => telegram(env, "sendMessage", { chat_id: message.chat.id, text, reply_parameters: { message_id: message.message_id } });
  if (!allowed) return reply("Нет доступа");
  await env.REPORTS.put("market_chat", String(message.chat.id));
  return reply("Монитор Polymarket «Следующий премьер Сербии» теперь пишет сюда. /poly — цены и позиции игроков.");
}

async function send(env, telegram, text) {
  const chat = await marketChat(env);
  if (!chat) return null;
  return telegram(env, "sendMessage", { chat_id: chat, text: text.slice(0, 4000), parse_mode: "HTML", link_preview_options: { is_disabled: true } });
}

const esc = s => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
// от 10¢ — целые центы, дешевле — с десятой: 0.5¢ и 3.5¢ иначе слились бы в 1¢ и 4¢
const cents = p => p >= 0.095 ? `${Math.round(p * 100)}¢` : `${(p * 100).toFixed(1).replace(/\.0$/, "")}¢`;
const points = d => `${d > 0 ? "+" : "−"}${Math.round(Math.abs(d) * 100) || "<1"}`;
const usd = x => `$${Math.round(x).toLocaleString("ru-RU")}`;
// короткие имена по-русски — в сообщениях только фамилия: так строки короче и таблица в /poly ровнее
const SHORT = {
  "Milica Vasiljević Blagojević": "Василевич-Благоевич", "Vesna Spasojević Brkić": "Спасоевич-Бркич", "Dejan Šoškić": "Шошкич",
  "Sanja Fric": "Фриц", "Jugoslav Gašić": "Гашич", "Ilija Srdanović": "Срданович", "Branko Milutinović": "Милутинович",
  "Ivanka Popović": "Попович", "Aleksandar Vučić": "Вучич", "Miloš Pavlović (former dean of FDU)": "Павлович",
  "Jovo Bakić": "Бакич", "Sarah El Sarag": "Эль-Сараг", "Aleksandra Štimac": "Штимац", "Aleksandar Baucal": "Бауцал",
  "Radomir Saičić": "Саичич", "Kori Udovički": "Удовички", "Dragan Đilas": "Джилас", "Vladan Đokić": "Джокич",
  "Zoran Stojiljković": "Стоилькович", "Nemanja Karović": "Карович", "Ivica Dačić": "Дачич", "Miloš Vučević": "Вучевич",
  "Ana Brnabić": "Брнабич", "Đuro Macut": "Мацут", "Stefan Krkobabić": "Кркобабич", "Branimir Jovanović": "Йованович",
  "Dejan Bodiroga": "Бодирога", "Željko Hubač": "Хубач",
};
const short = name => SHORT[name] || String(name).replace(/\s*\(.*\)/, "").split(" ").slice(-1)[0];
const profile = (w, nick) => `<a href="https://polymarket.com/profile/${w}">${esc(nick)}</a>`;

// кандидаты события: conditionId → {name, slug, yes (токен «Да»), price, day (изменение за сутки)}. Заготовки «Person X» и
// рынки без единой сделки («Other» по 50¢) — не кандидаты
export async function candidates() {
  const event = await api(`${GAMMA_API}/events/${EVENT_ID}`);
  const out = new Map();
  for (const m of event.markets || []) {
    const name = m.groupItemTitle || m.question;
    if (/^Person [A-Z]+$/.test(name) || m.closed || !Number(m.volume)) continue;
    const price = Number(JSON.parse(m.outcomePrices || "[0]")[0]);
    out.set(m.conditionId, { name, slug: m.slug, yes: JSON.parse(m.clobTokenIds || "[]")[0], price, day: Number(m.oneDayPriceChange || 0),
      bid: Number(m.bestBid || 0), ask: Number(m.bestAsk || 0) });
  }
  return out;
}

// цена «Да» сейчас, час назад, мин и макс за час (история с шагом в минуту)
async function hour(token, now) {
  const { history = [] } = await api(`${CLOB_API}/prices-history?market=${token}&startTs=${now - 3900}&fidelity=1`);
  if (!history.length) return null;
  const hourAgo = history.find(h => h.t >= now - 3600) || history[0];
  const ps = history.map(h => h.p);
  return { now: history[history.length - 1].p, hourAgo: hourAgo.p, min: Math.min(...ps), max: Math.max(...ps) };
}

function jumped(h) {
  const d = Math.abs(h.now - h.hourAgo);
  if (d >= JUMP) return true;
  const lo = Math.min(h.now, h.hourAgo), hi = Math.max(h.now, h.hourAgo);
  return h.hourAgo < 0.1 && d >= JUMP_CHEAP && hi >= 2 * Math.max(lo, 0.005);
}

const isYes = t => (t.outcome || (t.outcome_index === 0 ? "Yes" : "No")) === "Yes";

// сделки одного направления по одному кандидату (заявка исполняется частями — их складываем) → две строки:
//   <b>купил ДА</b> Василевич-Благоевич
//      1 200 долей по 18¢ (17–19¢) = $216 · сейчас 22¢
// «сейчас» — цена того, что купили или продали: у «Нет» это 100¢ минус «Да»
function tradeBlock(g, cands) {
  const t = g[0];
  const c = cands.get(t.condition_id);
  const size = g.reduce((s, x) => s + x.size, 0);
  const usdc = g.reduce((s, x) => s + (x.usdc_size ?? x.size * x.price), 0);
  const prices = g.map(x => x.price);
  const lo = Math.min(...prices), hi = Math.max(...prices);
  const range = cents(lo) === cents(hi) ? "" : ` (${cents(lo)}–${cents(hi)})`;
  const now = c ? ` · сейчас ${cents(isYes(t) ? c.price : 1 - c.price)}` : "";
  return `<b>${t.side === "BUY" ? "купил" : "продал"} ${isYes(t) ? "ДА" : "НЕТ"}</b> ${esc(c ? short(c.name) : t.title || "?")}\n` +
    `   ${Math.round(size).toLocaleString("ru-RU")} долей по ${cents(usdc / size)}${range} = ${usd(usdc)}${now}`;
}

function summarize(trades, cands) {
  const groups = new Map();
  for (const t of [...trades].sort((a, b) => a.timestamp - b.timestamp)) {
    const key = `${t.condition_id}:${t.side}:${t.outcome}`;
    groups.set(key, [...(groups.get(key) || []), t]);
  }
  return [...groups.values()].map(g => tradeBlock(g, cands));
}

// «Василевич-Благоевич 22¢ · Шошкич 15¢ · Фриц 14¢»
function leaders(cands, n) {
  return [...cands.values()].sort((a, b) => b.price - a.price).slice(0, n).map(c => `${esc(short(c.name))} ${cents(c.price)}`).join(" · ");
}

// таблица моноширинным шрифтом: фамилия, «Да», изменение за сутки в центах
function table(cands, n) {
  const top = [...cands.values()].sort((a, b) => b.price - a.price).slice(0, n);
  const width = Math.max(...top.map(c => short(c.name).length));
  const rows = top.map(c => `${short(c.name).padEnd(width)} ${cents(c.price).padStart(5)} ${Math.abs(c.day) >= 0.005 ? points(c.day).padStart(4) : ""}`);
  return `<pre>${esc(["".padEnd(width) + "   «Да» сутки", ...rows].join("\n"))}</pre>`;
}

const tradeKey = t => `${t.transaction_hash}:${t.proxy_wallet}:${t.token_id}:${t.size}`;

export async function marketTick(env, telegram, now = Math.floor(Date.now() / 1000)) {
  const state = (await env.REPORTS.get("market", "json")) || {};
  const seen = new Set(state.seen || []);
  const jumps = { ...(state.jumps || {}) };
  const since = now - (Number(env.MARKET_LOOKBACK) || LOOKBACK); // MARKET_LOOKBACK — только для проверки
  const fresh = [];
  const errors = [];
  const messages = [];

  const cands = await candidates();

  // ценовые уведомления — первыми: они важнее всего остального и не должны попасть в «…и ещё N»
  const alerts = (await env.REPORTS.get("market_alerts", "json")) || [];
  const left = alerts.filter(a => {
    const c = cands.get(a.cid);
    if (!c || !reached(a, c.price)) return true;
    messages.push(`🔔 <b>${esc(short(c.name))}</b>: «Да» ${cents(c.price)} — ${a.op === "<" ? "ниже" : "выше"} ${a.cents}¢\n` +
      `${quotes(c)} · <a href="${EVENT_URL}/${c.slug}">рынок</a>`);
    return false;
  });
  if (left.length !== alerts.length) await env.REPORTS.put("market_alerts", JSON.stringify(left));

  // новые кандидаты: в первый раз только запоминаем список
  const names = [...cands.values()].map(c => c.name);
  let known = state.known || names;
  if (state.known) {
    for (const c of cands.values()) {
      if (!known.includes(c.name)) {
        messages.push(`🆕 Новый кандидат на рынке: <b>${esc(c.name)}</b>, «Да» ${cents(c.price)} · <a href="${EVENT_URL}/${c.slug}">рынок</a>`);
      }
    }
    known = [...new Set([...known, ...names])];
  }

  // сделки игроков из списка (activity — со сделками по лимитным заявкам, которых нет в ленте сделок рынка)
  const wallets = Object.values(WATCH);
  const results = await serial(wallets, w => api(`${DATA_API}/activity?user=${w}&event_id=${EVENT_ID}&limit=100`));
  results.forEach((r, i) => {
    if (r.status !== "fulfilled") return errors.push(r.reason?.message);
    const trades = (r.value.data || []).filter(t => t.type === "TRADE" && t.timestamp >= since && !seen.has(tradeKey(t)));
    if (!trades.length) return;
    fresh.push(...trades.map(tradeKey));
    const total = trades.reduce((s, t) => s + (t.usdc_size ?? 0), 0);
    if (total < MIN_WATCH_USD) return;
    messages.push([`👤 ${profile(wallets[i], NAMES[wallets[i]])} · ${usd(total)}`, ...summarize(trades, cands)].join("\n"));
  });

  const blocked = errors.some(e => String(e).startsWith(BLOCKED));
  // крупные сделки (лента сделок события — только «тейкеры», но крупный вход почти всегда такой)
  if (!blocked) try {
    await sleep(250);
    const { data = [] } = await api(`${DATA_API}/trades?event_id=${EVENT_ID}&limit=200`);
    for (const t of data) {
      if (t.timestamp < since || seen.has(tradeKey(t)) || NAMES[t.proxy_wallet] || t.size * t.price < BIG_USD) continue;
      fresh.push(tradeKey(t));
      const nick = t.name && !t.name.startsWith("0x") ? t.name : t.pseudonym || t.proxy_wallet.slice(0, 10);
      messages.push(`💰 Крупная сделка · ${profile(t.proxy_wallet, nick)}\n${tradeBlock([t], cands)}`);
    }
  } catch (error) {
    errors.push(error.message);
  }

  // скачки цены у кандидатов, у которых «Да» стоит хоть сколько-то
  const priced = [...cands.entries()].filter(([, c]) => c.price >= PRICED && c.yes)
    .sort((a, b) => b[1].price - a[1].price).slice(0, MAX_PRICED);
  const hours = blocked ? [] : await Promise.allSettled(priced.map(([, c]) => hour(c.yes, now)));
  hours.forEach((r, i) => {
    if (r.status !== "fulfilled") return errors.push(r.reason?.message);
    const h = r.value;
    const [id, c] = priced[i];
    if (!h || !jumped(h) || now - (jumps[id] || 0) < JUMP_COOLDOWN) return;
    jumps[id] = now;
    messages.push(`${h.now > h.hourAgo ? "📈" : "📉"} <b>${esc(short(c.name))}</b>: ${cents(h.hourAgo)} → <b>${cents(h.now)}</b> за час\n` +
      `за час от ${cents(h.min)} до ${cents(h.max)} · <a href="${EVENT_URL}/${c.slug}">рынок</a>`);
  });

  // у worker ограничено число запросов за запуск — больше MAX_MESSAGES сообщений не шлём, остальное одной строкой
  const extra = messages.length > MAX_MESSAGES ? messages.splice(MAX_MESSAGES - 1) : [];
  if (extra.length) messages.push(`…и ещё ${extra.length} — не влезло, смотри <a href="${EVENT_URL}">рынок</a>`);
  for (const text of messages) await send(env, telegram, text);
  for (const [id, at] of Object.entries(jumps)) if (now - at > 86400) delete jumps[id];
  const changed = fresh.length || !state.known || JSON.stringify(jumps) !== JSON.stringify(state.jumps || {}) ||
    known.length !== state.known.length;
  if (changed) {
    await env.REPORTS.put("market", JSON.stringify({ seen: [...fresh, ...(state.seen || [])].slice(0, KEEP), jumps, known }));
  }
  if (errors.length) console.log("market:", blocked ? "451, Polymarket не пускает отсюда — пропуск" : [...new Set(errors)].join("; "));
  return { sent: messages.length, errors };
}

// ценовые уведомления: {id, cid, op "<" или ">", cents}; срабатывают один раз по цене «Да», как на сайте Polymarket
const reached = (a, price) => (a.op === "<" ? price * 100 <= a.cents : price * 100 >= a.cents);
const quotes = c => c.ask && c.bid ? `купить ДА ${cents(c.ask)}, продать ${cents(c.bid)}` : `«Да» ${cents(c.price)}`;
const plain = s => String(s).normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/ё/g, "е").replace(/đ/g, "dj").toLowerCase();
const ALERT_HELP = "Уведомление о цене «Да» — один раз, когда дойдёт до порога (в центах, они же %):\n" +
  "/alert Фриц < 12 — когда опустится до 12¢\n/alert Шошкич > 15 — когда поднимется до 15¢\n" +
  "/alerts — список, /unalert 2 — убрать второе, /unalert all — все";

function findCandidate(cands, query) {
  const q = plain(query.trim());
  const all = [...cands.entries()];
  const exact = all.filter(([, c]) => plain(short(c.name)) === q || plain(c.name) === q);
  if (exact.length) return exact;
  return all.filter(([, c]) => plain(short(c.name)).includes(q) || plain(c.name).includes(q));
}

function alertList(alerts, cands) {
  if (!alerts.length) return "Уведомлений о цене нет";
  return "🔔 Уведомления о цене:\n" + alerts.map((a, i) => {
    const c = cands.get(a.cid);
    return `${i + 1}. ${c ? short(c.name) : a.name} ${a.op === "<" ? "≤" : "≥"} ${a.cents}¢${c ? ` (сейчас ${cents(c.price)})` : ""}`;
  }).join("\n");
}

// команды /alert, /alerts, /unalert → текст ответа (простой, без HTML)
export async function alertCommand(env, text) {
  const [, command, rest = ""] = text.trim().match(/^\/(alerts|unalert|alert)(?:@\w+)?\s*([\s\S]*)$/i) || [];
  if (!command) return null;
  const alerts = (await env.REPORTS.get("market_alerts", "json")) || [];
  const cands = await candidates();
  if (/^alerts$/i.test(command) || (/^alert$/i.test(command) && !rest.trim())) {
    return /^alert$/i.test(command) ? `${ALERT_HELP}\n\n${alertList(alerts, cands)}` : alertList(alerts, cands);
  }
  if (/^unalert$/i.test(command)) {
    if (/^(all|все|всё)$/i.test(rest.trim())) {
      await env.REPORTS.put("market_alerts", "[]");
      return "Все уведомления о цене убраны";
    }
    const n = Number(rest.trim());
    if (!Number.isInteger(n) || n < 1 || n > alerts.length) return `Нет такого номера.\n\n${alertList(alerts, cands)}`;
    alerts.splice(n - 1, 1);
    await env.REPORTS.put("market_alerts", JSON.stringify(alerts));
    return `Убрала.\n\n${alertList(alerts, cands)}`;
  }
  const m = rest.trim().match(/^(.+?)\s*(<=?|>=?|≤|≥|ниже|выше|до)\s*(\d+(?:[.,]\d+)?)\s*[¢%]?$/i);
  if (!m) return ALERT_HELP;
  const found = findCandidate(cands, m[1]);
  if (!found.length) return `Не нашла кандидата «${m[1].trim()}». На рынке: ${[...cands.values()].filter(c => c.price >= PRICED).map(c => short(c.name)).join(", ")}`;
  if (found.length > 1) return `«${m[1].trim()}» — это кто: ${found.map(([, c]) => short(c.name)).join(", ")}?`;
  const [cid, c] = found[0];
  const value = Number(m[3].replace(",", "."));
  // «до 12» — в ту сторону, где порог от текущей цены
  const op = /^(<|≤|ниже)/i.test(m[2]) ? "<" : /^(>|≥|выше)/i.test(m[2]) ? ">" : value < c.price * 100 ? "<" : ">";
  const alert = { id: Date.now(), cid, name: short(c.name), op, cents: value };
  if (reached(alert, c.price)) return `${short(c.name)}: «Да» уже сейчас ${cents(c.price)} — уведомление сработало бы сразу. Не ставлю.`;
  alerts.push(alert);
  await env.REPORTS.put("market_alerts", JSON.stringify(alerts));
  return `Поставила: ${short(c.name)} ${op === "<" ? "≤" : "≥"} ${value}¢, сейчас ${cents(c.price)}. Проверяю каждые 2 минуты, сработает один раз.` +
    `\n\n${alertList(alerts, cands)}`;
}

// POST /market — новости от сборки
export async function marketNews(request, env, telegram) {
  const { items = [] } = await request.json();
  if (!items.length) return { sent: 0 };
  let top = "";
  try {
    top = leaders(await candidates(), 4);
  } catch (error) {
    console.log("market news prices:", error.message);
  }
  const lines = items.slice(0, 10).map(i => `• <a href="${esc(i.url)}">${esc(i.source)}</a>: ${esc(i.ru || i.title)}`);
  await send(env, telegram, [`📰 <b>Новости о выборе премьера</b>`, ...lines, top ? `\n«Да» сейчас: ${top}` : ""]
    .filter(Boolean).join("\n"));
  return { sent: items.length };
}

// /poly — цены кандидатов и позиции игроков из списка
export async function marketStatus(env) {
  const cands = await candidates();
  const alerts = env ? (await env.REPORTS.get("market_alerts", "json")) || [] : [];
  const entries = Object.entries(WATCH);
  const rows = await serial(entries, async ([nick, w]) => {
    const { data = [] } = await api(`${DATA_API}/positions?user=${w}&event_id=${EVENT_ID}&limit=100`);
    const held = data.filter(x => (x.current_value || 0) >= 20).sort((a, b) => b.current_value - a.current_value);
    if (!held.length) return null;
    return [profile(w, nick), ...held.slice(0, 4).map(x => {
      const pnl = x.total_pnl ?? x.unrealized_pnl ?? 0;
      const name = short(cands.get(x.condition_id)?.name || x.group_item_title || "?");
      return `   ${x.outcome === "Yes" ? "ДА" : "НЕТ"} ${esc(name)}: ${usd(x.current_value)} · вход ${cents(x.avg_price)}, сейчас ` +
        `${cents(x.current_price)} · ${pnl >= 0 ? "+" : "−"}${usd(Math.abs(pnl))}`;
    })].join("\n");
  });
  const held = rows.flatMap(r => r.status === "fulfilled" && r.value ? [r.value] : []);
  const failed = rows.filter(r => r.status !== "fulfilled").length;
  if (failed) console.log("market status:", rows.find(r => r.status !== "fulfilled").reason?.message);
  return [
    `<b><a href="${EVENT_URL}">Следующий премьер Сербии</a></b>`,
    table(cands, 10),
    held.length ? `<b>Позиции игроков из списка</b> (от $20)\n${held.join("\n")}` : failed ? "" : "Игроки из списка сейчас ничего не держат",
    alerts.length ? esc(alertList(alerts, cands)) : "",
    failed ? `<i>Не загрузились позиции ${failed} из ${entries.length} игроков: Polymarket ограничил запросы, повторите /poly через минуту</i>` : "",
  ].filter(Boolean).join("\n\n");
}
