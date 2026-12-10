// 📝 Бумажная копия игрока Polymarket (с 09.12.2026): проверить без денег, приносит ли копирование «шаг в шаг» хоть что-то.
// На каждую сделку выбранного игрока — на любом рынке, не только сербском — записываем, по какой цене купили или продали бы
// бот, увидев её с опозданием DELAY: по стакану в этот момент (берём продавцов по очереди, как настоящая покупка по рынку),
// и сколько это сейчас стоит. Рядом — то же по его цене: разница и есть цена опоздания. Комиссии Polymarket не считаем.
// С 10.12 — как будет у настоящего бота (покупать будет он, а не руками): опоздание 2 минуты, а не 10; потолок цены — не дороже
// его цены на CAP¢ (продаём — не дешевле на столько же), берём из стакана только до потолка; лимиты в деньгах — на сделку,
// за день по Белграду и всего вложено (минус выручка продаж). Что не влезло — пропуск с причиной: так видно, сколько они режут.
// Размер: доля от его сделки (по умолчанию 1%: его $1 000 → наши $10) или постоянная сумма на сделку. Продаёт он часть —
// продаём ту же часть своей бумажной позиции; то, что он купил до начала копии, не трогаем.
// Cron — свой (wrangler.toml, каждую минуту): у монитора (market.js) запросов за запуск и так почти 50, а их больше нельзя.
// Итог — /copies в любой момент, недельный — в воскресенье в 21 по Белграду; сделки копии — строкой в сводке монитора.
// Состояние — KV "market_copy": {players, pending (ждут DELAY), pos (бумажные позиции), log (сделки копии), week,
// limits ({trade, day, total, cap} — /copy limit, /copy cap; нет — LIMITS)}.

import { WATCH, INSIDERS, send, esc, cents, usd, belgrade, profile } from "./market.js";

const DATA_API = "https://data-api.polymarket.com/v2";
const GAMMA_API = "https://gamma-api.polymarket.com";
const CLOB_API = "https://clob.polymarket.com";
const DELAY = 2 * 60; // бот видит сделку не сразу: Polymarket показывает её в истории с задержкой, cron — раз в минуту
const LIMITS = { trade: 20, day: 50, total: 200, cap: 2 }; // $ на сделку, $ за день, $ всего; cap — ¢ сверх его цены
const MIN_USD = 1; // меньше Polymarket не даст купить
const MAX_PLAYERS = 4; // запросов: по одному на игрока, по одному на исполнение и на продажи игрока
const MAX_FILLS = 20; // исполнений за запуск (стакан — запрос на каждое), остальные — в следующий
const LOG = 300;
const KEY = "market_copy";

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
async function get(url) {
  for (let attempt = 0; ; attempt++) {
    const response = await fetch(url, { headers: { "User-Agent": "vestomat-market" } });
    if (response.status === 429 && attempt < 1) {
      await sleep(1500);
      continue;
    }
    if (!response.ok) throw new Error(`${response.status} ${url.split("?")[0]}`);
    return response.json();
  }
}

const load = async env => (await env.REPORTS.get(KEY, "json")) || { players: [], pending: [], pos: {}, log: [] };
const tradeKey = t => `${t.transaction_hash}:${t.token_id}:${t.size}`;
const side = s => s === "BUY" ? "купил" : "продал";
const outcomeName = o => o === "Yes" ? "«Да»" : o === "No" ? "«Нет»" : `«${o}»`;
// «Will Dejan Šoškić be the next Prime Minister of Serbia?» → «Dejan Šoškić — премьер Сербии»
const title = t => String(t || "?").replace(/^Will /, "").replace(/\?$/, "")
  .replace(/ be the next Prime Minister of Serbia$/, " — премьер Сербии").slice(0, 70);
const money = x => Math.abs(x) < 10 ? `$${Math.abs(x).toFixed(2)}` : usd(Math.abs(x)); // мелкие суммы — с центами: «$0» ничего не говорит
const signed = x => `${x >= 0 ? "+" : "−"}${money(x)}`;
const pct = (gain, cost) => cost > 0 ? ` (${gain >= 0 ? "+" : "−"}${Math.abs(Math.round(gain / cost * 100))}%)` : "";
const sizeText = p => p.mode === "usd" ? `${usd(p.k)} на сделку` : `${p.k}% от его сделок`;

// покупка на usd по стакану: продавцы от дешёвых; продажа shares: покупатели от дорогих → {shares, usd}
function walk(levels, amount, buy) {
  let shares = 0, money = 0;
  for (const { price, size } of levels) {
    const p = Number(price), s = Number(size);
    const take = buy ? Math.min(s, (amount - money) / p) : Math.min(s, amount - shares);
    if (take <= 0) break;
    shares += take;
    money += take * p;
    if (buy ? money >= amount - 1e-9 : shares >= amount - 1e-9) break;
  }
  return { shares, usd: money };
}

// cron: новые сделки игроков → в очередь; чьё время подошло — исполняем по стакану
export async function paperTick(env, telegram, now = Math.floor(Date.now() / 1000)) {
  const state = await load(env);
  if (!state.players.length) return { players: 0 };
  const before = JSON.stringify(state);
  const errors = [];

  for (const p of state.players.slice(0, MAX_PLAYERS)) {
    let trades;
    try {
      trades = ((await get(`${DATA_API}/activity?user=${p.w}&type=TRADE&limit=100`)).data || [])
        .filter(t => t.type === "TRADE" && t.timestamp >= p.since);
    } catch (error) {
      errors.push(error.message);
      continue;
    }
    const seen = new Set(p.seen || []);
    const fresh = trades.filter(t => !seen.has(tradeKey(t))).sort((a, b) => a.timestamp - b.timestamp);
    if (!fresh.length) continue;
    // продажи: какую часть позиции он продал — по его позиции сейчас (после продажи) плюс проданное. Позиции не
    // загрузились — сделки не отмечаем увиденными, следующий запуск попробует снова
    let held = null;
    if (fresh.some(t => t.side === "SELL")) try {
      await sleep(250);
      held = new Map(((await get(`${DATA_API}/positions?user=${p.w}&limit=500`)).data || []).map(x => [x.token_id, x.current_size || 0]));
    } catch (error) {
      errors.push(error.message);
      continue;
    }
    p.seen = [...fresh.map(tradeKey), ...(p.seen || [])].slice(0, 200);
    for (const t of fresh) {
      const sold = t.side === "SELL" ? fresh.filter(x => x.side === "SELL" && x.token_id === t.token_id).reduce((s, x) => s + x.size, 0) : 0;
      const frac = t.side === "SELL" ? Math.min(1, t.size / ((held.get(t.token_id) || 0) + sold)) : null; // доля от позиции до продаж
      // заявка исполняется частями в одну-две минуты — одна сделка копии на всё, пока она не исполнена
      const open = state.pending.find(x => x.w === p.w && x.token === t.token_id && x.side === t.side && x.ts > t.timestamp - DELAY);
      if (open) {
        open.his_usd += t.usdc_size ?? t.size * t.price;
        open.his_size += t.size;
        if (frac !== null) open.frac = Math.min(1, (open.frac || 0) + frac);
        continue;
      }
      state.pending.push({ w: p.w, nick: p.nick, ts: t.timestamp, due: t.timestamp + DELAY, side: t.side, token: t.token_id,
        cid: t.condition_id, outcome: t.outcome, title: t.title, slug: t.event_slug || t.slug,
        his_usd: t.usdc_size ?? t.size * t.price, his_size: t.size, frac });
    }
  }

  // исполнение: по стакану в момент «увидели и повторили», не дороже потолка и в пределах лимитов
  const limits = { ...LIMITS, ...(state.limits || {}) };
  const today = belgrade(now).day;
  let spentToday = state.log.filter(l => l.side === "BUY" && l.usd && belgrade(l.at).day === today).reduce((s, l) => s + l.usd, 0);
  let invested = Object.values(state.pos).reduce((s, q) => s + q.spent - q.got, 0);
  const due = state.pending.filter(x => x.due <= now).slice(0, MAX_FILLS);
  for (const x of due) {
    const p = state.players.find(q => q.w === x.w);
    const id = `${x.w}|${x.token}`;
    const pos = state.pos[id];
    const his = x.his_usd / x.his_size; // его средняя цена
    let book;
    try {
      await sleep(200);
      book = await get(`${CLOB_API}/book?token_id=${x.token}`);
    } catch (error) {
      if (now - x.due < 3600) {
        errors.push(error.message);
        continue; // попробуем в следующий раз
      }
      book = { asks: [], bids: [] }; // рынок закрыт или стакана нет уже час — сделку не повторить
    }
    state.pending.splice(state.pending.indexOf(x), 1);
    const entry = { at: now, ts: x.ts, w: x.w, token: x.token, nick: x.nick, side: x.side, title: x.title, outcome: x.outcome, his,
      his_usd: x.his_usd, delay: now - x.ts };
    const cap = limits.cap / 100;
    if (x.side === "BUY") {
      const share = p ? (p.mode === "usd" ? p.k : x.his_usd * p.k / 100) : 0;
      const room = Math.min(limits.trade, limits.day - spentToday, limits.total - invested);
      const want = Math.min(Math.max(MIN_USD, share), room);
      if (!p || want < MIN_USD) {
        state.log.unshift({ ...entry, skip: room < MIN_USD ? (limits.total - invested < MIN_USD ? `лимит всего ($${limits.total})` : `лимит за день ($${limits.day})`) : "копия снята" });
        continue;
      }
      const all = (book.asks || []).map(a => ({ price: +a.price, size: +a.size })).sort((a, b) => a.price - b.price);
      const asks = all.filter(a => a.price <= his + cap + 1e-9);
      const got = walk(asks, want, true);
      if (got.shares < 0.01) {
        state.log.unshift({ ...entry, skip: all.length ? `продавцы дороже потолка ${cents(his + cap)} (от ${cents(all[0].price)})` : "в стакане не было продавцов" });
        continue;
      }
      spentToday += got.usd;
      invested += got.usd;
      // spent — вложено, got — выручено продажами, shares — осталось; his_* — то же, будь цены его
      const q = state.pos[id] ||= { w: x.w, nick: x.nick, token: x.token, cid: x.cid, outcome: x.outcome, title: x.title, slug: x.slug,
        spent: 0, shares: 0, got: 0, his_shares: 0, his_got: 0, opened: now };
      q.spent += got.usd;
      q.shares += got.shares;
      q.his_shares += got.usd / his; // на те же деньги по его цене
      state.log.unshift({ ...entry, usd: got.usd, px: got.usd / got.shares, partial: got.usd < want - 0.5 ? want : undefined });
    } else {
      if (!pos || pos.shares < 0.01) {
        state.log.unshift({ ...entry, skip: "продал то, что купил до начала копии" });
        continue;
      }
      const frac = x.frac ?? 1;
      const all = (book.bids || []).map(a => ({ price: +a.price, size: +a.size })).sort((a, b) => b.price - a.price);
      const bids = all.filter(a => a.price >= his - cap - 1e-9); // как лимитная заявка: не дешевле его цены минус потолок
      const got = walk(bids, pos.shares * frac, false);
      if (got.shares < 0.01) {
        state.log.unshift({ ...entry, skip: all.length ? `покупатели дешевле ${cents(Math.max(0, his - cap))} (до ${cents(all[0].price)}) — держим` : "в стакане не было покупателей — держим" });
        continue;
      }
      invested -= got.usd;
      const hisShares = pos.his_shares * frac;
      pos.got += got.usd;
      pos.shares -= got.shares;
      pos.his_got += hisShares * his;
      pos.his_shares -= hisShares;
      state.log.unshift({ ...entry, usd: got.usd, px: got.usd / got.shares, frac });
    }
  }
  state.log = state.log.slice(0, LOG);

  // неделя: в воскресенье в 21 по Белграду — итог, тихо
  const local = belgrade(now);
  const sunday = new Date(`${local.day}T12:00:00Z`).getUTCDay() === 0;
  if (sunday && local.hour === 21 && state.week !== local.day) {
    try {
      await send(env, telegram, await report(state, now), true);
      state.week = local.day;
    } catch (error) {
      errors.push(error.message);
    }
  }

  if (JSON.stringify(state) !== before) await env.REPORTS.put(KEY, JSON.stringify(state));
  if (errors.length) console.log("paper:", [...new Set(errors)].join("; "));
  return { players: state.players.length, pending: state.pending.length, filled: due.length, errors };
}

// цены бумажных позиций: открытые рынки — текущая цена, закрытые — итог (1 или 0)
async function value(positions) {
  const ids = [...new Set(positions.map(p => p.cid))];
  const price = new Map(); // token → {p, closed}
  for (let i = 0; i < ids.length; i += 40) {
    const q = ids.slice(i, i + 40).map(id => `condition_ids=${id}`).join("&");
    for (const closed of [false, true]) {
      const markets = await get(`${GAMMA_API}/markets?${q}&limit=50${closed ? "&closed=true" : ""}`);
      for (const m of markets) {
        const tokens = JSON.parse(m.clobTokenIds || "[]"), prices = JSON.parse(m.outcomePrices || "[]");
        tokens.forEach((t, j) => price.set(t, { p: Number(prices[j]), closed: !!m.closed }));
      }
    }
  }
  return price;
}

// итог копии: по игроку — вложено, сейчас, результат; рядом — то же по его ценам
async function report(state, now) {
  const all = Object.values(state.pos);
  const price = all.length ? await value(all) : new Map();
  const blocks = state.players.map(p => {
    const log = state.log.filter(l => l.w === p.w);
    const skipped = log.filter(l => l.skip).length;
    const days = Math.max(1, Math.round((now - p.since) / 86400));
    const delays = log.filter(l => l.delay).map(l => l.delay);
    const lag = delays.length ? Math.round(delays.reduce((s, d) => s + d, 0) / delays.length / 60) : DELAY / 60;
    const head = `📝 <b>Бумажная копия</b> ${profile(p.w, p.nick)} · ${days} дн. · ${sizeText(p)}, опоздание ~${lag} мин`;
    const rows = all.filter(x => x.w === p.w).map(x => {
      const pr = price.get(x.token);
      const mark = pr?.p ?? 0;
      return { x, closed: pr?.closed, now: x.shares * mark + x.got, his: x.his_shares * mark + x.his_got };
    });
    if (!rows.length) return `${head}\nПока ни одной сделки${skipped ? ` (не повторить: ${skipped})` : ""}`;
    const spent = rows.reduce((s, r) => s + r.x.spent, 0);
    const gain = rows.reduce((s, r) => s + r.now, 0) - spent;
    const hisGain = rows.reduce((s, r) => s + r.his, 0) - spent;
    const closed = rows.filter(r => r.closed).length;
    const sorted = [...rows].sort((a, b) => (b.now - b.x.spent) - (a.now - a.x.spent));
    const line = r => `${outcomeName(r.x.outcome)} ${esc(title(r.x.title))}: ${signed(r.now - r.x.spent)}${r.closed ? " (закрыт)" : ""}`;
    return [head,
      `Сделок: ${log.filter(l => l.usd).length}${skipped ? `, не повторить: ${skipped}` : ""} · вложено бы ${money(spent)} · ` +
        `сейчас ${money(spent + gain)}: <b>${signed(gain)}</b>${pct(gain, spent)}`,
      `По его ценам было бы ${signed(hisGain)}${pct(hisGain, spent)} — опоздание ${hisGain >= gain ? "стоило" : "принесло"} ${money(hisGain - gain)}`,
      `Рынков: ${rows.length - closed} открыто, ${closed} закрылось`,
      rows.length > 1 ? `Лучшая: ${line(sorted[0])}\nХудшая: ${line(sorted.at(-1))}` : `Сделка: ${line(sorted[0])}`,
      skipped ? `Пропущено: ${reasons(log)}` : "",
    ].filter(Boolean).join("\n");
  });
  return [...blocks, limitsText({ ...LIMITS, ...(state.limits || {}) }),
    "<i>«Сейчас» — по цене рынка, без комиссий; закрытые рынки — по итогу. Это проверка, а не совет копировать.</i>"].join("\n\n");
}

// «лимит за день — 3, продавцы дороже потолка — 2»: причина без цен
function reasons(log) {
  const counts = new Map();
  for (const l of log.filter(x => x.skip)) {
    const key = l.skip.replace(/\s*[\(\d$¢].*$/, "").replace(/ —.*$/, "");
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  return [...counts].sort((a, b) => b[1] - a[1]).map(([k, n]) => `${esc(k)} — ${n}`).join(", ");
}

const limitsText = l => `Лимиты: $${l.trade} на сделку, $${l.day} в день, $${l.total} всего · потолок цены — его цена +${l.cap}¢`;

// сделки копии за период — строкой для сводки монитора (market.js)
export async function paperLines(env, from) {
  const state = await env.REPORTS.get(KEY, "json");
  if (!state?.players?.length) return [];
  const log = (state.log || []).filter(l => l.at > from);
  return log.slice(0, 6).map(l => l.skip
    ? `📝 ${esc(l.nick)} ${side(l.side)} ${outcomeName(l.outcome)} ${esc(title(l.title))} — не повторить: ${l.skip}`
    : `📝 ${esc(l.nick)} ${side(l.side)} ${outcomeName(l.outcome)} ${esc(title(l.title))} по ${cents(l.his)} → ` +
      `${l.side === "BUY" ? "купили бы" : "продали бы"} на ${money(l.usd)} по ${cents(l.px)}`)
    .concat(log.length > 6 ? [`📝 …и ещё ${log.length - 6} — /copies`] : []);
}

const COPY_HELP = "📝 Бумажная копия игрока: на каждую его сделку на любом рынке запишу, по какой цене повторили бы вы " +
  `через ${DELAY / 60} минуты, как бот (по стакану, не дороже потолка, в пределах лимитов), и посчитаю, сколько бы это принесло — без денег.\n` +
  "/copy gohst — копировать (1% от его сделок: его $1 000 → ваши $10)\n/copy gohst 5% — другой процент\n" +
  "/copy gohst $10 — постоянно $10 на сделку\n/copy 0x… ник — по адресу кошелька\n" +
  "/copy limit 20 50 200 — лимиты: $ на сделку, $ в день, $ всего (минус выручка продаж)\n" +
  "/copy cap 2 — потолок: покупать не дороже его цены +2¢, продавать не дешевле −2¢\n" +
  "/copies — итог сейчас (каждое воскресенье в 21 — сам)\n/uncopy gohst — перестать, итог останется до /uncopy all";

// ник → кошелёк: из списков монитора, адрес 0x… или поиск профиля Polymarket по нику
async function findPlayer(query) {
  const q = query.replace(/^@/, "").trim();
  const address = q.match(/0x[0-9a-f]{40}/i)?.[0];
  if (address) return { w: address.toLowerCase(), nick: q.replace(address, "").trim() || address.slice(0, 8) };
  const known = Object.entries({ ...WATCH, ...INSIDERS }).find(([nick]) => nick.toLowerCase() === q.toLowerCase());
  if (known) return { w: known[1], nick: known[0] };
  const found = await get(`${GAMMA_API}/public-search?q=${encodeURIComponent(q)}&search_profiles=true&limit_per_type=10`);
  const profiles = (found.profiles || []).filter(p => p.proxyWallet);
  const exact = profiles.find(p => (p.name || "").toLowerCase() === q.toLowerCase());
  return exact ? { w: exact.proxyWallet.toLowerCase(), nick: exact.name } : null;
}

// команды /copy, /copies, /uncopy → текст ответа (HTML) или null
export async function copyCommand(env, text, now = Math.floor(Date.now() / 1000)) {
  const [, command, rest = ""] = text.trim().match(/^\/(copies|uncopy|copy)(?:@\w+)?\s*([\s\S]*)$/i) || [];
  if (!command) return null;
  const state = await load(env);
  const save = () => env.REPORTS.put(KEY, JSON.stringify(state));
  const list = () => state.players.length
    ? "Копирую: " + state.players.map(p => `${profile(p.w, p.nick)} (${sizeText(p)})`).join(", ")
    : "Сейчас никого не копирую";
  const c = command.toLowerCase();
  if (c === "copies") return state.players.length || Object.keys(state.pos).length ? report(state, now) : `${esc(COPY_HELP)}\n\n${list()}`;
  const limits = { ...LIMITS, ...(state.limits || {}) };
  if (c === "copy" && !rest.trim()) return `${esc(COPY_HELP)}\n\n${list()}\n${limitsText(limits)}`;
  const set = rest.trim().match(/^(limits?|лимиты?|cap|потолок)\s*([\d.,\s$¢]*)$/i);
  if (c === "copy" && set) {
    const nums = (set[2].match(/\d+(?:[.,]\d+)?/g) || []).map(n => Number(n.replace(",", ".")));
    if (/^(cap|потолок)/i.test(set[1])) {
      if (nums.length !== 1 || nums[0] > 50) return `${limitsText(limits)}\n/copy cap 2 — потолок в центах сверх его цены`;
      state.limits = { ...limits, cap: nums[0] };
    } else {
      if (nums.length !== 3 || nums.some(n => n < 1)) return `${limitsText(limits)}\n/copy limit 20 50 200 — $ на сделку, $ в день, $ всего`;
      state.limits = { ...limits, trade: nums[0], day: nums[1], total: nums[2] };
    }
    await save();
    return limitsText(state.limits);
  }
  if (c === "uncopy") {
    if (/^(all|все|всё|всех)$/i.test(rest.trim())) {
      await env.REPORTS.put(KEY, JSON.stringify({ players: [], pending: [], pos: {}, log: [] }));
      return "Копии и их итоги стёрты";
    }
    const q = rest.trim().replace(/^@/, "").toLowerCase();
    const p = state.players.find(x => x.nick.toLowerCase() === q || x.w === q);
    if (!p) return `Не копирую «${esc(rest.trim())}».\n\n${list()}`;
    state.players = state.players.filter(x => x !== p);
    state.pending = state.pending.filter(x => x.w !== p.w);
    await save();
    return `Перестала копировать ${profile(p.w, p.nick)}. Его бумажные позиции остались в /copies (стереть всё — /uncopy all).\n\n${list()}`;
  }
  // /copy ник [5% | $10]
  const m = rest.trim().match(/^(.+?)(?:\s+(?:(\$)\s*(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)\s*(\$|%)))?$/);
  const amount = m && (m[3] || m[4]) ? Number((m[3] || m[4]).replace(",", ".")) : null;
  const mode = m && (m[2] === "$" || m[5] === "$") ? "usd" : "pct";
  const who = await findPlayer(m ? m[1] : rest);
  if (!who) return `Не нашла игрока «${esc(rest.trim())}». Можно адресом: /copy 0x… ник`;
  const old = state.players.find(x => x.w === who.w);
  const k = amount || (mode === "usd" ? 10 : 1);
  if (old) {
    Object.assign(old, { mode, k });
    await save();
    return `${profile(old.w, old.nick)}: теперь ${sizeText(old)}.\n\n${list()}`;
  }
  if (state.players.length >= MAX_PLAYERS) return `Больше ${MAX_PLAYERS} копий сразу не потяну — сначала /uncopy кого-нибудь.\n\n${list()}`;
  state.players.push({ ...who, mode, k, since: now, seen: [] });
  await save();
  return `📝 Копирую ${profile(who.w, who.nick)}: ${sizeText({ mode, k })}, с этой минуты. Каждую его сделку повторю на бумаге через ` +
    `${DELAY / 60} минуты по стакану, как бот. Сделки — в сводке, итог — /copies и по воскресеньям в 21.\n${limitsText(limits)}`;
}
