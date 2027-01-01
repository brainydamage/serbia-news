// Сводка дня (/daily) и команды бота «/news» и «/news_stats».
import { belgrade, htmlEsc, json, KEEP_SECONDS, sha1, telegram } from "./common.js";

const DAILY_CHANNEL = "vestomat_daily";
const NEWS_CLICKS_MAX = 300, NEWS_USER_CLICKS_MAX = 50, NEWS_DAYS_KEPT = 60, NEWS_REGULAR_DAYS = 3;

export async function daily(request, env) {
  const body = await request.json();
  const { day, text, rich, again, draft: wantDraft } = body;
  if (!/^\d{4}-\d\d-\d\d$/.test(String(day)) || typeof text !== "string" || !text) return json({ error: "bad request" }, 400);
  // draft — ручной запуск сборки (daily_day) без отметки «в канал»: черновик в чат жалоб, посмотреть оформление
  const channel = wantDraft ? "" : env.DAILY_CHAT_ID || "";
  const to = channel || env.TELEGRAM_CHAT_ID;
  const where = channel || "draft";
  const key = `daily:${to}:${day}`;
  const posted = await env.REPORTS.get(key);
  // again — ручной запуск: черновик шлём заново, а в канале правим уже опубликованный пост, а не шлём второй
  if (posted && !again) return json({ ok: true, already: true, to: where });
  if (!env.TELEGRAM_TOKEN || !to) return json({ error: "no telegram" }, 503);
  const edit = Boolean(channel && posted && Number(posted) > 1);
  const api = `${env.TELEGRAM_API || "https://api.telegram.org"}/bot${env.TELEGRAM_TOKEN}`;
  const call = (method, payload) => fetch(`${api}/${method}`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ chat_id: to, ...(edit ? { message_id: Number(posted) } : {}), ...payload }),
  });
  const note = channel ? "" : "<p><i>Черновик Vestomat Daily</i></p><hr/>";
  // текст не обрезаем: лимит Telegram — на видимые знаки, а обрезка по разметке рвёт теги (26.11 так не ушла первая
  // сводка — ссылки длинные). Длину держит сборка (daily.LIMIT)
  // rich message (Bot API 10.1+: заголовки, таблицы, до 32768 знаков); не прошёл — простой HTML, чтобы сводка всё равно вышла
  let kind = "rich", richError = "", response = null;
  if (typeof rich === "string" && rich) {
    response = await call(edit ? "editMessageText" : "sendRichMessage", { rich_message: { html: note + rich } });
    if (!response.ok) richError = `${response.status}: ${(await response.text()).slice(0, 200)}`;
  }
  if (!response?.ok) {
    kind = "plain";
    const plainNote = channel ? "" : "Черновик Vestomat Daily\n\n";
    response = await call(edit ? "editMessageText" : "sendMessage",
      { text: plainNote + text, parse_mode: "HTML", link_preview_options: { is_disabled: true } });
    if (!response.ok) return json({ error: `telegram ${response.status}: ${(await response.text()).slice(0, 300)}`, rich_error: richError }, 502);
  }
  const id = (await response.json()).result?.message_id;
  if (!edit) await env.REPORTS.put(key, String(id || 1), { expirationTtl: KEEP_SECONDS });
  // пост уже вышел: сбой здесь не должен выглядеть для сборки как «не отправлено»
  try {
    if (channel) await saveNews(env, body, edit ? posted : id);
    else if (body.short) await telegram(env, "sendMessage", { text: `Черновик /news\n\n${newsText(body)}`, parse_mode: "HTML", link_preview_options: { is_disabled: true } });
  } catch (error) {
    console.log(`news: ${error.message}`);
  }
  return json({ ok: true, to: where, kind, ...(edit ? { edited: true } : {}), ...(richError ? { rich_error: richError } : {}) });
}

// последняя короткая сводка — для «/news». Ручная правка поста за прошлый день свежую не затирает
async function saveNews(env, { day, label, short }, post) {
  if (typeof short !== "string" || !short) return;
  const last = await env.REPORTS.get("news", "json");
  if (last && last.day > day) return;
  await env.REPORTS.put("news", JSON.stringify({ day, label: String(label || day), short: short.slice(0, 2000), post: Number(post) || 0 }));
}

function newsText({ label, short, post }) {
  const link = `https://t.me/${DAILY_CHANNEL}${post > 1 ? `/${post}` : ""}`;
  return `<b>${htmlEsc(label)}</b>\n\n${htmlEsc(short)}\n\n<a href="${link}">Полная сводка</a>`;
}

// «/news» — короткая сводка тому, кто спросил. В группе ответ — ephemeral (Bot API 10.2+): его, как и саму команду, видит только он.
// Не вышло (бот не админ, а команда пришла обычным сообщением) — молчим: в общий чат сводку не шлём
export async function newsCommand(env, message) {
  const last = await env.REPORTS.get("news", "json");
  const text = last ? newsText(last) : "Сводки пока нет: она выходит каждый вечер после 20:00.";
  const personal = message.chat.type === "private" ? {} : {
    ephemeral_message_parameters: { receiver_user_id: message.from?.id },
    ...(message.ephemeral_message_id ? { reply_parameters: { ephemeral_message_id: message.ephemeral_message_id } } : {}),
  };
  const sent = await telegram(env, "sendMessage", { chat_id: message.chat.id, text, parse_mode: "HTML", link_preview_options: { is_disabled: true }, ...personal });
  if (!sent) return;
  // счёт не должен ронять ответ: на ошибку Telegram прислал бы команду ещё раз
  try {
    if (message.from?.id) await countNews(env, message.from.id);
  } catch (error) {
    console.log(`news count: ${error.message}`);
  }
}

const newsDay = time => belgrade(time).slice(2, 10).replaceAll("-", "");

// Кто и сколько раз вызвал «/news» — без имён и id: ключ "nu:<хэш id с токеном бота>", счёт — в метаданных ключа, их отдаёт list
// (у каждого свой ключ, чтобы одновременные вызовы не затирали друг друга). first — первый вызов, days — клики по дням,
// total и active — клики и дни за всё время. Больше NEWS_CLICKS_MAX за день не пишем: лимит записей KV общий со всем worker.
// Сменится токен бота — все станут новыми
async function countNews(env, id) {
  const key = `nu:${await sha1(`news:${env.TELEGRAM_TOKEN}:${id}`)}`;
  const now = Date.now(), day = newsDay(now);
  const user = (await env.REPORTS.getWithMetadata(key)).metadata || { first: now, days: {}, total: 0, active: 0 };
  if ((user.days[day] || 0) >= NEWS_USER_CLICKS_MAX) return;
  if ((await newsUsers(env)).reduce((sum, u) => sum + (u.days[day] || 0), 0) >= NEWS_CLICKS_MAX) return;
  if (!user.days[day]) user.active++;
  user.days[day] = (user.days[day] || 0) + 1;
  user.total++;
  for (const old of Object.keys(user.days).sort().slice(0, -NEWS_DAYS_KEPT)) delete user.days[old];
  await env.REPORTS.put(key, "", { metadata: user });
}

// по порядку первого вызова: номер u1, u2… у человека не меняется
async function newsUsers(env) {
  const users = [];
  let cursor;
  do {
    const page = await env.REPORTS.list({ prefix: "nu:", cursor });
    users.push(...page.keys.map(k => k.metadata).filter(Boolean));
    cursor = page.list_complete ? null : page.cursor;
  } while (cursor);
  return users.sort((a, b) => a.first - b.first).map((user, i) => ({ ...user, name: `u${i + 1}` }));
}

const countOf = (n, one, few, many) => `${n} ${n % 10 === 1 && n % 100 !== 11 ? one : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? few : many}`;

export async function newsStats(env) {
  const users = await newsUsers(env);
  if (!users.length) return "/news ещё не вызывали";
  const clicks = n => countOf(n, "клик", "клика", "кликов"), people = n => countOf(n, "юзер", "юзера", "юзеров"), days = n => countOf(n, "день", "дня", "дней");
  const nice = day => `${day.slice(4)}.${day.slice(2, 4)}`;
  const last = n => [...Array(n).keys()].map(i => newsDay(Date.now() - i * 86400e3));
  const inDays = (user, list) => list.reduce((sum, day) => sum + (user.days[day] || 0), 0);
  const activeDays = (user, list) => list.filter(day => user.days[day]).length;
  const period = list => {
    const came = users.filter(u => inDays(u, list));
    const fresh = came.filter(u => list.includes(newsDay(u.first))).length;
    return `${clicks(came.reduce((sum, u) => sum + inDays(u, list), 0))}, ${people(came.length)}${fresh ? ` (новых ${fresh})` : ""}`;
  };
  const month = last(30), since = newsDay(users[0].first);
  const regular = users.filter(u => activeDays(u, month) >= NEWS_REGULAR_DAYS);
  const top = [...users].sort((a, b) => b.active - a.active || b.total - a.total).slice(0, 20);
  return [
    `/news с ${nice(since)}: ${clicks(users.reduce((sum, u) => sum + u.total, 0))}, ${people(users.length)}`,
    `7 дней: ${period(last(7))}`,
    `30 дней: ${period(month)}`,
    `Возвращались в другой день: ${users.filter(u => u.active > 1).length} из ${users.length}`,
    `Постоянные (${NEWS_REGULAR_DAYS}+ дня за 30): ${regular.length}`,
    "", "По дням:",
    ...last(14).filter(day => day >= since).map(day => `${nice(day)}: ${period([day])}`),
    "", users.length > top.length ? `Самые частые ${top.length}:` : "По юзерам:",
    ...top.map(u => `${u.name}: ${clicks(u.total)}, ${days(u.active)}, последний ${nice(Object.keys(u.days).sort().at(-1))}`),
  ].join("\n");
}
