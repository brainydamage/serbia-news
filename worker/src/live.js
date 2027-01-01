// Срочное (/live): посты в канал, их опровержения, отметки кнопками и причины отметок.
import { belgrade, htmlEsc, json, notify, react, telegram } from "./common.js";

const LIVE_KEPT = 120;  // записей в ключе "live": постов и несрочных тем, отмеченных и нет
const LIVE_VERDICTS = { ok: "✓ отмечено: срочно", no: "✗ отмечено: могло подождать", miss: "отмечено: надо было" };
const LIVE_FIX_TRIES = 3;  // сборок подряд пробуем исправить опровергнутый пост
const LIVE_FIXED = { fix: "✓ пост исправлен", fixpost: "✓ пост исправлен, поправка отправлена", nofix: "отмечено: не опровержение" };

// срочное от сборки (live.py) — или правка опровергнутого поста
export async function livePost(request, env) {
  const body = await request.json();
  const live = (await env.REPORTS.get("live", "json")) || { items: [] };
  const save = () => {
    live.items = live.items.slice(-LIVE_KEPT);
    return env.REPORTS.put("live", JSON.stringify(live));
  };
  if (body.refute) return liveRefute(env, live, body.refute, save);
  const { id, text, theme, fact } = body;
  if (!id || typeof text !== "string" || !text) return json({ error: "bad request" }, 400);
  if (live.items.some(i => i.id === id && i.kind === "post")) return json({ ok: true, already: true });
  const channel = env.LIVE_CHAT_ID || "";
  const base = { parse_mode: "HTML", link_preview_options: { is_disabled: true } };
  const posted = await telegram(env, "sendMessage", channel ? { chat_id: channel, text, ...base } : { text: `<i>Черновик Vestomat Live</i>\n\n${text}`, ...base });
  if (!posted) return json({ error: "telegram" }, 502);
  // chan — номер поста в канале: по нему правим пост и отвечаем поправкой; html — его текст, если правки не будет
  live.items.push({ id, kind: "post", ...(channel ? { chan: posted.message_id } : { msg: posted.message_id }), html: text, text: String(fact || ""), theme: String(theme || ""), t: belgrade(Date.now()) });
  await save();
  return json({ ok: true, to: channel || "draft" });
}

// сборка нашла опровержение поста: правим его в канале и отвечаем на него поправкой. Одна поправка на пост. Поправка
// не ушла — следующая сборка пришлёт то же самое, и правку не повторяем. Запись одна, в конце: KV — не чаще раза в секунду на ключ
async function liveRefute(env, live, r, save) {
  if (!r?.id || typeof r.edit !== "string" || !r.edit || !r.notice) return json({ error: "bad request" }, 400);
  const item = live.items.findLast(i => i.id === r.id && i.kind === "post");
  if (item?.refute?.done || item?.refute?.alerted) return json({ ok: true, already: true, fixed: item.refute.done === "auto" });
  const channel = env.LIVE_CHAT_ID || "";
  if (!channel || !item?.chan) return json({ ok: true, fixed: false });  // черновик или номер поста неизвестен — править нечего
  item.refute = { tries: 0, ...item.refute, level: r.level === "event" ? "event" : "detail", claim: String(r.claim || ""), by: String(r.by || ""),
    edit: r.edit, notice: String(r.notice) };
  const base = { chat_id: channel, parse_mode: "HTML", link_preview_options: { is_disabled: true } };
  if (!item.refute.edited && await telegram(env, "editMessageText", { ...base, message_id: item.chan, text: r.edit })) {
    Object.assign(item, { html: r.edit, refuted: item.refute.level, claim: item.refute.claim });
    item.refute.edited = true;
  }
  const sent = item.refute.edited && await telegram(env, "sendMessage", { ...base, text: item.refute.notice, disable_notification: !!r.quiet,
    reply_parameters: { message_id: item.chan } });
  if (sent) item.refute.done = "auto";
  else if (++item.refute.tries >= LIVE_FIX_TRIES) {  // пост удалили или Telegram не принимает — не долбить его каждую сборку
    item.refute.done = "failed";
    await notify(env, `⚠️ Live: ${item.refute.edited ? "пост исправлен, но поправка не отправилась" : "не получилось исправить пост"}.\nПост: «${item.text}»\nНеверно: ${item.refute.claim}`);
  }
  await save();
  if (sent) return json({ ok: true, fixed: true });
  return item.refute.done ? json({ ok: true, fixed: false }) : json({ error: "telegram" }, 502);
}

// кнопка под алертом об опровержении (алерты были до 22.12): правим пост в канале (и отвечаем поправкой) или отмечаем «не опровержение»
async function liveFix(env, query, m, answer) {
  const live = (await env.REPORTS.get("live", "json")) || { items: [] };
  const item = live.items.findLast(i => i.id === m[2] && i.kind === "post");
  if (!item?.refute) return answer("Не нашла этот пост — он старше недели?");
  const channel = env.LIVE_CHAT_ID || "";
  if (m[1] !== "nofix") {
    if (!channel || !item.chan) return answer("Номер поста в канале неизвестен — исправь вручную");
    const base = { chat_id: channel, parse_mode: "HTML", link_preview_options: { is_disabled: true } };
    const edited = await telegram(env, "editMessageText", { ...base, message_id: item.chan, text: item.refute.edit });
    if (!edited) return answer("Telegram не дал исправить пост");
    item.html = item.refute.edit;
    if (m[1] === "fixpost") {
      const notice = item.refute.notice || `⚠️ <b>Поправка: ${htmlEsc(item.refute.claim)}</b>`;
      const sent = await telegram(env, "sendMessage", { ...base, text: notice, reply_parameters: { message_id: item.chan } });
      if (!sent) return answer("Пост исправлен, а поправку Telegram не принял");
    }
    item.refuted = item.refute.level;
    item.claim = item.refute.claim;
  }
  item.refute.done = m[1];
  await telegram(env, "editMessageReplyMarkup", { message_id: query.message.message_id, reply_markup: { inline_keyboard: [[{ text: LIVE_FIXED[m[1]], callback_data: "live:done" }]] } });
  await env.REPORTS.put("live", JSON.stringify(live));
  await answer(LIVE_FIXED[m[1]]);
}

// кнопка под копией поста Live или под списком несрочного (были до 22.12): отметка — прецедент для модели. Нажатую кнопку меняем на «отмечено»
// (под списком — убираем), и спрашиваем почему: ответ на этот вопрос — причина
export async function liveButton(env, query) {
  const answer = text => telegram(env, "answerCallbackQuery", { callback_query_id: query.id, text });
  const message = query.message;
  if (!message || String(message.chat?.id) !== String(env.TELEGRAM_CHAT_ID)) return answer("Эта кнопка не отсюда");
  const f = String(query.data).match(/^live:(fix|fixpost|nofix):(.+)$/);
  if (f) return liveFix(env, query, f, answer);
  const m = String(query.data).match(/^live:(ok|no|miss):(.+)$/);
  if (!m) return answer("Уже отмечено");
  const live = (await env.REPORTS.get("live", "json")) || { items: [] };
  const item = live.items.findLast(i => i.id === m[2] && i.kind === (m[1] === "miss" ? "rejected" : "post"));
  if (!item) return answer("Не нашла этот пост — он старше недели?");
  item.verdict = m[1];
  const keyboard = message.reply_markup?.inline_keyboard || [];
  const rows = m[1] === "miss" ? keyboard.filter(row => !row.some(b => b.callback_data === query.data))
    : [[{ text: LIVE_VERDICTS[m[1]], callback_data: "live:done" }]];
  await telegram(env, "editMessageReplyMarkup", { message_id: message.message_id, reply_markup: { inline_keyboard: rows } });
  const ask = await telegram(env, "sendMessage", {
    text: `Записала${m[1] === "miss" ? `: «${item.text}» — надо было` : ""}. Почему? Ответь на это сообщение одной фразой — модель учтёт. Можно не отвечать.`,
    reply_parameters: { message_id: message.message_id },
  });
  if (ask) item.prompt = ask.message_id;
  await env.REPORTS.put("live", JSON.stringify(live));
  await answer("Записала");
}

// ответ на пост Live или на вопрос «почему?» — причина отметки. Не про Live — false: дальше глоссарий и команды
export async function liveReason(env, message) {
  const to = message.reply_to_message.message_id;
  const live = (await env.REPORTS.get("live", "json")) || { items: [] };
  const item = live.items.findLast(i => i.prompt === to || (i.kind === "post" && i.msg === to));
  if (!item) return false;
  item.reason = message.text.trim().slice(0, 300);
  await env.REPORTS.put("live", JSON.stringify(live));
  await react(env, message.message_id, "👌");
  if (!item.verdict) {
    await telegram(env, "sendMessage", { text: "Причину записала. Нажми ещё кнопку под постом — срочно или могло подождать, без неё модель отметку не увидит.", reply_parameters: { message_id: message.message_id } });
  }
  return true;
}
