// Worker сайта vestomat.rs: жалобы, суть новостей, посты в каналы и бот. Здесь — только адреса и проверка доступа.
// reports — жалобы на перевод и расход сборок, essence — суть одной фразой, news — сводка дня, live — срочное,
// watch — сторож лент и сборок, bot — сообщения из Telegram, commands — команды темам, github — запись в репозиторий.
//
// POST /report {url, comment} — от читателя: присылает жалобу в Telegram и хранит неделю.
// GET /reports — для сборки (с токеном): какие новости перевести заново моделью посильнее.
// POST /reports {results: [{url, status}]} — от сборки: чем кончилось, отмечаем реакцией на сообщение в Telegram.
// POST /stats {kinds: {new|retry|review: {items, in, out, usd}}} — от сборки: сколько она потратила на перевод.
//   Копим в ключе KV "stats": итоги по дням навсегда и каждую сборку за последние две недели.
// POST /untranslated {items: [{url, source, title, summary, reason, attempt, attempt_summary}]} — от сборки: новости, которые модель
//   не перевела и с подсказкой (обычно мешает название — его стоит добавить в glossary.json). Присылаем в Telegram
//   одним сообщением, каждую новость один раз: сборка шлёт их снова, пока они в ленте.
// POST /feeds {feeds: [feed], problems: [{name, site, feed, kind: broken|silent, since, detail, gap_hours}],
//   resting: [feed], newest: {feed: дата}} — от сборки, каждую сборку: сторож лент. О ленте, которая не открывается
//   или молчит дольше суток, пишем в Telegram один раз, а когда тревога снята — отвечаем на то сообщение: «снова пишет»,
//   если вышла новость, или «отбой», если у издания выходной (resting). Кого уже прислали, лежит в ключе KV "feeds".
// POST /build {state: down|up, streak, url, step} — от workflow (build.yml): три сборки подряд упали («🚨 Сборки не проходят») —
//   пишем один раз; первая удачная после — отвечаем на то сообщение «✅ Сборки снова проходят». Id сообщения — KV "build".
//   Бот: «/silent» — кто сейчас в списке молчащих и не открывающихся (то, что лежит в KV "feeds").
// POST /daily {day, rich, text, again, draft} — от сборки (daily.py): сводка за сутки в канал DAILY_CHAT_ID (@vestomat_daily; бот —
//   админ канала с правом публикации). rich — rich message (sendRichMessage), text — простой HTML на случай, если rich не
//   прошёл. Пока DAILY_CHAT_ID не задан — черновиком в чат жалоб. Одну сводку на день и чат отправляем один раз:
//   сборка может прислать её снова, если её кэш пропал. short — короткая сводка для «/news» (label — день словами):
//   KV "news"; у черновика — вторым сообщением в чат жалоб.
//   Бот: «/news» в любом чате и в личке — короткая сводка, в группе её видит только спросивший; «/news_stats» в чате жалоб —
//   клики и люди без имён: u1, u2… (KV "nu:<хэш>").
// POST /live {id, text, theme, fact} — от сборки (live.py): срочное молнией в канал LIVE_CHAT_ID (@vestomat_live), а пока
//   он не задан — черновиком в чат жалоб. GET /live — для сборки: прецеденты для модели — опровергнутые посты и отметки
//   кнопками (кнопки были до 22.12). Всё — в одном ключе KV "live".
//   POST /live {refute: {id, level, claim, by, edit, notice, quiet}} — сборка нашла опровержение поста: правим его в канале
//   (editMessageText: неверное зачёркнуто, ниже уточнение) и отвечаем на него поправкой notice, её увидят все; quiet — без звука.
// POST /telegram — webhook бота: строки «Air Serbia = Air Serbia» или «удалить Air Serbia» из нашего чата
//   worker коммитит в glossary.json на GitHub (секрет GITHUB_TOKEN), а коммит запускает сборку.
//   Команды сюжетам (вместо номера темы — ссылка на неё; номеров новостей на сайте нет) — «/move 1234 s471», «/split s191», «/unmerge s102», «/merge s1 s2» —
//   дописывает в stories-commands.json в ветке commands и запускает сборку; она их применяет (vestomat/themes/commands.py).
// POST /stories {results: [{message, text, buttons}]} — от сборки: чем кончились команды сюжетам, ответом на сообщение
//   с командой; отчёт проверки сюжетов — с кнопками (buttons — ряды {text, data}). Нажатая кнопка «fix:день:находка»
//   отмечается галочкой, а «Применить отмеченные» («fixgo:день») пишет все отмеченные находки дня одним коммитом —
//   командами {do: "fix"} в ветку commands, как набранные. Кнопки отчёта за день лежат в KV ("fix:день").
//   Webhook worker подключает сам при первой сборке после выкатки (см. ensureWebhook).
// POST /texts {id, system, system_sr, items: {url: {ru, sr, text}}} — от сборки (essences.py): вопросы модели для «сути одной фразой» — текст
//   статьи с правилами и глоссарием, пачка одной сборки в ключе KV "tx:id" (одна запись на сборку: у KV на бесплатном
//   тарифе ~1000 записей в день). Тексты статей лежат только здесь и на сайт не попадают.
// POST /essence {url, lang} — от читателя (lang: ru — /ru/, sr — сербская страница), когда он раскрыл новость: суть одной фразой (Haiku). Новость берём из data.json
//   (у неё должен быть номер пачки "tx"), фразу кэшируем (ESSENCE_CACHE + адрес). Расходы — в ключе "essence-stats" по дням;
//   за дневным лимитом (ESSENCE_USD_PER_DAY) новые фразы не пишем, кэш отдаём.
// GET /costs — страница с этой статистикой, GET /stats — сами данные для неё (с ключом STATS_KEY).
//   Ключ страница берёт из адреса после # — эта часть не уходит ни на сервер, ни в Referer.
// Оригинал и перевод берём не из запроса, а из опубликованного data.json: так пожаловаться можно
// только на настоящую новость с сайта, а в Telegram не попадёт чужой текст под её видом.

import COSTS_PAGE from "./costs.html";
import { ensureWebhook, telegramUpdate } from "./bot.js";
import { storyResults } from "./commands.js";
import { json } from "./common.js";
import { essence, saveTexts } from "./essence.js";
import { livePost } from "./live.js";
import { daily } from "./news.js";
import { list, report, resolve, stats } from "./reports.js";
import { buildAlert, untranslated, watchFeeds } from "./watch.js";

const ORIGINS = ["https://vestomat.rs", "http://localhost:8765"];

export default {
  async fetch(request, env, ctx) {
    const { pathname } = new URL(request.url);
    const origin = request.headers.get("Origin");
    const cors = ORIGINS.includes(origin) ? { "Access-Control-Allow-Origin": origin, Vary: "Origin" } : {};

    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: { ...cors, "Access-Control-Allow-Methods": "POST", "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "86400" },
      });
    }
    if ((pathname === "/report" || pathname === "/essence") && request.method === "POST") {
      const response = await (pathname === "/report" ? report : essence)(request, env, ctx);
      for (const [k, v] of Object.entries(cors)) response.headers.set(k, v);
      return response;
    }
    if (pathname === "/telegram" && request.method === "POST") return telegramUpdate(request, env);
    if (pathname === "/costs" && request.method === "GET") {
      return new Response(COSTS_PAGE, { headers: { "Content-Type": "text/html; charset=utf-8", "X-Robots-Tag": "noindex" } });
    }
    if (pathname === "/stats" && request.method === "GET") {
      if (!authorized(request, env.STATS_KEY)) return json({ error: "unauthorized" }, 401);
      const [all, essences] = await Promise.all([env.REPORTS.get("stats", "json"), env.REPORTS.get("essence-stats", "json")]);
      const out = all || { days: {}, builds: [] };
      // фразы пишет не сборка, а worker — свой ключ, чтобы не перезаписывать "stats" наперегонки со сборкой
      for (const [day, spent] of Object.entries(essences?.days || {})) (out.days[day] ||= { builds: 0 }).essence = spent;
      return json(out);
    }
    if (["/reports", "/stats", "/untranslated", "/feeds", "/build", "/stories", "/texts", "/daily", "/live"].includes(pathname) && !authorized(request, env.REPORTS_TOKEN)) return json({ error: "unauthorized" }, 401);
    if (pathname === "/reports" && request.method === "GET") return list(env);
    if (pathname === "/reports" && request.method === "POST") return resolve(request, env);
    if (pathname === "/stats" && request.method === "POST") {
      // сборка приходит сюда каждые 15 минут — заодно проверяем, что webhook бота подключён
      ctx.waitUntil(ensureWebhook(env, new URL(request.url).origin));
      return stats(request, env);
    }
    if (pathname === "/untranslated" && request.method === "POST") return untranslated(request, env);
    if (pathname === "/feeds" && request.method === "POST") return watchFeeds(request, env);
    if (pathname === "/build" && request.method === "POST") return buildAlert(request, env);
    if (pathname === "/stories" && request.method === "POST") return storyResults(request, env);
    if (pathname === "/texts" && request.method === "POST") return saveTexts(request, env);
    if (pathname === "/daily" && request.method === "POST") return daily(request, env);
    // примеры тона для короткой сводки — сообщения редактора из чата: репозиторий публичный, поэтому они в KV "news-style"
    if (pathname === "/daily" && request.method === "GET") return json({ examples: (await env.REPORTS.get("news-style", "json")) || [] });
    if (pathname === "/live" && request.method === "GET") {
      const live = (await env.REPORTS.get("live", "json")) || { items: [] };
      return json({ feedback: live.items.filter(i => i.verdict || i.refuted) });
    }
    if (pathname === "/live" && request.method === "POST") return livePost(request, env);
    return json({ error: "not found" }, 404);
  },
};

function authorized(request, secret) {
  return secret && request.headers.get("Authorization") === `Bearer ${secret}`;
}
