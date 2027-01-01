// Суть новости одной фразой (POST /essence, /texts): вопрос модели, правка ответа, дневной лимит, жалобы на описание.
import Anthropic from "@anthropic-ai/sdk";
import { belgrade, DATA_URL, findItem, json, notify, sha1 } from "./common.js";

// суть одной фразой: Haiku 5.5 — проба 25.11 на 30 статьях: медиана 157 знаков, ~$0.0006 и ~1,5 с на фразу
const ESSENCE_MODEL = "claude-haiku-5-5";
const REWRITE_MODEL = "claude-sonnet-5-5";  // переписывает описание, на которое пожаловались
const ESSENCE_PRICES = { [ESSENCE_MODEL]: [0.10, 0.50], [REWRITE_MODEL]: [2.0, 10.0] };  // $ за миллион токенов: вход, выход
const ESSENCE_USD_PER_DAY = 0.08;  // до 22.12 — $0.30, больше $0.046 в день не бывало; запас под это — в budget.py. Дальше до полуночи по Белграду — только из кэша
const ESSENCE_PER_IP_PER_HOUR = 60;
const ESSENCE_LIMIT = 200;  // знаков; длиннее — просим сократить, потом режем по «;»
const ESSENCE_KEEP_SECONDS = 7 * 24 * 3600;
const TEXTS_KEEP_SECONDS = 6 * 24 * 3600;  // сборка помнит тексты 5 дней (essences.KEEP_DAYS)
// напоминание после текста статьи: без него Haiku на длинной статье Mašina 4 раза из 6 отвечал обрывком
// «Высшая прокуратура» (25.11); с ним — 8 из 8 фраз и 30 из 30 на пробе
const ESSENCE_ASK = {
  ru: "\n\nНапиши суть этой статьи одной фразой: 12–25 слов, полное предложение — кто что сделал, заявил или что произошло.",
  sr: "\n\nNapiši suštinu ovog članka jednom rečenicom: 12–22 reči, cela rečenica — ko je šta uradio, izjavio ili šta se dogodilo.",
};
const ESSENCE_NO = { ru: "НЕТ", sr: "NE" };  // ответ модели «текст не про то»
const ESSENCE_MIN_WORDS = 8;  // короче — не фраза, а обрывок: спрашиваем ещё раз
const ESSENCE_CACHE = "e2:";  // меняется вместе с правилами — старые фразы пишутся заново
const ESSENCE_SCHEMA = { type: "object", additionalProperties: false, required: ["essence"], properties: { essence: { type: "string" } } };
const ESSENCE_FIX = {};
ESSENCE_FIX.ru = "Ты редактор. Перепиши фразу так, чтобы она стала одним предложением по-русски не длиннее 170 знаков " +
  "(это жёсткий предел: если фраза длиннее, обязательно выбрось одну из частей или подробностей), кириллицей (кроме " +
  "общепринятых латинских аббревиатур и брендов). Сохрани главный факт, выбрось второстепенное. Ничего не добавляй от себя.";
ESSENCE_FIX.sr = "Ti si urednik. Prepiši rečenicu tako da bude jedna rečenica na srpskom, latinicom, ne duža od 170 znakova " +
  "(to je čvrsta granica: ako je duža, obavezno izbaci jedan deo ili detalj). Zadrži glavnu činjenicu, izbaci sporedno. Ništa ne dodaj od sebe.";

// «Плохое описание?»: описание Haiku переписывает Sonnet, с пометкой, какой вариант забраковали, и новое сразу видят все.
// Пожаловались и на переписанное — прячем (в кэше null: читатели видят подводку издания). За дневным лимитом расходов
// тоже прячем. В Telegram — что было и что стало: по жалобам видно, что не так с вопросом или правилами
export async function rewriteEssence(env, ctx, url, lang, { item, src }) {
  const key = await essenceKey(url, lang);
  const cached = (await env.REPORTS.get(key, "json")) || {};
  const old = cached.text || null;
  const day = belgrade(Date.now()).slice(0, 10);
  const spent = (await env.REPORTS.get("essence-stats", "json"))?.days?.[day]?.usd || 0;
  let text = null, why = "текста статьи нет — прячем";
  if (cached.by === REWRITE_MODEL) why = "уже переписано Sonnet — прячем";
  else if (!old) why = "описания не было — нечего переписывать";
  else if (spent >= ESSENCE_USD_PER_DAY) why = "дневной лимит расходов — прячем";
  else if (item.tx) {
    const usage = { usd: 0 };
    const extra = lang === "sr"
      ? `\n\nČitalac je kao loš označio ovaj opis: „${old}“. Napiši novi, tačniji, isključivo prema tekstu članka.`
      : `\n\nЧитатель отметил как плохое это описание: «${old}». Напиши новое, точнее, строго по тексту статьи.`;
    try {
      text = (await writeEssence(env, url, lang, item, REWRITE_MODEL, extra, usage)) || null;
    } catch (error) {
      console.log("rewrite:", error?.status, error?.message);
    }
    ctx.waitUntil(addEssenceStats(env, day, usage));
    if (!text) why = "Sonnet не справился — прячем";
  }
  await env.REPORTS.put(key, JSON.stringify({ text, by: REWRITE_MODEL, reported: old || cached.reported || null }), { expirationTtl: ESSENCE_KEEP_SECONDS });
  const lines = [`⚑ Плохое описание от ИИ (${lang === "sr" ? "по-сербски" : "по-русски"}) — ${src.name}`, "",
    `Заголовок: ${lang === "sr" ? item.title : item.ru?.title || item.title}`, `Было: ${old || cached.reported || "(нет)"}`,
    text ? `Стало (Sonnet): ${text}` : `Итог: ${why}`];
  const lead = lang === "sr" ? item.summary : item.ru?.summary;
  if (lead) lines.push(`Подводка: ${lead}`);
  lines.push("", url);
  ctx.waitUntil(notify(env, lines.join("\n")));
  return text;
}

export async function saveTexts(request, env) {
  const { id, system, system_sr, items } = await request.json();
  if (!/^\d{12}$/.test(id || "") || typeof system !== "string" || !items || typeof items !== "object") return json({ error: "bad batch" }, 400);
  await env.REPORTS.put(`tx:${id}`, JSON.stringify({ system, system_sr, items }), { expirationTtl: TEXTS_KEEP_SECONDS });
  return json({ ok: true, items: Object.keys(items).length });
}

export async function essence(request, env, ctx) {
  let body;
  try {
    body = await request.json();
  } catch {
    return json({ error: "bad json" }, 400);
  }
  const url = typeof body.url === "string" ? body.url.slice(0, 2000) : "";
  if (!url) return json({ error: "no url" }, 400);
  const lang = body.lang === "sr" ? "sr" : "ru";
  const key = await essenceKey(url, lang);
  const cached = await env.REPORTS.get(key, "json");
  if (cached) return json({ text: cached.text });

  // текст статьи сборка отдаёт вместе с data.json, где у новости появился "tx": закэшированный data.json мог быть старше
  const found = await findItem(url, env.DATA_URL || DATA_URL, i => i.tx);
  if (!found?.item.tx) return json({ error: "unknown item" }, 404);
  const day = belgrade(Date.now()).slice(0, 10);
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const limitKey = `eip:${ip}:${Math.floor(Date.now() / 3600e3)}`;
  const [count, spent] = await Promise.all([env.REPORTS.get(limitKey).then(Number), env.REPORTS.get("essence-stats", "json")]);
  if (count >= ESSENCE_PER_IP_PER_HOUR) return json({ error: "too many" }, 429);
  if ((spent?.days?.[day]?.usd || 0) >= ESSENCE_USD_PER_DAY) return json({ error: "daily limit" }, 429);
  const usage = { usd: 0 };
  let answer;
  try {
    answer = await writeEssence(env, url, lang, found.item, ESSENCE_MODEL, "", usage);
  } catch (error) {
    console.log("essence:", error?.status, error?.message);
    return json({ error: "model" }, 502);
  } finally {
    ctx.waitUntil(addEssenceStats(env, day, usage));
    ctx.waitUntil(env.REPORTS.put(limitKey, String(count + 1), { expirationTtl: 3600 }));
  }
  if (answer === undefined) return json({ error: "no text" }, 404);
  // «НЕТ»/«NE» (текст не про то) и негодное тоже кэшируем — чтобы не платить за тот же отказ снова
  ctx.waitUntil(env.REPORTS.put(key, JSON.stringify({ text: answer }), { expirationTtl: ESSENCE_KEEP_SECONDS }));
  return json({ text: answer });
}

const essenceKey = async (url, lang) => ESSENCE_CACHE + (lang === "sr" ? "sr:" : "") + (await sha1(url));

// описание по тексту статьи из пачки сборки: фраза, null (модель отказалась или вышло негодное) или undefined (текста нет).
// extra — дописка к вопросу (при переписывании: какой вариант забраковали); usage.usd копит цену всех вызовов
async function writeEssence(env, url, lang, item, model, extra, usage) {
  const batch = await env.REPORTS.get(`tx:${item.tx}`, { type: "json", cacheTtl: 3600 });
  // пачки до 25.11 — строка, только русский вопрос; дальше — шапки по языкам и один текст
  const entry = batch?.items?.[url];
  const question = typeof entry === "string" ? (lang === "ru" ? entry : null) : entry?.[lang] && entry[lang] + entry.text;
  const system = lang === "sr" ? batch?.system_sr : batch?.system;
  if (!question || !system) return undefined;
  const no = ESSENCE_NO[lang];
  const fixLetters = lang === "sr" ? toLatin : cyrFix;
  const price = ESSENCE_PRICES[model];

  const client = new Anthropic({ apiKey: env.ANTHROPIC_API_KEY, baseURL: env.ANTHROPIC_API || undefined, maxRetries: 1, timeout: 20000 });
  const ask = async (system, content) => {
    const response = await client.messages.create({
      model, max_tokens: 4000, system, messages: [{ role: "user", content }],
      output_config: { effort: "low", format: { type: "json_schema", schema: ESSENCE_SCHEMA } },
    });
    usage.usd += (response.usage.input_tokens * price[0] + response.usage.output_tokens * price[1]) / 1e6;
    usage.in = (usage.in || 0) + response.usage.input_tokens;
    usage.out = (usage.out || 0) + response.usage.output_tokens;
    const text = response.content.filter(b => b.type === "text").map(b => b.text).join("");
    try {
      return fixLetters(String(JSON.parse(text).essence || "").trim().replace(/\.+$/, ""));
    } catch {
      return "";
    }
  };
  let text = await ask(system, question + ESSENCE_ASK[lang] + extra);
  if (text && text !== no && words(text) < ESSENCE_MIN_WORDS) text = await ask(system, question + ESSENCE_ASK[lang] + extra);
  const problems = text && text !== no ? essenceProblems(text, question, lang) : [];
  if (problems.length) {
    const fixed = await ask(ESSENCE_FIX[lang], lang === "sr"
      ? `Naslov: ${item.title}\nPrimedbe: ${problems.join(", ")}\nSada ${text.length} znakova, treba najviše 170.\nRečenica: ${text}`
      : `Заголовок: ${item.ru.title}\nЗамечания: ${problems.join(", ")}\nСейчас ${text.length} знаков, нужно не больше 170.\nФраза: ${text}`);
    if (fixed && fixed !== no) text = fixed;
  }
  text = cutClauses(text);
  return text && text !== no && words(text) >= ESSENCE_MIN_WORDS && text.length <= ESSENCE_LIMIT + 40 && !essenceProblems(text, question, lang).some(p => !p.startsWith("длина")) ? text : null;
}

async function addEssenceStats(env, day, usage) {
  if (!usage.in) return;
  // читаем и перезаписываем один ключ: два клика в одну и ту же миллисекунду потеряют одну строку счёта — не страшно
  const all = (await env.REPORTS.get("essence-stats", "json")) || { days: {} };
  const row = (all.days[day] ||= { items: 0, in: 0, out: 0, usd: 0 });
  row.items++;
  row.in += usage.in;
  row.out += usage.out;
  row.usd = Math.round((row.usd + usage.usd) * 1e6) / 1e6;
  await env.REPORTS.put("essence-stats", JSON.stringify(all));
}

// латинские буквы внутри русских слов и сербские ђ/ћ/ј/љ/њ/џ: Haiku пишет «Зdравкович», «Марija», «Стаматовић» —
// правим по таблице, без модели (модель в правке сама вставляла «ј»)
const LATIN_TO_RU = { a: "а", b: "б", c: "ц", č: "ч", ć: "ч", d: "д", đ: "дж", e: "е", f: "ф", g: "г", h: "х", i: "и", j: "ј",
  k: "к", l: "л", m: "м", n: "н", o: "о", p: "п", r: "р", s: "с", š: "ш", t: "т", u: "у", v: "в", z: "з", ž: "ж", y: "ы",
  x: "кс", w: "в", q: "к" };
const SERBIAN_TO_RU = [["ија", "ия"], ["ију", "ию"], ["ије", "ии"], ["ја", "я"], ["ју", "ю"], ["је", "е"], ["ј", "й"],
  ["ња", "ня"], ["ње", "не"], ["њу", "ню"], ["ља", "ля"], ["ље", "ле"], ["љу", "лю"],
  ["ђ", "дж"], ["ћ", "ч"], ["љ", "ль"], ["њ", "нь"], ["џ", "дж"]];
const keepCase = (src, dst) => src[0] && src[0] !== src[0].toLowerCase() ? dst[0].toUpperCase() + dst.slice(1) : dst;

function cyrFix(text) {
  return text.replace(/[\p{L}\p{N}_]+/gu, word => {
    if (!/[а-яёђћјљњџ]/i.test(word)) return word;
    if (/[a-zčćžšđ]/i.test(word)) word = [...word].map(ch => LATIN_TO_RU[ch.toLowerCase()] ? keepCase(ch, LATIN_TO_RU[ch.toLowerCase()]) : ch).join("");
    if (/[ђћјљњџ]/i.test(word)) {
      let low = word.toLowerCase();
      for (const [a, b] of SERBIAN_TO_RU) low = low.split(a).join(b);
      word = keepCase(word, low);
    }
    return word;
  });
}

// сербская суть — латиницей (на странице её переводят в кириллицу, если выбрана кириллица); Haiku на статье
// в кириллице иногда отвечает кириллицей — переводим по таблице
const SR_LATIN = { а: "a", б: "b", в: "v", г: "g", д: "d", ђ: "đ", е: "e", ж: "ž", з: "z", и: "i", ј: "j", к: "k", л: "l", љ: "lj",
  м: "m", н: "n", њ: "nj", о: "o", п: "p", р: "r", с: "s", т: "t", ћ: "ć", у: "u", ф: "f", х: "h", ц: "c", ч: "č", џ: "dž", ш: "š" };
const toLatin = text => text.replace(/[а-шђјљњћџ]/gi, ch => {
  const lat = SR_LATIN[ch.toLowerCase()];
  return !lat ? ch : ch === ch.toLowerCase() ? lat : lat[0].toUpperCase() + lat.slice(1);
});

const words = text => (text.match(/[\p{L}\p{N}]+/gu) || []).length;

function essenceProblems(text, question, lang = "ru") {
  const problems = [];
  if (text.length > ESSENCE_LIMIT) problems.push(`длина ${text.length}`);
  // по-сербски буквы уже переведены в латиницу (toLatin); русские слова остаются узнаваемыми по ы, э, щ, ъ
  if (lang === "sr") {
    if (/[ыэщъё]/i.test(text)) problems.push("nije na srpskom");
    return problems;
  }
  // обычные слова латиницей, которых нет в оригинале: «following», «near» (названия пишутся с заглавной — не в счёт)
  const source = new Set(question.toLowerCase().match(/[a-zčćžšđ]+/g) || []);
  const latin = [...new Set(text.match(/(?<![\p{L}])[a-z]{2,}(?![\p{L}])/gu) || [])].filter(w => !source.has(w));
  if (latin.length) problems.push("латиница: " + latin.slice(0, 3).join(", "));
  if (/[čćžšđ]/i.test(text) && !/[а-яё]/i.test(text)) problems.push("не по-русски");
  return problems;
}

// всё ещё длинно — отрезаем последние части после «;»: Haiku пишет «главное; подробность»
function cutClauses(text) {
  if (!text || text.length <= ESSENCE_LIMIT || !text.includes("; ")) return text;
  const parts = text.split("; ");
  while (parts.length > 1 && parts.join("; ").length > ESSENCE_LIMIT) parts.pop();
  return parts.join("; ");
}
