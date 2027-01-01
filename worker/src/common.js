// Общее для всех частей worker: ответы, Telegram, время по Белграду, поиск новости в опубликованных данных сайта.

export const DATA_URL = "https://vestomat.rs/data.json";
export const KEEP_SECONDS = 7 * 24 * 3600;

export function htmlEsc(text) {
  return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

// время по Белграду строкой «2026-11-03 20:21:06» — такие строки сравниваются как даты
export function belgrade(ms) {
  return new Date(ms).toLocaleString("sv-SE", { timeZone: "Europe/Belgrade" });
}

export async function findItem(url, dataUrl, ready = () => true) {
  // data.json обновляется раз в 15 минут — кэшируем на 5, чтобы не тянуть его на каждую жалобу;
  // если новости в нём нет (или она ещё не та — ready, например без "tx"), она может быть свежее кэша —
  // тогда перечитываем мимо кэша
  for (const fresh of [false, true]) {
    const response = await fetch(fresh ? `${dataUrl}?t=${Date.now()}` : dataUrl,
      fresh ? {} : { cf: { cacheTtl: 300, cacheEverything: true } });
    if (!response.ok) continue;
    const data = await response.json();
    for (const src of data.sources) {
      const item = src.items.find(i => i.url === url && i.ru && (fresh || ready(i)));
      if (item) return { item, src };
    }
  }
  return null;
}

// вид «Темы» показывает и новости старше ленты — из themes.json (sr — оригинал, ru — перевод заголовка). Жалоба на такую
// новость раньше падала с 404 «unknown item»: 01.12 на RTV о граффити в Загребе («Пуповича» вместо «Пуповца»). Перевести
// её заново сборка уже не сможет (её нет в лентах, итог — «gone»), но жалоба дойдёт в Telegram, и слово попадёт в словарь
export async function findThemeItem(url, dataUrl) {
  const response = await fetch(new URL("themes.json", dataUrl), { cf: { cacheTtl: 300, cacheEverything: true } });
  if (!response.ok) return null;
  const themes = await response.json();
  for (const story of themes.stories || []) {
    const x = (story.items || []).find(i => i.url === url);
    if (x?.ru) return { item: { url, title: x.sr, ru: { title: x.ru } }, src: { name: x.source } };
  }
  return null;
}

export async function telegram(env, method, payload) {
  if (!env.TELEGRAM_TOKEN || !env.TELEGRAM_CHAT_ID) return null;
  const response = await fetch(`${env.TELEGRAM_API || "https://api.telegram.org"}/bot${env.TELEGRAM_TOKEN}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ chat_id: env.TELEGRAM_CHAT_ID, ...payload }),
  });
  return response.ok ? (await response.json()).result : null;
}

export async function notify(env, text) {
  const message = await telegram(env, "sendMessage", { text: text.slice(0, 4000), link_preview_options: { is_disabled: true } });
  return message?.message_id;
}

export function react(env, messageId, emoji) {
  return telegram(env, "setMessageReaction", { message_id: messageId, reaction: [{ type: "emoji", emoji }] });
}

export async function sha1(text) {
  const digest = await crypto.subtle.digest("SHA-1", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, "0")).join("").slice(0, 16);
}

export function json(value, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
}
