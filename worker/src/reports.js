// Жалобы на перевод (/report, /reports) и расход сборок (/stats).
import { belgrade, DATA_URL, findItem, findThemeItem, json, KEEP_SECONDS, notify, react, sha1 } from "./common.js";
import { rewriteEssence } from "./essence.js";

const PER_IP_PER_HOUR = 10;
const REPORTS_OPEN = "reports-open";  // ключи r:… ещё не обработанных жалоб на перевод, см. openReports
const COMMENT_MAX = 500;
// fixed — перевели заново, same — перевод сильной модели вышел (или уже был) таким же, gone — новость ушла из ленты,
// error — не вышло: жалоба остаётся в списке, и следующая сборка попробует ещё раз
const REACTIONS = { fixed: "👍", same: "👎", gone: "🤷", error: "🤯" };
// new — первый перевод новых новостей, retry — повтор непереведённого, review — перевод заново по жалобам
const KINDS = ["new", "retry", "review"];
const BUILDS_DAYS = 14;

export async function report(request, env, ctx) {
  let body;
  try {
    body = await request.json();
  } catch {
    return json({ error: "bad json" }, 400);
  }
  // поле-ловушка: человек его не видит, а бот заполняет — делаем вид, что всё принято
  if (body.website) return json({ ok: true });
  const url = typeof body.url === "string" ? body.url.slice(0, 2000) : "";
  const comment = typeof body.comment === "string" ? body.comment.trim().slice(0, COMMENT_MAX) : "";
  if (!url) return json({ error: "no url" }, 400);

  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const limitKey = `ip:${ip}:${Math.floor(Date.now() / 3600e3)}`;
  const count = Number(await env.REPORTS.get(limitKey)) || 0;
  if (count >= PER_IP_PER_HOUR) return json({ error: "too many" }, 429);
  const dataUrl = env.DATA_URL || DATA_URL;
  const [found] = await Promise.all([
    findItem(url, dataUrl).then(hit => hit || (body.kind === "essence" ? null : findThemeItem(url, dataUrl))),
    env.REPORTS.put(limitKey, String(count + 1), { expirationTtl: 3600 }),
  ]);
  if (!found) return json({ error: "unknown item" }, 404);
  // Telegram и запись жалобы — уже после ответа читателю, чтобы окно не ждало их
  // жалоба на описание: ответ ждёт, пока Sonnet перепишет (несколько секунд), — читатель сразу видит новое
  if (body.kind === "essence") return json({ ok: true, text: await rewriteEssence(env, ctx, url, body.lang === "sr" ? "sr" : "ru", found) });
  ctx.waitUntil(save(env, url, comment, found));
  return json({ ok: true });
}

async function save(env, url, comment, { item, src }) {
  const key = "r:" + (await sha1(url));
  const old = await env.REPORTS.get(key, "json");
  const lines = [`⚑ Плохой перевод${old ? ` (жалоба №${(old.count || 0) + 1})` : ""} — ${src.name}`, "",
    `Оригинал: ${item.title}`, `Перевод: ${item.ru.title}`];
  if (item.summary) lines.push("", `Подводка: ${item.summary}`, `Перевод: ${item.ru.summary}`);
  if (comment) lines.push("", `Комментарий: ${comment}`);
  lines.push("", url);
  const message = await notify(env, lines.join("\n"));

  // новая жалоба снова ждёт итога, даже если на эту новость уже жаловались и она обработана;
  // reacted — сколько первых сообщений уже отмечены реакцией
  await env.REPORTS.put(key, JSON.stringify({
    url, source: src.name, first: old?.first || new Date().toISOString(), count: (old?.count || 0) + 1,
    comments: [...(old?.comments || []), ...(comment ? [comment] : [])].slice(-10),
    messages: [...(old?.messages || []), ...(message ? [message] : [])], reacted: old?.reacted || 0,
  }), { expirationTtl: KEEP_SECONDS });
  const open = await openReports(env);
  if (!open.includes(key)) await env.REPORTS.put(REPORTS_OPEN, JSON.stringify([...open, key]));
}

// Жалобы, ещё не обработанные сборкой, — ключи r:… в одном ключе "reports-open". Раньше сборка каждые 15 минут
// перебирала ключи (list) — это операция из того же дневного лимита, что и запись (1000 на бесплатном тарифе, 25.11).
// Ключа ещё нет (первый запуск) — один раз собираем его перебором
async function openReports(env) {
  const open = await env.REPORTS.get(REPORTS_OPEN, "json");
  if (open) return open;
  const keys = [];
  let cursor;
  do {
    const page = await env.REPORTS.list({ prefix: "r:", cursor });
    keys.push(...page.keys.map(k => k.name));
    cursor = page.list_complete ? null : page.cursor;
  } while (cursor);
  await env.REPORTS.put(REPORTS_OPEN, JSON.stringify(keys));
  return keys;
}

export async function list(env) {
  const open = await openReports(env);
  const reports = [], still = [];
  for (const name of open) {
    const value = await env.REPORTS.get(name, "json");
    if (value && !value.status) {
      reports.push(value);
      still.push(name);
    }
  }
  // обработанные и истёкшие (жалоба живёт неделю) — из списка вон
  if (still.length !== open.length) await env.REPORTS.put(REPORTS_OPEN, JSON.stringify(still));
  return json({ reports });
}

export async function resolve(request, env) {
  const { results } = await request.json();
  for (const { url, status } of results || []) {
    if (!(status in REACTIONS)) continue;
    const key = "r:" + (await sha1(url));
    const record = await env.REPORTS.get(key, "json");
    if (!record) continue;
    const pending = (record.messages || []).slice(record.reacted || 0);
    await Promise.all(pending.map(id => react(env, id, REACTIONS[status])));
    if (status === "error") continue;
    // put без срока сделал бы запись вечной — оставляем ей остаток недели
    const left = KEEP_SECONDS - (Date.now() - Date.parse(record.first)) / 1000;
    await env.REPORTS.put(key, JSON.stringify({ ...record, status, reacted: (record.messages || []).length }),
      { expirationTtl: Math.max(60, Math.round(left)) });
  }
  return json({ ok: true });
}

export async function stats(request, env) {
  const { kinds } = await request.json();
  const build = { at: belgrade(Date.now()) };
  for (const kind of KINDS) {
    const spent = kinds?.[kind];
    if (!spent) continue;
    build[kind] = {};
    for (const field of ["items", "in", "out", "usd"]) build[kind][field] = Number(spent[field]) || 0;
  }
  if (!KINDS.some(k => build[k])) return json({ error: "nothing spent" }, 400);
  // сборки идут по очереди, так что читать и перезаписывать один ключ безопасно
  const all = (await env.REPORTS.get("stats", "json")) || { days: {}, builds: [] };
  const day = (all.days[build.at.slice(0, 10)] ||= { builds: 0 });
  day.builds++;
  for (const kind of KINDS.filter(k => build[k])) {
    const sum = (day[kind] ||= {});
    for (const [field, value] of Object.entries(build[kind])) sum[field] = Math.round(((sum[field] || 0) + value) * 1e6) / 1e6;
  }
  const since = belgrade(Date.now() - BUILDS_DAYS * 86400e3);
  all.builds = [...all.builds.filter(b => b.at >= since), build];
  await env.REPORTS.put("stats", JSON.stringify(all));
  return json({ ok: true });
}
