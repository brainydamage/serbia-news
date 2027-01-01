// worker собирает wrangler, а тесты идут в чистом Node: costs.html — пустой текст, вместо SDK — модель из теста
import { registerHooks } from "node:module";

const STUBS = {
  "./costs.html": "export default '<html></html>';",
  "@anthropic-ai/sdk": "export default class { messages = { create: request => globalThis.model(request) }; }",
};
registerHooks({
  resolve: (name, context, next) => STUBS[name] ? { url: `stub:${name}`, format: "module", shortCircuit: true } : next(name, context),
  load: (url, context, next) => url.startsWith("stub:") ? { format: "module", source: STUBS[url.slice(5)], shortCircuit: true } : next(url, context),
});
const { default: worker } = await import("../src/index.js");

export const CHAT = "-100";
export const ITEM = { url: "https://a.rs/1", title: "Vlada usvojila budžet", summary: "", ru: { title: "Правительство приняло бюджет", summary: "" }, tx: "261230100000" };

export async function secretOf(token) {
  const digest = await crypto.subtle.digest("SHA-1", new TextEncoder().encode(`webhook:${token}`));
  return Buffer.from(digest).toString("hex").slice(0, 16);
}

// KV, Telegram, GitHub и data.json — в памяти; любой другой адрес — ошибка.
// refuse — методы, которые Telegram сейчас не принимает; github.conflicts — сколько раз подряд ответить «файл изменился»,
// github.builds — запуски сборки, github.noBuilds — отказывать в них. Файлы ветки commands — с её именем: «commands:файл»
export function setup(files = {}) {
  const kv = {}, meta = {}, sent = [], commits = [], waiting = [], refuse = new Set(), github = { conflicts: 0, builds: [], noBuilds: false };
  const site = { data: { sources: [{ name: "A", items: [ITEM] }] }, themes: { stories: [] } };
  const env = {
    TELEGRAM_TOKEN: "t", TELEGRAM_CHAT_ID: CHAT, REPORTS_TOKEN: "build", STATS_KEY: "stats", GITHUB_TOKEN: "g", ANTHROPIC_API_KEY: "a",
    REPORTS: {
      get: async (key, type) => {
        const value = kv[key];
        return value === undefined ? null : (type?.type || type) === "json" ? JSON.parse(value) : value;
      },
      put: async (key, value, options) => { kv[key] = value; meta[key] = options?.metadata; },
      getWithMetadata: async key => ({ value: kv[key] ?? null, metadata: meta[key] ?? null }),
      delete: async key => { delete kv[key]; },
      list: async ({ prefix = "" } = {}) => ({ keys: Object.keys(kv).filter(k => k.startsWith(prefix)).map(name => ({ name, metadata: meta[name] })), list_complete: true }),
    },
  };
  globalThis.model = () => { throw new Error("модель не ждали"); };
  globalThis.fetch = async (url, options = {}) => {
    url = String(url);
    if (url.startsWith("https://api.telegram.org/")) {
      const method = url.split("/").pop();
      if (refuse.has(method)) return Response.json({ ok: false }, { status: 400 });
      sent.push([method, JSON.parse(options.body)]);
      return Response.json({ ok: true, result: { message_id: 100 + sent.length } });
    }
    if (url.startsWith("https://api.github.com/")) {
      if (url.endsWith("/dispatches")) {
        if (github.noBuilds) return Response.json({}, { status: 403 });
        github.builds.push(JSON.parse(options.body));
        return new Response(null, { status: 204 });
      }
      const branch = options.method === "PUT" ? JSON.parse(options.body).branch : new URL(url).searchParams.get("ref");
      const path = (branch === "main" ? "" : `${branch}:`) + url.split("/contents/")[1].split("?")[0];
      if (!(path in files)) return Response.json({}, { status: 404 });
      if (options.method !== "PUT") return Response.json({ sha: "s", content: Buffer.from(files[path]).toString("base64") });
      if (github.conflicts-- > 0) return Response.json({}, { status: 409 });
      const { content, message } = JSON.parse(options.body);
      files[path] = Buffer.from(content, "base64").toString();
      commits.push([path, message]);
      return Response.json({});
    }
    if (url.startsWith("https://vestomat.rs/data.json")) return Response.json(site.data);
    if (url.startsWith("https://vestomat.rs/themes.json")) return Response.json(site.themes);
    throw new Error(`тест пошёл в сеть: ${url}`);
  };
  const call = async (method, path, body, headers = {}) => {
    const response = await worker.fetch(new Request(`https://w${path}`, { method, headers, body: body && JSON.stringify(body) }), env,
      { waitUntil: p => waiting.push(p) });
    await Promise.all(waiting.splice(0));
    return response;
  };
  const update = async body => call("POST", "/telegram", body, { "X-Telegram-Bot-Api-Secret-Token": await secretOf("t") });
  const say = (text, chat = CHAT, more = {}) => update({ message: { text, message_id: 5, chat: { id: Number(chat) }, ...more } });
  // нажатие кнопки под сообщением бота
  const press = (data, { id = 50, rows = [], chat = CHAT } = {}) => update({ callback_query: { id: "q", data,
    message: { message_id: id, chat: { id: Number(chat) }, reply_markup: { inline_keyboard: rows } } } });
  const read = key => kv[key] && JSON.parse(kv[key]);
  return { kv, sent, commits, files, env, site, refuse, github, call, say, press, read };
}

export const BUILD = { Authorization: "Bearer build" };
