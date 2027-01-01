// Бот в Telegram (/telegram): кому и чем отвечать на сообщения и кнопки, подключение webhook.
import { addStoryCommands, GLOSSARY_HELP, storyCommand } from "./commands.js";
import { json, sha1, telegram } from "./common.js";
import { editGlossary } from "./github.js";
import { liveButton, liveReason } from "./live.js";
import { newsCommand, newsStats } from "./news.js";
import { feedsList } from "./watch.js";

// поменять, если изменятся настройки webhook, — worker подключит его заново
const WEBHOOK_VERSION = "3";  // 2 — и нажатия кнопок (callback_query), 3 — команда /news в меню бота

// секретная метка webhook: Telegram ставит её в заголовок каждого запроса, так чужой не притворится Telegram.
// Выводим её из токена бота, чтобы не заводить ещё один секрет
async function webhookSecret(env) {
  return env.TELEGRAM_TOKEN ? sha1("webhook:" + env.TELEGRAM_TOKEN) : null;
}

export async function ensureWebhook(env, origin) {
  if (!env.TELEGRAM_TOKEN || (await env.REPORTS.get("webhook")) === WEBHOOK_VERSION) return;
  const done = await telegram(env, "setWebhook", {
    url: `${origin}/telegram`, secret_token: await webhookSecret(env), allowed_updates: ["message", "callback_query"],
  });
  const command = { command: "news", description: "Главное в Сербии за день, коротко" };
  // is_ephemeral — саму команду в группе тоже видит только тот, кто её отправил
  const menu = done && await telegram(env, "setMyCommands", { commands: [{ ...command, is_ephemeral: true }], scope: { type: "all_group_chats" } })
    && await telegram(env, "setMyCommands", { commands: [command], scope: { type: "all_private_chats" } });
  if (menu) await env.REPORTS.put("webhook", WEBHOOK_VERSION);
}

// ответ Telegram всегда 200: на ошибку он стал бы присылать то же сообщение снова и снова
export async function telegramUpdate(request, env) {
  const secret = await webhookSecret(env);
  if (!secret || request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== secret) return json({ error: "unauthorized" }, 401);
  const update = await request.json();
  if (update.callback_query) {
    if (String(update.callback_query.data || "").startsWith("live:")) await liveButton(env, update.callback_query);
    else await telegram(env, "answerCallbackQuery", { callback_query_id: update.callback_query.id, text: "Эта кнопка больше не работает" });  // отчёты до 22.12
    return json({ ok: true });
  }
  const message = update.message;
  if (!message?.text) return json({ ok: true });
  if (/^\/news(@vestomat_reports_bot)?$/i.test(message.text.trim())) {
    await newsCommand(env, message);
    return json({ ok: true });
  }
  if (String(message.chat?.id) !== String(env.TELEGRAM_CHAT_ID)) return json({ ok: true });
  const reply = text => telegram(env, "sendMessage", { text, reply_parameters: { message_id: message.message_id } });
  if (message.reply_to_message && await liveReason(env, message)) return json({ ok: true });

  if (/^\/news_stats(@\w+)?$/i.test(message.text.trim())) {
    await reply(await newsStats(env));
    return json({ ok: true });
  }
  if (/^\/silent(@\w+)?$/i.test(message.text.trim())) {
    await reply(await feedsList(env));
    return json({ ok: true });
  }
  const lines = message.text.split("\n").map(l => l.trim()).filter(Boolean);
  const commands = lines.map(storyCommand);
  if (commands.some(Boolean)) {
    if (!commands.every(Boolean)) {
      await reply(GLOSSARY_HELP);
      return json({ ok: true });
    }
    try {
      await reply(await addStoryCommands(env, commands, message.message_id));
    } catch (error) {
      await reply(`Не получилось: ${error.message}`.slice(0, 1000));
    }
    return json({ ok: true });
  }

  const changes = [];
  for (const line of lines) {
    const remove = line.match(/^удалить\s+(.+)$/i);
    const pair = line.match(/^(.+?)\s*(?:=|→)\s*(.+)$/);
    if (remove) changes.push({ sr: remove[1].trim() });
    else if (pair && pair[1].length <= 100 && pair[2].length <= 100) changes.push({ sr: pair[1].trim(), ru: pair[2].trim() });
    else {
      await reply(GLOSSARY_HELP);
      return json({ ok: true });
    }
  }
  try {
    await reply(await editGlossary(env, changes));
  } catch (error) {
    await reply(`Не получилось: ${error.message}`.slice(0, 1000));
  }
  return json({ ok: true });
}
