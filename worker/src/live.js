// Срочное (/live): посты в канал и их опровержения.
import { belgrade, json, notify, telegram } from "./common.js";

const LIVE_KEPT = 120;  // последних записей в ключе "live"
const LIVE_FIX_TRIES = 3;  // сборок подряд пробуем исправить опровергнутый пост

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
  live.items.push({ id, kind: "post", ...(channel && { chan: posted.message_id }), html: text, text: String(fact || ""), theme: String(theme || ""), t: belgrade(Date.now()) });
  await save();
  return json({ ok: true, to: channel || "draft" });
}

// сборка нашла опровержение поста: правим его в канале и отвечаем на него поправкой. Одна поправка на пост. Поправка
// не ушла — следующая сборка пришлёт то же самое, и правку не повторяем. Запись одна, в конце: KV — не чаще раза в секунду на ключ
async function liveRefute(env, live, r, save) {
  if (!r?.id || typeof r.edit !== "string" || !r.edit || !r.notice) return json({ error: "bad request" }, 400);
  const item = live.items.findLast(i => i.id === r.id && i.kind === "post");
  if (item?.refute?.done) return json({ ok: true, already: true, fixed: item.refute.done === "auto" });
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
