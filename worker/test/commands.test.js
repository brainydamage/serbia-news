// команды темам, ответы сборки, запись в репозиторий
import test from "node:test";
import assert from "node:assert/strict";
import { setup, BUILD } from "./setup.js";

const files = () => ({ "commands:stories-commands.json": '{"commands": [{"id": 7, "do": "unmerge", "story": "s1"}]}' });
const added = s => JSON.parse(s.files["commands:stories-commands.json"]).commands.slice(1).map(({ t, message, ...c }) => c);

test("ответы сборки: на сообщение с командой и просто сообщением", async () => {
  const s = setup();
  await s.call("POST", "/stories", { results: [{ text: "s3 → s4", message: 4 }, { text: "" }, { text: "Сводка за неделю", message: null }] }, BUILD);
  assert.deepEqual(s.sent.map(([method, body]) => [method, body.text, body.reply_parameters?.message_id]),
    [["sendMessage", "s3 → s4", 4], ["sendMessage", "Сводка за неделю", undefined]]);
});

test("кнопка под старым сообщением — только ответ", async () => {
  const s = setup(files());
  for (const data of ["fix:2026-12-20:1", "live:no:p1"]) await s.press(data);
  assert.deepEqual(s.sent.map(([method]) => method), ["answerCallbackQuery", "answerCallbackQuery"]);
  assert.equal(s.commits.length, 0);
});

test("файл изменился во время записи — пробуем ещё раз, потом говорим об ошибке", async () => {
  const s = setup({ ...files(), "glossary.json": '{"names": []}' });
  for (const text of ["/split s3 s4", "NIS = НИС"]) {
    s.github.conflicts = 1;
    await s.say(text);
  }
  assert.equal(s.commits.length, 2);
  assert.deepEqual(added(s), [{ id: 8, do: "split", parts: ["s3", "s4"] }]);
  for (const text of ["/unmerge s3", "NIN = НИН"]) {
    s.github.conflicts = 2;
    await s.say(text);
    assert.match(s.sent.at(-1)[1].text, /^Не получилось: .*всё время меняется/);
  }
  delete s.env.GITHUB_TOKEN;
  await s.say("/unmerge s3");
  assert.match(s.sent.at(-1)[1].text, /нет секрета GITHUB_TOKEN/);
  assert.equal(s.commits.length, 2);
});

test("сборка не запустилась — команда записана, и бот это говорит", async () => {
  const s = setup(files());
  s.github.noBuilds = true;
  await s.say("/unmerge s3");
  assert.equal(s.commits.length, 1);
  assert.match(s.sent.at(-1)[1].text, /применится в ближайшей плановой/);
});

test("файла команд нет — ошибка, а не счёт с единицы", async () => {
  const s = setup();
  await s.say("/unmerge s3");
  assert.equal(s.commits.length, 0);
  assert.match(s.sent.at(-1)[1].text, /^Не получилось: GitHub не отдал/);
});
