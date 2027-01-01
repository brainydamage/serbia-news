// доступ, команды и глоссарий, жалобы, суть, расходы; остальное — в соседних файлах.
// Запуск: npm test в папке worker/ (npm install не нужен)
import test from "node:test";
import assert from "node:assert/strict";
import { setup, secretOf, BUILD, ITEM } from "./setup.js";

const commandsOf = files => JSON.parse(files["commands:stories-commands.json"]).commands;
const withCommands = () => ({ "commands:stories-commands.json": '{"commands": [{"id": 7, "do": "unmerge", "story": "s1"}]}' });

test("служебные адреса без пароля закрыты", async () => {
  const { call, env, sent } = setup();
  for (const path of ["/reports", "/stats", "/untranslated", "/feeds", "/build", "/stories", "/texts", "/daily", "/live"]) {
    assert.equal((await call("POST", path, {})).status, 401, path);
    assert.equal((await call("POST", path, {}, { Authorization: "Bearer нет" }).catch(() => ({ status: 401 }))).status, 401, path);
  }
  for (const path of ["/reports", "/stats", "/daily", "/live"]) assert.equal((await call("GET", path)).status, 401, path);
  assert.equal((await call("GET", "/stats", null, BUILD)).status, 401);  // у страницы расходов свой ключ
  delete env.REPORTS_TOKEN;
  assert.equal((await call("GET", "/reports", null, { Authorization: "Bearer undefined" })).status, 401);
  assert.equal((await call("GET", "/market", null, BUILD)).status, 404);
  assert.equal(sent.length, 0);
});

test("запросы не от Telegram и чужие чаты — без ответа", async () => {
  const { call, say, sent, commits } = setup(withCommands());
  const update = { message: { text: "/unmerge s2", message_id: 1, chat: { id: -100 } } };
  assert.equal((await call("POST", "/telegram", update)).status, 401);
  assert.equal((await call("POST", "/telegram", update, { "X-Telegram-Bot-Api-Secret-Token": await secretOf("чужой") })).status, 401);
  assert.equal((await say("/unmerge s2", "-200")).status, 200);
  assert.deepEqual([sent, commits], [[], []]);
});

test("команды тем пишутся в ветку commands и запускают сборку", async () => {
  const { say, files, commits, sent, github } = setup(withCommands());
  await say("/move №1234 1240 https://vestomat.rs/ru/plot/pozhar-v-belgrade/\n/merge s12 s13\n/rename s14 Встречи Чупича с послами");
  assert.deepEqual(commandsOf(files).slice(1).map(({ t, message, ...c }) => c), [
    { id: 8, do: "move", news: [1234, 1240], to: "pozhar-v-belgrade" },
    { id: 9, do: "merge", story: "s12", to: "s13" },
    { id: 10, do: "rename", story: "s14", name: "Встречи Чупича с послами" },
  ]);
  assert.equal(commits.length, 1);  // один коммит — одна сборка
  assert.deepEqual(github.builds, [{ event_type: "commands" }]);
  assert.equal(sent.length, 1);
});

test("неверная команда — подсказка, файл не тронут", async () => {
  const { say, commits, sent } = setup(withCommands());
  await say("/merge s12");
  await say("/move 5 https://evil.rs/ru/plot/pozhar-v-belgrade/");
  await say("просто текст");
  assert.equal(commits.length, 0);
  assert.equal(sent.length, 3);
  for (const [, { text }] of sent) assert.match(text, /глоссарий/);
});

test("глоссарий: добавить, исправить, удалить, не потеряв пояснений", async () => {
  const { say, files, commits, github } = setup({ "glossary.json": '{"names": [{"sr": "NIS", "ru": "НИС", "note": "нефть"}, {"sr": "Lazić", "ru": "Лазич"}]}' });
  await say("nis = NIS\nAir Serbia → Air Serbia\nудалить Lazić");
  assert.deepEqual(JSON.parse(files["glossary.json"]).names, [{ sr: "NIS", ru: "NIS", note: "нефть" }, { sr: "Air Serbia", ru: "Air Serbia" }]);
  await say("Air Serbia = Air Serbia");
  assert.equal(commits.length, 1);  // уже есть — без коммита и лишней сборки
  assert.equal(github.builds.length, 0);  // глоссарий — в main, его сборку запускает сам коммит
});

test("жалоба на перевод: в Telegram, в список сборки и из него", async () => {
  const { call, sent } = setup();
  assert.equal((await call("POST", "/report", { url: ITEM.url, comment: "не то" })).status, 200);
  assert.match(sent[0][1].text, /Плохой перевод[^]*Правительство приняло бюджет[^]*не то/);
  const open = async () => (await (await call("GET", "/reports", null, BUILD)).json()).reports.map(r => r.url);
  assert.deepEqual(await open(), [ITEM.url]);
  await call("POST", "/reports", { results: [{ url: ITEM.url, status: "fixed" }] }, BUILD);
  assert.equal(sent.at(-1)[0], "setMessageReaction");
  assert.deepEqual(await open(), []);
});

test("жалоба: чужая новость, бот, слишком часто", async () => {
  const { call, sent } = setup();
  assert.equal((await call("POST", "/report", { url: "https://evil.rs" })).status, 404);
  assert.equal((await call("POST", "/report", { url: ITEM.url, website: "spam" })).status, 200);
  assert.equal(sent.length, 0);
  const statuses = [];
  for (let n = 0; n < 11; n++) statuses.push((await call("POST", "/report", { url: ITEM.url })).status);
  assert.equal(statuses.at(-1), 429);
});

test("ответ виден только своему сайту", async () => {
  const { call } = setup();
  const origin = async from => (await call("POST", "/report", { url: ITEM.url }, { Origin: from })).headers.get("Access-Control-Allow-Origin");
  assert.equal(await origin("https://vestomat.rs"), "https://vestomat.rs");
  assert.equal(await origin("https://evil.rs"), null);
});

function essences(answer) {
  const s = setup();
  s.kv[`tx:${ITEM.tx}`] = JSON.stringify({ system: "правила", system_sr: "pravila", items: { [ITEM.url]: { ru: "Вопрос: ", sr: "Pitanje: ", text: "tekst" } } });
  s.asked = 0;
  globalThis.model = () => {
    s.asked++;
    return { stop_reason: "end_turn", usage: { input_tokens: 1000, output_tokens: 100 }, content: [{ type: "text", text: JSON.stringify({ essence: answer }) }] };
  };
  s.ask = (body = {}) => s.call("POST", "/essence", { url: ITEM.url, lang: "ru", ...body });
  return s;
}

test("суть: модель спрашиваем один раз, дальше — из кэша", async () => {
  const s = essences("Правительство Сербии приняло бюджет на следующий год и отправило его в Скупщину");
  const first = await (await s.ask()).json();
  assert.match(first.text, /приняло бюджет/);
  assert.deepEqual(await (await s.ask()).json(), first);
  assert.equal(s.asked, 1);
  assert.ok(Object.values(JSON.parse(s.kv["essence-stats"]).days)[0].usd > 0);
});

test("суть: отказ модели тоже запоминаем", async () => {
  const s = essences("НЕТ");
  for (let n = 0; n < 2; n++) assert.equal((await (await s.ask()).json()).text, null);
  assert.equal(s.asked, 1);
});

test("суть: дневной лимит расходов", async () => {
  const s = essences("не важно");
  const day = new Date().toLocaleString("sv-SE", { timeZone: "Europe/Belgrade" }).slice(0, 10);
  s.kv["essence-stats"] = JSON.stringify({ days: { [day]: { usd: 1 } } });
  assert.equal((await s.ask()).status, 429);
  assert.equal(s.asked, 0);
});

test("расходы складываются по дням", async () => {
  const { call } = setup();
  for (let n = 0; n < 2; n++) assert.equal((await call("POST", "/stats", { kinds: { new: { items: 5, in: 10, out: 2, usd: 0.01 } } }, BUILD)).status, 200);
  const { days, builds } = await (await call("GET", "/stats", null, { Authorization: "Bearer stats" })).json();
  const [day] = Object.values(days);
  assert.deepEqual([day.builds, day.new.usd, builds.length], [2, 0.02, 2]);
});
