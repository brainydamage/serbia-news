// кнопки под отчётом проверки тем, ответы сборки, запись в репозиторий
import test from "node:test";
import assert from "node:assert/strict";
import { setup, BUILD } from "./setup.js";

const DAY = "2026-12-30";
const files = () => ({ "commands:stories-commands.json": '{"commands": [{"id": 7, "do": "unmerge", "story": "s1"}]}' });
const added = s => JSON.parse(s.files["commands:stories-commands.json"]).commands.slice(1).map(({ t, message, ...c }) => c);

test("отчёт с кнопками: отметить, снять, применить одним коммитом", async () => {
  const s = setup(files());
  const button = (n, sure = "") => ({ text: `Находка ${n}`, data: `fix:${DAY}:${n}${sure}` });
  await s.call("POST", "/stories", { results: [
    { text: "Отчёт, часть 1", message: 3, buttons: [[button(1), button(2, ":s")], [{ text: "без данных" }]] },
    { text: "Отчёт, часть 2", buttons: [[button(3)]] }, { text: "" }, { text: "просто ответ", message: 4 },
  ] }, BUILD);
  assert.equal(s.sent.length, 3);
  assert.equal(s.sent[2][1].reply_parameters.message_id, 4);
  const boards = () => s.read(`fix:${DAY}`);
  assert.deepEqual(boards()[101].at(-1), [{ text: "Применить отмеченные", callback_data: `fixgo:${DAY}` }]);
  const press = (data, id) => s.press(data, { id, rows: boards()[id] });

  await press(`fixgo:${DAY}`, 101);
  assert.match(s.sent.at(-1)[1].text, /Ничего не отмечено/);
  await press(`fix:${DAY}:1`, 101);
  await press(`fix:${DAY}:1`, 101);
  assert.match(s.sent.at(-1)[1].text, /Ничего не отмечено/);
  await press(`fix:${DAY}:2:s`, 101);
  await press(`fix:${DAY}:3`, 102);
  assert.match(s.sent.at(-1)[1].text, /Отмечено: 2/);
  assert.equal(s.commits.length, 0);
  await press(`fixgo:${DAY}`, 101);
  assert.equal(s.commits.length, 1);
  assert.deepEqual(added(s), [{ id: 8, do: "fix", day: DAY, which: 2 }, { id: 9, do: "fix", day: DAY, which: 3 }]);
  assert.deepEqual([boards()[101].flat().map(b => b.text), boards()[102]], [["Находка 1", "Применить отмеченные"], []]);
});

test("«все уверенные» — сразу; чужой чат и незнакомая кнопка — ничего", async () => {
  const s = setup(files());
  const rows = [[{ text: "1", callback_data: `fix:${DAY}:1` }, { text: "2", callback_data: `fix:${DAY}:2:s` }], [{ text: "все", callback_data: `fix:${DAY}:sure` }]];
  await s.press(`fix:${DAY}:sure`, { rows, chat: "-200" });
  await s.press("fix:завтра", { rows });
  assert.equal(s.commits.length, 0);
  await s.press(`fix:${DAY}:sure`, { rows });
  assert.deepEqual(added(s), [{ id: 8, do: "fix", day: DAY, which: "sure" }]);
  assert.deepEqual(s.read(`fix:${DAY}`)[50].flat().map(b => b.text), ["1", "Применить отмеченные"]);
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
