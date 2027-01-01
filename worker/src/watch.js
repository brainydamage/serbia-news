// Сторож: ленты, которые молчат или не открываются (/feeds), непереведённое (/untranslated), упавшие сборки (/build).
import { json, notify, sha1, telegram } from "./common.js";

const UNTRANSLATED_MAX = 10;  // за одну сборку — чтобы сообщение влезло в лимит Telegram
const UNTRANSLATED_SECONDS = 4 * 24 * 3600;  // дольше, чем новость держится в ленте
const FEEDS_MAX = 15;  // новых тревог в одном сообщении
// сторож лент заметно отличается от «Не перевелось»: свой заголовок и значки
const FEEDS_TITLE = "📡 СТОРОЖ ЛЕНТ";

export async function untranslated(request, env) {
  const { items } = await request.json();
  const fresh = [];
  for (const item of (items || []).slice(0, UNTRANSLATED_MAX)) {
    if (typeof item?.url !== "string") continue;
    const key = "u:" + (await sha1(item.url));
    if (!(await env.REPORTS.get(key))) fresh.push({ key, item });
  }
  if (!fresh.length) return json({ ok: true, new: 0 });
  const cut = value => String(value || "").slice(0, 300);
  const blocks = fresh.map(({ item }) => {
    const lines = [`${cut(item.source)}: ${cut(item.title)}`];
    if (item.summary) lines.push(`Подводка: ${cut(item.summary)}`);
    lines.push(`Модель: ${cut(item.attempt)}`);
    if (item.attempt_summary) lines.push(`Модель, подводка: ${cut(item.attempt_summary)}`);
    lines.push(`Причина: ${cut(item.reason)}`, cut(item.url));
    return lines.join("\n");
  });
  const message = await notify(env, [`⚠️ Не перевелось: ${fresh.length}`, ...blocks].join("\n\n"));
  // не дошло до Telegram — не запоминаем: следующая сборка пришлёт эти новости ещё раз
  if (message || !env.TELEGRAM_TOKEN) {
    await Promise.all(fresh.map(({ key }) => env.REPORTS.put(key, "1", { expirationTtl: UNTRANSLATED_SECONDS })));
  }
  return json({ ok: true, new: fresh.length, sent: Boolean(message) });
}

export async function watchFeeds(request, env) {
  const { feeds, problems, resting, newest } = await request.json();
  const restingSet = new Set(Array.isArray(resting) ? resting : []);
  const listed = new Set(Array.isArray(feeds) ? feeds : []);
  const now = (Array.isArray(problems) ? problems : []).filter(p => typeof p?.feed === "string");
  const known = (await env.REPORTS.get("feeds", "json")) || {};
  const before = JSON.stringify(known);
  const cut = value => String(value || "").slice(0, 300);

  const fresh = now.filter(p => !(p.feed in known)).slice(0, FEEDS_MAX);
  if (fresh.length) {
    const blocks = fresh.map(p => (p.kind === "broken"
      ? [`🔴 ${cut(p.name)} не открывается ${since(p.since)}`, `Ошибка: ${cut(p.detail)}`, cut(p.feed)]
      : [`🔇 ${cut(p.name)} молчит ${since(p.since)}`, `Последняя новость: ${cut(p.detail)}`,
        `Обычно пишет раз в ${hours(p.gap_hours)}`, cut(p.site)]).join("\n"));
    const message = await notify(env, [FEEDS_TITLE, ...blocks].join("\n\n"));
    // не дошло до Telegram — не запоминаем: следующая сборка пришлёт эти ленты ещё раз
    if (message || !env.TELEGRAM_TOKEN) {
      for (const p of fresh) known[p.feed] = { name: cut(p.name), kind: p.kind, since: cut(p.since), message: message || null };
    }
  }

  // ожила — лента больше не в списке проблем. Если её убрали из sources.json, просто забываем
  const down = new Set(now.map(p => p.feed));
  for (const [feed, entry] of Object.entries(known)) {
    if (down.has(feed)) continue;
    if (listed.has(feed)) {
      const wrote = entry.since && newest?.[feed] && Date.parse(newest[feed]) > Date.parse(entry.since);
      const text = entry.kind === "broken" ? `✅ Сторож лент: ${entry.name} снова открывается`
        : wrote ? `✅ Сторож лент: ${entry.name} снова пишет`
        : restingSet.has(feed) ? `💤 Сторож лент: ${entry.name} — отбой: по выходным и праздникам не пишет, ждём рабочего дня`
        : `💤 Сторож лент: ${entry.name} — отбой`;
      const sent = await telegram(env, "sendMessage", {
        text, ...(entry.message ? { reply_parameters: { message_id: entry.message, allow_sending_without_reply: true } } : {}),
      });
      if (!sent && env.TELEGRAM_TOKEN) continue;
    }
    delete known[feed];
  }
  // пишем, только если что-то изменилось: на бесплатном тарифе KV 1000 записей в день, а сборка приходит 96 раз (25.11)
  if (JSON.stringify(known) !== before) await env.REPORTS.put("feeds", JSON.stringify(known));
  return json({ ok: true, new: fresh.length, watching: Object.keys(known).length });
}

// «/feeds»: кого сторож уже отметил как молчащего или не открывающегося и ещё не снял
export async function feedsList(env) {
  const known = (await env.REPORTS.get("feeds", "json")) || {};
  const entries = Object.values(known);
  if (!entries.length) return `${FEEDS_TITLE}\n\nСейчас все ленты пишут.`;
  entries.sort((a, b) => (Date.parse(a.since) || 0) - (Date.parse(b.since) || 0));
  const lines = entries.map(e => `${e.kind === "broken" ? "🔴 не открывается" : "🔇 молчит"}: ${e.name} ${since(e.since)}`);
  return [`${FEEDS_TITLE}: ${entries.length}`, ...lines].join("\n").slice(0, 4000);
}

// workflow build.yml: три сборки подряд упали (state: down) / первая удачная после этого (state: up)
export async function buildAlert(request, env) {
  const { state, streak, url, step } = await request.json();
  const known = (await env.REPORTS.get("build", "json")) || {};
  if (state === "down") {
    if (known.message) return json({ ok: true, repeated: true });  // уже писали, пока не починилось
    const text = [`🚨 Сборки не проходят: ${Number(streak) || 3} подряд`, step ? `Упал шаг: ${String(step).slice(0, 200)}` : "", String(url || "").slice(0, 300)]
      .filter(Boolean).join("\n");
    const message = await notify(env, text);
    if (message || !env.TELEGRAM_TOKEN) await env.REPORTS.put("build", JSON.stringify({ message: message || -1, t: new Date().toISOString() }));
    return json({ ok: true, sent: Boolean(message) });
  }
  if (state === "up" && known.message) {
    const sent = await telegram(env, "sendMessage", {
      text: "✅ Сборки снова проходят",
      ...(known.message > 0 ? { reply_parameters: { message_id: known.message, allow_sending_without_reply: true } } : {}),
    });
    if (sent || !env.TELEGRAM_TOKEN) await env.REPORTS.delete("build");
    return json({ ok: true, sent: Boolean(sent) });
  }
  return json({ ok: true });
}

// «с 5 ноября, 16:45 (30 ч)» — время по Белграду
function since(iso) {
  const ms = Date.parse(iso);
  if (!ms) return "";
  const date = new Date(ms).toLocaleString("ru-RU", { timeZone: "Europe/Belgrade", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
  return `с ${date} (${hours((Date.now() - ms) / 3600e3)})`;
}

// 30 → «30 ч», 75 → «3 дня»
function hours(value) {
  const h = Number(value) || 0;
  if (h < 1) return `${Math.max(1, Math.round(h * 60))} мин`;
  if (h < 48) return `${Math.round(h)} ч`;
  const d = Math.round(h / 24);
  const last = d % 10, tens = d % 100;
  return `${d} ${last === 1 && tens !== 11 ? "день" : last >= 2 && last <= 4 && (tens < 12 || tens > 14) ? "дня" : "дней"}`;
}
