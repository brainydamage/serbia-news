// Монитор рынка Polymarket «Следующий премьер Сербии» (личный, к сайту не относится): все кандидаты события.
// С 09.12.2026 — два уровня (до того чат был таким шумным, что его не читали: каждый скачок в пустом стакане, каждая сделка
// игрока от $100, каждый пересказ одной новости шестью изданиями).
// Сразу, со звуком — только то, на что есть смысл реагировать; cron каждые 2 минуты (wrangler.toml → scheduled):
//   🔔 свой порог цены (/alert), 📌 своя заявка (/order);
//   ⭐ свой кандидат (/focus): цена «Да» сдвинулась за час на FOCUS_JUMP — с причиной: крупные сделки и новости о нём;
//   🕵️ возможный инсайдер (INSIDERS) купил или продал на INSIDER_USD и больше за раз;
//   🚀 / ⬇️ чужой кандидат прошёл в лидеры (держится от LEAD) или выбыл (держится ниже OUT) — см. level;
//   🚨 новая история о выборе премьера (POST /market от сборки) — одна строка на тему, пересказы её же — уже нет. Когда исход
//     почти решён (лидер от SETTLED, с 24.12), — только вехи: голосование, избрание, срыв (milestones.js), в сводке тоже;
//   🆕 на рынке появился новый кандидат (Polymarket переименовал заготовку «Person X» — так 26.10 появился Саичич).
// Тихо, сводкой (🗞) в DIGEST_HOURS по Белграду, не ночью: цены лидеров и своих за время с прошлой сводки, что купили и
//   продали 👤 и 🕵️ (activity — история, копить не нужно), новости по темам: о выборе премьера и со своими кандидатами,
//   сделки бумажной копии игрока (📝, /copy — paper.js, свой cron).
// POST /market {items: [{url, source, title, ru, date, mentions, selection, story}]} — от сборки (build.py, market_news.py)
//   после разбора тем: story — тема сайта, по ней пересказы одной новости склеиваются.
// Бот: «/poly» — цены кандидатов и что держат игроки из списка; «/poly_here» в любом чате с ботом — слать монитор туда;
//   «/alert Фриц < 12» — 🔔 один раз, когда цена «Да» кандидата дойдёт до порога (см. alertCommand), KV "market_alerts";
//   «/focus Гашич 10» — ⭐ свой кандидат (10 — цена входа, ¢): скачки от FOCUS_JUMP сразу, новости о нём — в сводке;
//   KV "market_focus" и "market_focus_news" (новости к скачку);
//   «/order Гашич купить 9 280» — 📌 своя лимитная заявка: цена подошла близко, исполнилась, пропала из стакана (см. watchOrder),
//   KV "market_orders"; «/wallet 0x…» — свой кошелёк, по его сделкам видно исполнение, KV "market_wallet".
// Куда: MARKET_CHAT_ID, без него — чат, где сказали «/poly_here» (KV "market_chat"); пока такого нет, монитор молчит, только
// запоминает увиденное — чат жалоб не засоряем. Состояние — KV "market": какие сделки уже видели, когда была последняя
// тревога о цене своего кандидата, уровни кандидатов (levels), прошлая сводка (digest), известные кандидаты. Новости для
// сводки — KV "market_digest_news", объявленные темы — "market_stories". Пишем в KV, только когда что-то поменялось:
// лимит записей KV общий с остальным worker.

import { paperLines } from "./paper.js";
import { milestone, MILESTONES } from "./milestones.js";

const EVENT_ID = "655483";
const EVENT_URL = "https://polymarket.com/event/next-prime-minister-of-serbia-20260629223938642";
const GAMMA_API = "https://gamma-api.polymarket.com";
const DATA_API = "https://data-api.polymarket.com/v2";

// ник → кошелёк. Почему они — справа (результат на сербских политических рынках на 03.12.2026)
export const WATCH = {
  X1234567: "0x23483ad0a5dac45f24915f7a4351c8c2650bc794", // 561 сделка с апреля, плюс на 6 событиях из 10
  "0x5ar": "0x5f9ce1a75bf6406ba464f831b9e38fe98ce4f2bd", // ночь выборов 25.10 (+$24k за 2,5 часа), Саичич
  Gohst: "0x2d4bf8f846bf68f43b9157bf30810d334ac6ca7a", // «Нет» Вучичу-премьеру по 19¢ (+$27k), «Нет» Шошкичу по 39¢
  "0xc47c": "0xc47c9c4c0fa94798e28acaa752d337880f93fa04", // «Нет» Вучичу-премьеру по 43¢
  Dekii: "0x9924be9003ff836e1b2372a327671f5d6d1c86d3", // 481 сделка, плюс на 3 событиях из 3; дешёвые «Да» на малоизвестных
  mamboNB5: "0x1c00ba291e7f9c2a229b8b8bdf717dbfdb5e7af4", // плюс на 4 событиях из 4
  QubiBg: "0x9b43f18a489080d170fd17d9dbd5e8c8ab64a7cb", // +$20k, 138 сделок
  "drugi.mlaz": "0x9c4c9eec3e58002b3f4f449f3a00c0e845719173", // +$19k, плюс на 3 событиях из 4
  Maki777: "0xf84f76dffa64a443452bee55d2399b45e1895c5c", // +$30k, плюс на 4 событиях из 6
  "88888x88888": "0x640b954ebc87c7b68749c763d8f611c3421554b5", // +$307k на Сербии: «Студенческая листа», «Нет» Вучичу-премьеру
  izcikagamoji: "0xa8e32b4e1a98defbf1c562ae0ac1e12a105aade8", // +$87k: «Нет» Вучичу-премьеру и «Объединённой Сербии»
  rangic: "0x9c8219755968955b0518d52cfe5d4380a772a6c1", // самый крупный держатель «Да» Шошкичу (14k долей по 39¢)
};

// возможные инсайдеры (отбор 08.12.2026): кошелёк с одной-двумя ставками, вход за часы или дни до скачка цены. Доказательства
// нет — тех, кто так же рано вошёл и не угадал, в топе держателей не видно; но новый вход такого кошелька стоит видеть сразу
export const INSIDERS = {
  awkwardwalrus9267: "0x94308bdd2d8dfbc31389cd21d865c268969a984f", // создан 06.12, «Да» Шошкичу по 13¢ в 21:27 — за полчаса до 14→34¢
  "Horrible-Writing": "0x3578012406580a1cb6018df5c7ec8943b9d831e4", // создан 04.12, «Да» Шошкичу по 8–12¢ на дне, за 2 дня до скачка
  Remigrationist: "0xa34744c19eaeface3866faf8d8d02f895b98bc9e", // создан 05.12, «Да» Шошкичу по 21¢ и Спасоевич Бркич
  Najni: "0x145b3509dea2102f6ac87008dc4d95b8e078ef11", // 02.12 «Да» Василевич-Благоевич по 3¢, за сутки до 2→25¢
  Jvgysk: "0x9e4d43a2166fb8759c658c38b6f03c3060e10d2f", // Милутинович по 3¢ → продал по 34¢; с 07.12 набирает «Да» Гашичу
  stikan: "0x1e6853affad2374e02ed2714fc83e25e07ac0be3", // 25.10 «Студенческая листа» по 29¢ → 99.6¢; 08.12 в 23:19 «Нет» Шошкичу на $3.8k — 38→9¢
  ZT2b: "0xbc3c2a3d080988c00041d68a70eaa098c48e33e6", // не новый (343 сделки по Сербии, был в WATCH): 09.12 в 00:27 сбросил Спасоевич-Бркич 58→39¢,
  // в 00:30 одной заявкой выкупил Гашича 8→37¢ — за 33 минуты до первой новости о мандатаре (Danas, 01:03)
  Hadzidzi: "0x2bc73d7a799e8d1de9a9112378a6cd425ff29d93", // создан 28.11, только этот рынок: 09.12 в 18:57 продал всего Гашича по 55¢ и
  // взял «Да» Шошкичу по 18¢ — часа за 2,5 до конца встречи в «Метрополе», где Гашича не поддержали (добавлен 23.12)
  wisewisewind: "0xcdfb742c864b7011725b3b851291e326971497a0", // «Студенческая листа» на $101k → $294k; 21.12 в 23:05–23:46 «Да» Шошкичу
  // на $37k (65→99¢), за сутки до итога голосования (добавлен 23.12)
};

const INSIDER_USD = 200; // 🕵️ сразу — от стольких за запуск; меньше — только в сводке
const DIGEST_USD = 20; // в сводке — игроки, купившие или продавшие за период хотя бы на столько
const LEAD = 0.2; // 🚀 в лидеры: «Да» все последние 10 минут не ниже этого
const LEAD_KEEP = 0.15; // из лидеров — когда все 10 минут ниже этого (не дёргаемся на пустом стакане)
const OUT = 0.05; // ⬇️ выбыл: все 10 минут ниже этого
// Исход почти решён: у лидера «Да» от стольких — из новостей остаются только вехи. Упадёт ниже — снова идёт борьба, и новости
// о выборе премьера сами возвращаются целиком
const SETTLED = 0.8;
const MILESTONE_PAUSE = 12 * 3600; // о вехе одного вида — не чаще: её пересказывают двадцать изданий
const QUIET_MOVE = 0.03; // тихая сводка без новостей и сделок: сдвиг цены меньше этого — не повод её слать
const DIGEST_HOURS = [9, 12, 15, 18, 21]; // 🗞 сводка — в эти часы по Белграду; ночью нет, утренняя — за ночь
const TZ = "Europe/Belgrade";
const PRICED = 0.02; // за ценой следим у кандидатов от стольких; остальные — копеечные лотерейные билеты
const MAX_PRICED = 12; // и не больше стольких: запросов к истории цен — по одному на кандидата
const LOOKBACK = 20 * 60; // сделки за столько секунд назад: cron бывает с опозданием, а сделка появляется в API не сразу
const KEEP = 300;
const FOCUS_JUMP = 0.05; // у своих кандидатов (/focus) — скачок от 5¢ за час (до 09.12 — от 2¢: слишком часто)
const FOCUS_COOLDOWN = 30 * 60;
const FOCUS_NEWS_HOURS = 12; // к скачку — новости о кандидате за столько часов
const MAX_MESSAGES = 8; // сколько последних сделок помним, чтобы не прислать дважды

const PLAYERS = [...Object.entries(WATCH).map(([nick, w]) => ({ nick, w, insider: false })),
  ...Object.entries(INSIDERS).map(([nick, w]) => ({ nick, w, insider: true }))];
const NAMES = Object.fromEntries(PLAYERS.map(({ nick, w }) => [w, nick]));

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

// data-api отвечает 429, если спрашивать часто: адреса Cloudflare у него общие с чужими worker. 04.12 так пропали позиции в
// /poly и сделки в cron — поэтому один повтор с паузой, а запросы к data-api — по одному (serial). Больше повторов нельзя:
// на бесплатном тарифе за запуск — не больше 50 запросов наружу: у cron без повторов их до ~47 (gamma, 21 игрок, лента,
// до 13 историй цен, свой кошелёк для /order, до 8 сообщений), поэтому повторяем, только пока запросов меньше RETRY_UNTIL.
// 451 — Polymarket не пускает из страны, где Cloudflare запустил cron (место каждый раз своё, 04.12 так был примерно
// каждый четвёртый запуск): дальше не спрашиваем, следующий запуск через 2 минуты догонит — сделки берём за LOOKBACK
const BLOCKED = "451";
const RETRY_UNTIL = 38;
let calls = 0; // запросов к Polymarket за запуск (marketTick обнуляет)

async function api(url) {
  for (let attempt = 0; ; attempt++) {
    calls++;
    const response = await fetch(url, { headers: { "User-Agent": "vestomat-market" } });
    if (response.status === 429 && attempt < 1 && calls < RETRY_UNTIL) {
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

// silent — без звука (сводка)
async function send(env, telegram, text, silent = false) {
  const chat = await marketChat(env);
  if (!chat) return null;
  return telegram(env, "sendMessage", { chat_id: chat, text: text.slice(0, 4000), parse_mode: "HTML", link_preview_options: { is_disabled: true },
    ...(silent ? { disable_notification: true } : {}) });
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

// цена «Да» сейчас, час назад, мин и макс за час, мин и макс за 10 минут (для уровня) и span секунд назад (для сводки).
// История — из data-api v2: clob /prices-history Polymarket закрыл (410 «retired»; замечено 16.12, когда рост Шошкича
// 36→47¢ прошёл без ⭐ и 🚀). Точки идут по возрастанию времени, последняя — текущая цена
async function hour(token, now, span = 3600) {
  const step = span > 4 * 3600 ? 300 : 60; // история с шагом в минуту, за долгую ночь — в пять
  const { data = [] } = await api(`${DATA_API}/prices-history?tokenId=${token}&start=${now - span - 300}&end=${now}` +
    `&bucketSeconds=${step}`);
  const history = data.map(h => ({ t: h.timestamp, p: h.price }));
  if (!history.length) return null;
  const at = s => (history.find(h => h.t >= now - s) || history[0]).p;
  const within = s => { const ps = history.filter(h => h.t >= now - s).map(h => h.p); return ps.length ? ps : [history.at(-1).p]; };
  const hr = within(3600), ten = within(600);
  return { now: history.at(-1).p, hourAgo: at(3600), ago: at(span), min: Math.min(...hr), max: Math.max(...hr),
    min10: Math.min(...ten), max10: Math.max(...ten) };
}

// уровень кандидата по последним 10 минутам: lead — лидер, out — выбыл, mid — между. Из лидеров и в выбывшие — только когда
// цена там держится: ночью 09.12 пустой стакан водил Спасоевич-Бркич 57→23→58→13¢ за полчаса
function level(h, prev) {
  if (h.min10 >= LEAD) return "lead";
  if (h.max10 < OUT) return "out";
  if (prev === "lead" && h.max10 >= LEAD_KEEP) return "lead";
  if (prev === "out" && h.min10 < OUT * 1.5) return "out";
  return "mid";
}

// час и дата по Белграду: сводка привязана к местному времени
function belgrade(now) {
  const parts = new Intl.DateTimeFormat("en-GB", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(new Date(now * 1000));
  const get = type => parts.find(p => p.type === type).value;
  return { day: `${get("year")}-${get("month")}-${get("day")}`, hour: Number(get("hour")), minute: Number(get("minute")), time: `${get("hour")}:${get("minute")}` };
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

function summarize(trades, cands, note = () => "") {
  const groups = new Map();
  for (const t of [...trades].sort((a, b) => a.timestamp - b.timestamp)) {
    const key = `${t.condition_id}:${t.side}:${t.outcome}`;
    groups.set(key, [...(groups.get(key) || []), t]);
  }
  return [...groups.values()].map(g => tradeBlock(g, cands) + note(g));
}

// к сделке инсайдера — что у него с этим исходом теперь (positions): у продажи — по чём покупал, сколько заработал на ней и
// сколько осталось, у покупки — сколько держит. 09.12 Jvgysk продал Гашича на $2 190, и из сообщения было не понять, вышел
// он или снял прибыль (снял: продал половину, купленную по 13¢)
function positionNote(positions) {
  return g => {
    const t = g[0];
    const p = positions.find(x => x.condition_id === t.condition_id && x.outcome === t.outcome);
    if (!p) return t.side === "SELL" ? "\n   вышел полностью" : "";
    const left = Math.round(p.current_size || 0);
    if (t.side === "BUY") return `\n   теперь держит ${left.toLocaleString("ru-RU")} долей по средней ${cents(p.avg_price)}`;
    const size = g.reduce((s, x) => s + x.size, 0), got = g.reduce((s, x) => s + (x.usdc_size ?? x.size * x.price), 0);
    const profit = got - size * p.avg_price;
    const share = Math.round(size / (size + left) * 100);
    return `\n   покупал по ${cents(p.avg_price)}: ${profit >= 0 ? "+" : "−"}${usd(Math.abs(profit))} на этой продаже · ` +
      (left ? `продал ${share}%, осталось ${left.toLocaleString("ru-RU")} долей` : "вышел полностью");
  };
}

// «Василевич-Благоевич 22¢ · Шошкич 15¢ · Фриц 14¢»
function leaders(cands, n) {
  return [...cands.values()].sort((a, b) => b.price - a.price).slice(0, n).map(c => `${esc(short(c.name))} ${cents(c.price)}`).join(" · ");
}

// цены для /poly: лидеры строкой на кандидата («Шошкич 49¢ · за сутки +40¢»), остальные — одной строкой.
// Не таблица: моноширинная таблица на телефоне переносилась и не читалась
function table(cands, n, lines = 5) {
  const top = [...cands.values()].sort((a, b) => b.price - a.price).slice(0, n);
  const day = c => Math.abs(c.day) >= 0.005 ? ` · за сутки ${points(c.day)}¢` : "";
  const rows = top.slice(0, lines).map(c => `<b>${esc(short(c.name))}</b> ${cents(c.price)}${day(c)}`);
  const rest = top.slice(lines).map(c => `${esc(short(c.name))} ${cents(c.price)}`).join(" · ");
  return [...rows, rest && `<i>Ещё: ${rest}</i>`].filter(Boolean).join("\n");
}

const tradeKey = t => `${t.transaction_hash}:${t.proxy_wallet}:${t.token_id}:${t.size}`;

export async function marketTick(env, telegram, now = Math.floor(Date.now() / 1000)) {
  calls = 0;
  const state = (await env.REPORTS.get("market", "json")) || {};
  const seen = new Set(state.seen || []);
  const jumps = { ...(state.jumps || {}) };
  const levels = { ...(state.levels || {}) };
  let digest = state.digest || null; // {slot: "2026-12-09 12", at} — прошлая сводка
  const since = now - (Number(env.MARKET_LOOKBACK) || LOOKBACK); // MARKET_LOOKBACK — только для проверки
  const fresh = [];
  const errors = [];
  const messages = [];

  const cands = await candidates();
  const focus = (await env.REPORTS.get("market_focus", "json")) || [];
  const focused = new Map(focus.filter(f => cands.has(f.cid)).map(f => [f.cid, f]));
  const top = []; // 🔔 📌 ⭐ 🕵️ — первыми

  // сводка: пора, если сейчас час сводки по Белграду и в этот час её ещё не было (первый запуск в этот час)
  const local = belgrade(now);
  const slot = DIGEST_HOURS.includes(local.hour) ? `${local.day} ${local.hour}` : null;
  const due = slot && digest?.slot !== slot && !env.MARKET_NO_DIGEST;
  const from = Math.max(digest?.at || now - 3 * 3600, now - 14 * 3600); // сводка — с прошлой, но не дальше 14 часов

  // ценовые уведомления — первыми: они важнее всего остального и не должны попасть в «…и ещё N»
  const alerts = (await env.REPORTS.get("market_alerts", "json")) || [];
  const left = alerts.filter(a => {
    const c = cands.get(a.cid);
    if (!c || !reached(a, c.price)) return true;
    top.push(`🔔 <b>${esc(short(c.name))}</b>: «Да» ${cents(c.price)} — ${a.op === "<" ? "ниже" : "выше"} ${a.cents}¢\n` +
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

  // сделки игроков из списка (activity — со сделками по лимитным заявкам, которых нет в ленте сделок рынка). Сразу —
  // только 🕵️ от INSIDER_USD; остальное увидит сводка: activity — история, её не надо копить
  const results = await serial(PLAYERS, ({ w }) => api(`${DATA_API}/activity?user=${w}&event_id=${EVENT_ID}&limit=100`));
  for (const [i, r] of results.entries()) {
    if (r.status !== "fulfilled") {
      errors.push(r.reason?.message);
      continue;
    }
    const { nick, w, insider } = PLAYERS[i];
    if (!insider) continue;
    const trades = (r.value.data || []).filter(t => t.type === "TRADE" && t.timestamp >= since && !seen.has(tradeKey(t)));
    if (!trades.length) continue;
    fresh.push(...trades.map(tradeKey));
    const total = trades.reduce((s, t) => s + (t.usdc_size ?? 0), 0);
    if (total < INSIDER_USD) continue;
    let positions = null;
    try {
      positions = (await api(`${DATA_API}/positions?user=${w}&event_id=${EVENT_ID}&limit=100`)).data || [];
    } catch (error) {
      errors.push(error.message);
    }
    top.push([`🕵️ <b>Возможный инсайдер</b> · ${profile(w, nick)} · ${usd(total)}`,
      ...summarize(trades, cands, positions ? positionNote(positions) : undefined)].join("\n"));
  }
  const blocked = errors.some(e => String(e).startsWith(BLOCKED));
  // сводке нужны сделки всех игроков: если часть не загрузилась (429), ждём следующего запуска, но не дольше получаса —
  // 09.12 в 09:01 сводка сказала «игроки не торговали», а Jvgysk в 08:31 продал Гашича на $2 190
  const unloaded = results.filter(r => r.status !== "fulfilled").length;

  // лента сделок события — только к скачку своего кандидата (крупные сделки перед ним): берём, когда понадобится
  let feed = null;
  const getFeed = async () => {
    if (feed === null) try {
      await sleep(250);
      feed = (await api(`${DATA_API}/trades?event_id=${EVENT_ID}&limit=200`)).data || [];
    } catch (error) {
      errors.push(error.message);
      feed = [];
    }
    return feed;
  };

  // цены: свои кандидаты, те, у кого «Да» стоит хоть сколько-то, и бывшие лидеры (чтобы заметить, как они выбывают)
  const priced = [...cands.entries()].filter(([, c]) => c.price >= PRICED && c.yes)
    .sort((a, b) => b[1].price - a[1].price).slice(0, MAX_PRICED);
  const more = [...focused.keys(), ...Object.keys(levels).filter(id => levels[id] !== "out")];
  for (const id of more) if (!priced.some(([pid]) => pid === id) && cands.get(id)?.yes) priced.push([id, cands.get(id)]);
  const focusNews = focused.size ? (await env.REPORTS.get("market_focus_news", "json")) || [] : [];
  const hours = blocked ? [] : await Promise.allSettled(priced.map(([, c]) => hour(c.yes, now, due ? now - from : 3600)));
  const prices = new Map(); // id → история, для сводки
  for (const [i, r] of hours.entries()) {
    if (r.status !== "fulfilled") {
      errors.push(r.reason?.message);
      continue;
    }
    const h = r.value;
    const [id, c] = priced[i];
    if (!h) continue;
    prices.set(id, h);
    const f = focused.get(id);
    if (f) {
      // прошлое сообщение о скачке: {at, p}. Тот же скачок ещё час виден в окне «за час» — повторяем, только если цена
      // с прошлого сообщения ушла ещё на столько же (04.12 Гашич «16¢ → 13¢» пришёл дважды за 16 минут)
      const last = typeof jumps[id] === "number" ? { at: jumps[id], p: null } : jumps[id] || { at: 0, p: null };
      const repeat = last.p !== null && now - last.at < 3 * 3600 && Math.abs(h.now - last.p) < FOCUS_JUMP;
      if (Math.abs(h.now - h.hourAgo) < FOCUS_JUMP || now - last.at < FOCUS_COOLDOWN || repeat) continue;
      jumps[id] = { at: now, p: h.now };
      const trades = (await getFeed()).filter(t => t.condition_id === id && t.timestamp >= now - 3600);
      top.push(focusJump(c, f, h, trades, focusNews.filter(n => n.at > last.at), now));
      continue;
    }
    // чужой кандидат — только смена уровня. Кого ещё не видели (state.levels пуст — первый запуск), запоминаем молча;
    // кого видели копеечным (нет в levels), считаем выбывшим: прыжок 1→30¢ тоже должен прийти
    const prev = levels[id] || (state.levels ? "out" : null);
    const now_ = level(h, prev);
    levels[id] = now_;
    // выбывших — только тех, кто был лидером или за час упал с 10¢ и выше: дрожание дешёвых вокруг 5¢ не новость
    if (!prev || now_ === prev || now_ === "mid" || (now_ === "out" && prev !== "lead" && h.max < 0.1)) continue;
    messages.push(now_ === "lead"
      ? `🚀 <b>${esc(short(c.name))}</b> — в лидерах: «Да» ${cents(h.now)}, час назад ${cents(h.hourAgo)}\n${quotes(c)} · <a href="${EVENT_URL}/${c.slug}">рынок</a>`
      : `⬇️ <b>${esc(short(c.name))}</b> выбывает: «Да» ${cents(h.now)}, час назад ${cents(h.hourAgo)} · <a href="${EVENT_URL}/${c.slug}">рынок</a>`);
  }
  // кандидат пропал из события (Polymarket закрыл рынок) — забываем
  for (const id of Object.keys(levels)) if (!cands.has(id)) delete levels[id];

  // 📌 свои лимитные заявки (/order): цена подошла близко, исполнилась, пропала из стакана
  const orders = (await env.REPORTS.get("market_orders", "json")) || [];
  if (orders.length) {
    const wallet = await env.REPORTS.get("market_wallet");
    let mine = null; // сделки своего кошелька; null — не знаем (кошелёк не задан или Polymarket не ответил)
    if (wallet && !blocked) try {
      await sleep(250);
      mine = ((await api(`${DATA_API}/activity?user=${wallet}&event_id=${EVENT_ID}&limit=100`)).data || []).filter(t => t.type === "TRADE");
    } catch (error) {
      errors.push(error.message);
    }
    const before = JSON.stringify(orders);
    const kept = orders.filter(o => watchOrder(o, cands.get(o.cid), mine, now, top));
    if (JSON.stringify(kept) !== before) await env.REPORTS.put("market_orders", JSON.stringify(kept));
  }

  messages.unshift(...top);
  // у worker ограничено число запросов за запуск — больше MAX_MESSAGES сообщений не шлём, остальное одной строкой
  const extra = messages.length > MAX_MESSAGES ? messages.splice(MAX_MESSAGES - 1) : [];
  if (extra.length) messages.push(`…и ещё ${extra.length} — не влезло, смотри <a href="${EVENT_URL}">рынок</a>`);
  for (const text of messages) await send(env, telegram, text);

  // 🗞 сводка — тихо. Без цен (Polymarket не ответил) не шлём: следующий запуск в этот же час попробует снова
  if (due && prices.size && !blocked && (!unloaded || local.minute >= 30) && await marketChat(env)) {
    const quiet = isSettled(cands);
    const news = ((await env.REPORTS.get("market_digest_news", "json")) || []).filter(n => n.at > from && (!quiet || n.kind));
    const paper = await paperLines(env, from).catch(error => (errors.push(error.message), []));
    const traded = results.some(r => (r.value?.data || []).filter(t => t.type === "TRADE" && t.timestamp > from)
      .reduce((sum, t) => sum + (t.usdc_size ?? 0), 0) >= DIGEST_USD);
    const moved = [...prices].some(([id, h]) => Math.abs(cands.get(id).price - h.ago) >= QUIET_MOVE);
    if (!quiet || news.length || paper.length || traded || moved) {
      await send(env, telegram, digestText({ cands, prices, focused, results, news, paper, from, now }), true);
      digest = { slot, at: now };
    } else digest = { slot, at: from }; // сказать нечего: этот час пропускаем, следующая сводка — и за него
  }

  for (const [id, j] of Object.entries(jumps)) if (now - (j.at ?? j) > 86400) delete jumps[id];
  const changed = fresh.length || !state.known || JSON.stringify(jumps) !== JSON.stringify(state.jumps || {}) ||
    known.length !== state.known.length || JSON.stringify(levels) !== JSON.stringify(state.levels || {}) ||
    digest?.slot !== state.digest?.slot;
  if (changed) {
    await env.REPORTS.put("market", JSON.stringify({ seen: [...fresh, ...(state.seen || [])].slice(0, KEEP), jumps, known, levels, digest }));
  }
  if (errors.length) console.log("market:", blocked ? "451, Polymarket не пускает отсюда — пропуск" : [...new Set(errors)].join("; "));
  return { sent: messages.length + (digest?.slot !== state.digest?.slot ? 1 : 0), errors };
}

// 🗞 сводка: цены своих и лидеров за период, сделки игроков по строке, новости по теме на строку
function digestText({ cands, prices, focused, results, news, paper = [], from, now }) {
  const unloaded = results.filter(r => r.status !== "fulfilled").length;
  const head = `🗞 <b>Сводка с ${belgrade(from).time}</b> · <a href="${EVENT_URL}">рынок</a>`;
  // цены: свои — первыми, потом лидеры (до 5), у кого есть история
  const ids = [...focused.keys(), ...[...cands.entries()].filter(([id]) => !focused.has(id) && prices.has(id))
    .sort((a, b) => b[1].price - a[1].price).slice(0, 5).map(([id]) => id)].filter(id => prices.has(id));
  // строкой на кандидата, без таблицы: моноширинная таблица на телефоне переносилась и не читалась
  const rows = ids.map(id => {
    const c = cands.get(id), h = prices.get(id), f = focused.get(id);
    const d = c.price - h.ago; // «сейчас» — цена Polymarket, как в /poly и в остальных сообщениях
    const move = Math.abs(d) >= 0.005 ? ` (${points(d)}¢)` : "";
    const pct = f?.entry ? Math.round((c.price * 100 / f.entry - 1) * 100) : 0;
    const entry = f?.entry ? ` · вход ${f.entry}¢: ${pct >= 0 ? "+" : "−"}${Math.abs(pct)}%` : "";
    return `${f ? "⭐ " : ""}<b>${esc(short(c.name))}</b> ${cents(c.price)}${move}${entry}`;
  });

  // игроки: по строке на игрока — что и по чём купил или продал за период
  const players = [];
  results.forEach((r, i) => {
    if (r.status !== "fulfilled") return;
    const trades = (r.value.data || []).filter(t => t.type === "TRADE" && t.timestamp > from);
    const total = trades.reduce((s, t) => s + (t.usdc_size ?? 0), 0);
    if (total < DIGEST_USD) return;
    const groups = new Map();
    for (const t of trades) {
      const key = `${t.condition_id}:${t.side}:${t.outcome}`;
      groups.set(key, [...(groups.get(key) || []), t]);
    }
    const parts = [...groups.values()].map(g => {
      const usdc = g.reduce((s, x) => s + (x.usdc_size ?? x.size * x.price), 0), size = g.reduce((s, x) => s + x.size, 0);
      const c = cands.get(g[0].condition_id);
      return { usdc, text: `${g[0].side === "BUY" ? "купил" : "продал"} ${isYes(g[0]) ? "ДА" : "НЕТ"} ${esc(c ? short(c.name) : "?")} ${usd(usdc)} по ${cents(usdc / size)}` };
    }).sort((a, b) => b.usdc - a.usdc);
    const { nick, w, insider } = PLAYERS[i];
    players.push({ insider, total, text: `${insider ? "🕵️" : "👤"} ${profile(w, nick)}: ${parts.slice(0, 3).map(p => p.text).join("; ")}` +
      (parts.length > 3 ? ` и ещё ${parts.length - 3}` : "") });
  });
  players.sort((a, b) => b.insider - a.insider || b.total - a.total);

  // новости: по теме — строка (заголовок первого издания и сколько ещё); свои кандидаты и выбор премьера
  const focusNames = new Set([...focused.values()].map(f => f.name));
  const stories = [];
  for (const n of news) {
    const s = stories.find(x => sameStory(x.items[0], n));
    if (s) s.items.push(n);
    else stories.push({ items: [n] });
  }
  const lines = stories.map(s => {
    const first = s.items[0];
    const star = s.items.some(n => (n.mentions || []).some(m => focusNames.has(m)));
    const more = new Set(s.items.map(n => n.source)).size - 1;
    return { star, n: s.items.length, text: `• ${star ? "⭐ " : ""}<a href="${esc(first.url)}">${esc(first.source)}</a>: ${esc(first.title)}` +
      (more > 0 ? ` <i>(+${more} изд.)</i>` : "") };
  }).sort((a, b) => b.n - a.n).slice(0, 8);

  return [
    head,
    `<b>«Да» и сдвиг за период</b>\n${rows.join("\n")}`,
    players.length ? `<b>Игроки</b>\n${players.slice(0, 10).map(p => p.text).join("\n")}` : "Игроки из списка не торговали",
    unloaded ? `<i>Не загрузились сделки ${unloaded} из ${PLAYERS.length} игроков: Polymarket ограничил запросы</i>` : "",
    lines.length ? `<b>Новости</b> (${stories.length} ${themes(stories.length)})\n${lines.map(l => l.text).join("\n")}` : "",
    paper.length ? `<b>Бумажная копия</b> · итог — /copies\n${paper.join("\n")}` : "",
  ].filter(Boolean).join("\n\n");
}

// «1 тема», «3 темы», «5 тем»
const themes = n => n % 10 === 1 && n % 100 !== 11 ? "тема" : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? "темы" : "тем";

// одна ли это история: та же тема сайта, а без темы — похожие заголовки (общих слов из 4+ букв — от 60% и не меньше трёх)
const words = t => new Set(plain(t || "").replace(/[^\p{L}\s]/gu, " ").split(/\s+/).filter(w => w.length >= 4));
function sameStory(a, b) {
  if (a.story && b.story) return a.story === b.story;
  const x = words(a.title), y = words(b.title);
  const common = [...x].filter(w => y.has(w)).length;
  return common >= 3 && common >= 0.6 * Math.min(x.size, y.size);
}

const nickOf = t => t.name && !t.name.startsWith("0x") ? t.name : t.pseudonym || t.proxy_wallet.slice(0, 10);
const ago = (at, now) => { const m = Math.round((now - at) / 60); return m < 60 ? `${m} мин назад` : `${Math.round(m / 60)} ч назад`; };

// «ваш вход 10¢: +20%» — к сообщениям о своём кандидате, если цену входа сказали в /focus
function yours(c, f) {
  if (!c || !f?.entry) return "";
  const change = Math.round((c.price * 100 / f.entry - 1) * 100);
  return `\nваш вход ${f.entry}¢ → сейчас ${cents(c.price)}: ${change >= 0 ? "+" : "−"}${Math.abs(change)}%`;
}

// скачок своего кандидата: что было за час — крупные сделки по нему и новости о нём перед этим (только те, что ещё не
// показывали в прошлом сообщении о его скачке — news уже отобраны)
function focusJump(c, f, h, trades, news, now) {
  const big = trades.filter(t => t.size * t.price >= 50).sort((a, b) => b.size * b.price - a.size * a.price).slice(0, 3);
  const mine = news.filter(n => n.name === c.name && now - n.at <= FOCUS_NEWS_HOURS * 3600).slice(-3);
  return [
    `⭐${h.now > h.hourAgo ? "📈" : "📉"} <b>${esc(short(c.name))}</b>: ${cents(h.hourAgo)} → <b>${cents(h.now)}</b> за час` + yours(c, f),
    `мин ${cents(h.min)} · макс ${cents(h.max)} · ${quotes(c)} · <a href="${EVENT_URL}/${c.slug}">рынок</a>`,
    big.length ? `<b>Крупные сделки за час</b>\n${big.map(t => `${tradeBlock([t], cands0(c, t))} · ${esc(nickOf(t))}`).join("\n")}` : "",
    mine.length ? `<b>Новости о нём</b>\n${mine.map(n => `• <a href="${esc(n.url)}">${esc(n.source)}</a>: ${esc(n.title)} (${ago(n.at, now)})`).join("\n")}`
      : "Новых новостей о нём не было",
  ].filter(Boolean).join("\n");
}
const cands0 = (c, t) => new Map([[t.condition_id, c]]);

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
  const [, command, rest = ""] = text.trim().match(/^\/(alerts|unalert|alert|unfocus|focus|orders|unorder|order|wallet)(?:@\w+)?\s*([\s\S]*)$/i) || [];
  if (!command) return null;
  if (/focus$/i.test(command)) return focusCommand(env, command.toLowerCase(), rest.trim());
  if (/order|wallet/i.test(command)) return orderCommand(env, command.toLowerCase(), rest.trim());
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

const FOCUS_HELP = "Свой кандидат (⭐): скачок цены от 5¢ за час — сразу, с крупными сделками и новостями о нём перед " +
  "скачком; новости о нём и его цена — в сводке раз в 3 часа.\n/focus Гашич 10 — отметить, 10 — ваша цена входа в ¢ " +
  "(можно без неё)\n/unfocus Гашич — снять, /unfocus all — снять всех";

function focusList(focus, cands) {
  if (!focus.length) return "Своих кандидатов нет";
  return "⭐ Свои кандидаты:\n" + focus.map(f => {
    const c = cands.get(f.cid);
    return `• ${short(f.name)}: ${f.entry && c ? yours(c, f).trim() : c ? `«Да» ${cents(c.price)}` : "нет на рынке"}`;
  }).join("\n");
}

async function focusCommand(env, command, rest) {
  const focus = (await env.REPORTS.get("market_focus", "json")) || [];
  const cands = await candidates();
  const save = list => env.REPORTS.put("market_focus", JSON.stringify(list));
  if (command === "focus" && !rest) return `${FOCUS_HELP}\n\n${focusList(focus, cands)}`;
  if (command === "unfocus" && /^(all|все|всех|всё)$/i.test(rest)) {
    await save([]);
    return "Свои кандидаты сняты";
  }
  const m = rest.match(/^(.+?)(?:\s+(\d+(?:[.,]\d+)?)\s*[¢%]?)?$/);
  const found = m ? findCandidate(cands, m[1]) : [];
  if (!found.length) return `Не нашла кандидата «${rest}».\n\n${FOCUS_HELP}`;
  if (found.length > 1) return `«${m[1].trim()}» — это кто: ${found.map(([, c]) => short(c.name)).join(", ")}?`;
  const [cid, c] = found[0];
  const others = focus.filter(f => f.cid !== cid);
  if (command === "unfocus") {
    await save(others);
    return `Сняла: ${short(c.name)}.\n\n${focusList(others, cands)}`;
  }
  const entry = m[2] ? Number(m[2].replace(",", ".")) : focus.find(f => f.cid === cid)?.entry || null;
  const list = [...others, { cid, name: c.name, entry }];
  await save(list);
  return `⭐ ${short(c.name)} — теперь свой: скачки от 5¢ за час — сразу, новости о нём — в сводке.\n\n${focusList(list, cands)}`;
}

// свои лимитные заявки на «Да» (/order): {id, cid, name, side "BUY"|"SELL", cents, size, at, seen, near, filled, fills, gone}.
// Близко — когда до цены заявки осталось не больше near(): для покупки смотрим лучшую цену продажи (ask), для продажи — покупки
// (bid); повторяем, только если цена отошла на вдвое большее и вернулась. Пока заявка на покупку по P стоит, лучший bid ≥ P
// (на продажу — ask ≤ P): увидев это хоть раз (seen), а потом bid < P, знаем, что заявки в стакане больше нет. Исполнилась или
// её отменили, точно скажут только сделки своего кошелька (/wallet), их ищем по цене заявки
const near = p => Math.max(1, Math.round(p * 0.05));
const orderName = o => `${o.side === "BUY" ? "купить" : "продать"} ДА по ${o.cents}¢${o.size ? ` × ${o.size}` : ""}`;
const GONE_WAIT = 4 * 60; // сделка появляется в activity не сразу: с кошельком ждём её ещё два запуска

// → false, если заявку больше не отслеживаем; сообщения кладёт в out
export function watchOrder(o, c, mine, now, out) {
  if (!c) return true; // кандидата нет в ответе gamma — подождём
  const p = o.cents / 100;
  const link = `${quotes(c)} · <a href="${EVENT_URL}/${c.slug}">рынок</a>`;
  const head = `📌 <b>${esc(short(c.name))}</b>: заявка «${orderName(o)}»`;

  // исполнение по сделкам своего кошелька (мейкер получает ровно цену заявки — допуск на округление)
  const fills = (mine || []).filter(t => t.condition_id === o.cid && isYes(t) && t.side === o.side && t.timestamp >= o.at - 60 &&
    Math.abs(t.price - p) < 0.0015 && !(o.fills || []).includes(tradeKey(t)));
  if (fills.length) {
    const size = fills.reduce((s, t) => s + t.size, 0);
    o.filled = (o.filled || 0) + size;
    o.fills = [...(o.fills || []), ...fills.map(tradeKey)].slice(-50);
    const all = o.size && o.filled >= o.size * 0.99;
    out.push(`✅ ${head} ${all ? "исполнилась" : "исполнилась частично"}\n` +
      `${Math.round(size).toLocaleString("ru-RU")} долей = ${usd(size * p)}` +
      (o.size ? ` · всего ${Math.round(o.filled).toLocaleString("ru-RU")} из ${o.size}` : "") + `\n${link}`);
    if (all) return false;
  }

  // в стакане ли ещё заявка
  const top = o.side === "BUY" ? c.bid : c.ask;
  if (top) {
    const there = o.side === "BUY" ? top >= p - 0.0005 : top <= p + 0.0005;
    if (there) {
      o.seen = true;
      delete o.gone;
    } else if (o.seen) {
      o.gone = o.gone || now;
      if (mine && now - o.gone < GONE_WAIT) return true;
      const best = `лучшая заявка на ${o.side === "BUY" ? "покупку" : "продажу"} теперь ${cents(top)}`;
      if (o.filled && !o.size) out.push(`✅ ${head} больше не в стакане — ${best}. Исполнилось ${Math.round(o.filled)} долей\n${link}`);
      else if (mine) out.push(`❔ ${head} больше не в стакане — ${best}. ${o.filled ? `Исполнилось ${Math.round(o.filled)}${o.size ? ` из ${o.size}` : ""}, остальное,` : "Сделок вашего кошелька по ней нет —"} похоже, отменили\n${link}`);
      else out.push(`❗ ${head} больше не в стакане — ${best}: исполнилась или её отменили\n${link}\n<i>Точно скажу, если задать кошелёк: /wallet 0x…</i>`);
      return false;
    }
  }

  // цена подошла близко
  const other = o.side === "BUY" ? c.ask : c.bid; // по чему её исполнят
  if (!other) return true;
  const gap = Math.round(Math.abs(other - p) * 1000) / 10;
  if (!o.near && gap <= near(o.cents)) {
    o.near = true;
    out.push(`🎯 ${head} — до неё ${gap ? `${gap}¢` : "0¢, вот-вот исполнится"}\n${link}`);
  } else if (o.near && gap > 2 * near(o.cents)) {
    o.near = false;
  }
  return true;
}

function orderList(orders, cands, wallet) {
  const list = orders.length ? "📌 Свои заявки:\n" + orders.map((o, i) => {
    const c = cands.get(o.cid);
    const filled = o.filled ? `, исполнено ${Math.round(o.filled)}` : "";
    return `${i + 1}. ${short(o.name)}: ${orderName(o)}${c ? ` (сейчас ${quotes(c)})` : ""}${filled}`;
  }).join("\n") : "Своих заявок нет";
  return list + (orders.length && !wallet ? "\nКошелёк не задан — исполнение вижу только по стакану (/wallet 0x…)" : "");
}

const ORDER_HELP = "Своя лимитная заявка на «Да» (📌): сообщу, когда цена подойдёт к ней на 1¢ (у дорогих — на 5% цены), " +
  "когда исполнится и если пропадёт из стакана.\n/order Гашич купить 9 280 — купить «Да» по 9¢, 280 долей (доли можно не писать)\n" +
  "/order Шошкич продать 60 100 — продать «Да» по 60¢\n/order Гашич 9 — купить или продать, пойму по текущей цене\n" +
  "/orders — список, /unorder 2 — убрать вторую, /unorder all — все\n" +
  "/wallet 0x… — адрес своего профиля Polymarket (polymarket.com/profile/0x…): по его сделкам точно видно исполнение";

async function orderCommand(env, command, rest) {
  const orders = (await env.REPORTS.get("market_orders", "json")) || [];
  const wallet = await env.REPORTS.get("market_wallet");
  const save = list => env.REPORTS.put("market_orders", JSON.stringify(list));
  if (command === "wallet") {
    const w = rest.match(/0x[0-9a-f]{40}/i)?.[0];
    if (!w) return `Кошелёк: ${wallet || "не задан"}.\n/wallet 0x… — адрес из ссылки на свой профиль polymarket.com/profile/0x…`;
    await env.REPORTS.put("market_wallet", w.toLowerCase());
    return `Кошелёк задан: ${w.toLowerCase()}. Исполнение заявок теперь смотрю по его сделкам.`;
  }
  const cands = await candidates();
  if (command === "orders" || !rest) return command === "order" ? `${ORDER_HELP}\n\n${orderList(orders, cands, wallet)}` : orderList(orders, cands, wallet);
  if (command === "unorder") {
    if (/^(all|все|всё)$/i.test(rest)) {
      await save([]);
      return "Все заявки убраны (на Polymarket они остались — здесь только слежка)";
    }
    const n = Number(rest);
    if (!Number.isInteger(n) || n < 1 || n > orders.length) return `Нет такого номера.\n\n${orderList(orders, cands, wallet)}`;
    orders.splice(n - 1, 1);
    await save(orders);
    return `Убрала.\n\n${orderList(orders, cands, wallet)}`;
  }
  const m = rest.match(/^(.+?)\s+(?:(купить|купи|покупка|buy|продать|продай|продажа|sell)\s+)?(\d+(?:[.,]\d+)?)\s*[¢%]?(?:\s+(?:[x×*]\s*)?(\d+(?:[.,]\d+)?))?$/i);
  if (!m) return ORDER_HELP;
  const found = findCandidate(cands, m[1]);
  if (!found.length) return `Не нашла кандидата «${m[1].trim()}».\n\n${ORDER_HELP}`;
  if (found.length > 1) return `«${m[1].trim()}» — это кто: ${found.map(([, c]) => short(c.name)).join(", ")}?`;
  const [cid, c] = found[0];
  const value = Number(m[3].replace(",", "."));
  if (!(value > 0 && value < 100)) return "Цена — в центах, от 0 до 100";
  const side = m[2] ? (/^(куп|пок|buy)/i.test(m[2]) ? "BUY" : "SELL") : value < c.price * 100 ? "BUY" : "SELL";
  const size = m[4] ? Number(m[4].replace(",", ".")) : null;
  const order = { id: Date.now(), cid, name: c.name, side, cents: value, size, at: Math.floor(Date.now() / 1000) };
  const list = [...orders, order];
  await save(list);
  return `📌 Слежу: ${short(c.name)} — ${orderName(order)}. Сейчас ${quotes(c)}. Напишу, когда до заявки останется ` +
    `${near(value)}¢, когда исполнится и если пропадёт из стакана.\n\n${orderList(list, cands, wallet)}`;
}

// исход почти решён (см. SETTLED); цен нет — считаем, что решён: лишняя тишина лучше шестидесяти 🚨
const isSettled = cands => !cands.size || Math.max(...[...cands.values()].map(c => c.price)) >= SETTLED;

// POST /market — новости от сборки
export async function marketNews(request, env, telegram) {
  const body = await request.json();
  // одну и ту же ссылку — один раз: сборку могут перезапустить, а новость — переуслышать
  const already = new Set((await env.REPORTS.get("market_news_sent", "json")) || []);
  const focus = (await env.REPORTS.get("market_focus", "json")) || [];
  const names = new Set(focus.map(f => f.name));
  const ofFocus = i => (i.mentions || []).filter(n => names.has(n));
  // нужные: о выборе премьера (selection; от старой сборки пометки нет — значит, о выборе) и со своими кандидатами
  const items = (body.items || []).filter(i => !already.has(i.url) && (i.selection !== false || ofFocus(i).length));
  if (!items.length) return { sent: 0 };
  const now = Math.floor(Date.now() / 1000);
  const keep = list => list.filter(n => now - n.at <= 48 * 3600);
  const news = items.map(i => ({ story: i.story || null, url: i.url, source: i.source, title: i.ru || i.title, at: now,
    mentions: i.mentions || [], selection: i.selection !== false, kind: milestone(i.title, i.ru)?.kind }));
  let cands = new Map();
  try {
    cands = await candidates();
  } catch (error) {
    console.log("market news prices:", error.message);
  }
  const quiet = isSettled(cands);

  // в сводку — всё, а когда исход почти решён, — только вехи
  const forDigest = quiet ? news.filter(n => n.kind) : news;
  if (forDigest.length) {
    const digest = keep((await env.REPORTS.get("market_digest_news", "json")) || []);
    await env.REPORTS.put("market_digest_news", JSON.stringify([...digest, ...forDigest].slice(-300)));
  }
  // свои кандидаты — ещё и к скачку их цены (focusJump)
  const mine = news.filter(n => ofFocus(n).length);
  if (mine.length) {
    const stored = keep((await env.REPORTS.get("market_focus_news", "json")) || []);
    stored.push(...mine.flatMap(n => ofFocus(n).map(name => ({ name, url: n.url, source: n.source, title: n.title, at: now }))));
    await env.REPORTS.put("market_focus_news", JSON.stringify(stored.slice(-30)));
  }
  await env.REPORTS.put("market_news_sent", JSON.stringify([...already, ...items.map(i => i.url)].slice(-500)));

  // 🚨 сразу — только новые истории о выборе премьера: тема, о которой ещё не сообщали (пересказы — уже в сводку)
  const told = keep((await env.REPORTS.get("market_stories", "json")) || []);
  const stories = [];
  const same = quiet ? (a, b) => a.kind === b.kind : sameStory;
  for (const n of news.filter(n => quiet ? n.kind : n.selection)) {
    if (told.some(t => same(t, n) && (!quiet || now - t.at < MILESTONE_PAUSE))) continue;
    const s = stories.find(x => same(x.items[0], n));
    if (s) s.items.push(n);
    else stories.push({ items: [n] });
  }
  if (!stories.length) return { sent: 0 };
  await env.REPORTS.put("market_stories", JSON.stringify([...told, ...stories.map(s => s.items[0])].slice(-100)));
  // лидеры и ⭐ свои кандидаты, даже если они не в первой четвёрке
  const lead = [...cands.values()].sort((a, b) => b.price - a.price).slice(0, 4);
  const extra = [...cands.values()].filter(c => names.has(c.name) && !lead.includes(c));
  const prices = [...lead, ...extra].map(c => `${names.has(c.name) ? "⭐" : ""}${esc(short(c.name))} ${cents(c.price)}`).join(" · ");
  const lines = stories.slice(0, 5).map(({ items: [first, ...rest] }) => {
    const more = new Set(rest.map(n => n.source).filter(s => s !== first.source)).size;
    return `• <a href="${esc(first.url)}">${esc(first.source)}</a>: ${esc(first.title)}${more ? ` <i>(+${more} изд.)</i>` : ""}`;
  });
  await send(env, telegram, [`🚨 <b>${quiet ? stories.map(x => MILESTONES.find(m => m.kind === x.items[0].kind).title).join(" · ") : "Выбор премьера"}</b>`, ...lines, prices ? `«Да» сейчас: ${prices}` : ""].filter(Boolean).join("\n"));
  return { sent: stories.length };
}

// /poly — цены кандидатов и позиции игроков из списка
export async function marketStatus(env) {
  const cands = await candidates();
  const alerts = env ? (await env.REPORTS.get("market_alerts", "json")) || [] : [];
  const focus = env ? (await env.REPORTS.get("market_focus", "json")) || [] : [];
  const orders = env ? (await env.REPORTS.get("market_orders", "json")) || [] : [];
  const rows = await serial(PLAYERS, async ({ nick, w }) => {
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
  const held = rows.flatMap((r, i) => r.status === "fulfilled" && r.value && !PLAYERS[i].insider ? [r.value] : []);
  const early = rows.flatMap((r, i) => r.status === "fulfilled" && r.value && PLAYERS[i].insider ? [r.value] : []);
  const failed = rows.filter(r => r.status !== "fulfilled").length;
  if (failed) console.log("market status:", rows.find(r => r.status !== "fulfilled").reason?.message);
  return [
    `<b><a href="${EVENT_URL}">Следующий премьер Сербии</a></b>`,
    table(cands, 10),
    focus.length ? esc(focusList(focus, cands)) : "",
    held.length ? `<b>Позиции игроков из списка</b> (от $20)\n${held.join("\n")}` : failed ? "" : "Игроки из списка сейчас ничего не держат",
    early.length ? `🕵️ <b>Возможные инсайдеры</b>\n${early.join("\n")}` : "",
    alerts.length ? esc(alertList(alerts, cands)) : "",
    orders.length ? esc(orderList(orders, cands, true)) : "",
    failed ? `<i>Не загрузились позиции ${failed} из ${PLAYERS.length} игроков: Polymarket ограничил запросы, повторите /poly через минуту</i>` : "",
  ].filter(Boolean).join("\n\n");
}

// для бумажной копии (paper.js)
export { send, esc, cents, usd, belgrade, profile };
