// сводка дня в канал, «/news» и «/news_stats»
import test from "node:test";
import assert from "node:assert/strict";
import { setup, BUILD } from "./setup.js";

const DAY = { day: "2026-12-30", label: "30 декабря", text: "<b>Сводка</b>", rich: "<h1>Сводка</h1>", short: "Коротко <важное>" };
const post = (s, more = {}) => s.call("POST", "/daily", { ...DAY, ...more }, BUILD);
const withChannel = () => {
  const s = setup();
  s.env.DAILY_CHAT_ID = "@daily";
  return s;
};

test("сводка: в канал один раз, правка — на месте", async () => {
  const s = withChannel();
  assert.deepEqual(await (await post(s)).json(), { ok: true, to: "@daily", kind: "rich" });
  assert.deepEqual(s.sent[0], ["sendRichMessage", { chat_id: "@daily", rich_message: { html: DAY.rich } }]);
  assert.equal((await (await post(s)).json()).already, true);
  assert.equal(s.sent.length, 1);
  assert.equal((await (await post(s, { again: true })).json()).edited, true);
  assert.equal(s.sent[1][0], "editMessageText");
  assert.equal(s.sent[1][1].message_id, 101);
  assert.equal(s.sent.length, 2);
});

test("сводка: rich не прошёл — уходит простой текст, не ушёл и он — ошибка и без отметки", async () => {
  const s = withChannel();
  s.refuse.add("sendRichMessage");
  const answer = await (await post(s)).json();
  assert.equal(answer.kind, "plain");
  assert.match(answer.rich_error, /^400/);
  assert.equal(s.sent[0][1].text, DAY.text);
  s.refuse.add("sendMessage");
  assert.equal((await post(s, { day: "2026-12-31" })).status, 502);
  assert.equal(s.kv["daily:@daily:2026-12-31"], undefined);  // следующая сборка попробует ещё раз
});

test("сводка: черновик — в чат жалоб и не для /news", async () => {
  const s = withChannel();
  assert.equal((await (await post(s, { draft: true })).json()).to, "draft");
  assert.deepEqual(s.sent.map(([, m]) => m.chat_id), ["-100", "-100"]);
  assert.match(s.sent[1][1].text, /^Черновик \/news/);
  assert.equal(s.kv.news, undefined);
  assert.equal((await post(s, { day: "вчера" })).status, 400);
});

test("/news: в группе видит только спросивший, в личке — обычный ответ", async () => {
  const s = withChannel();
  await s.say("/news", "77", { chat: { id: 77, type: "private" }, from: { id: 1 } });
  assert.match(s.sent[0][1].text, /Сводки пока нет/);
  await post(s);
  await post(s, { day: "2026-12-29", label: "29 декабря" });  // правка старого поста свежую не затирает
  s.sent.length = 0;
  await s.say("/news@vestomat_reports_bot", "-500", { chat: { id: -500, type: "group" }, from: { id: 1 }, ephemeral_message_id: 9 });
  const [method, message] = s.sent[0];
  assert.equal(method, "sendMessage");
  assert.equal(message.chat_id, -500);
  assert.deepEqual(message.ephemeral_message_parameters, { receiver_user_id: 1 });
  assert.deepEqual(message.reply_parameters, { ephemeral_message_id: 9 });
  assert.equal(message.text, '<b>30 декабря</b>\n\nКоротко &lt;важное&gt;\n\n<a href="https://t.me/vestomat_daily/102">Полная сводка</a>');
  await s.say("/news", "77", { chat: { id: 77, type: "private" }, from: { id: 1 } });
  assert.equal(s.sent[1][1].ephemeral_message_parameters, undefined);
});

test("/news_stats: люди без имён, клики и дни", async () => {
  const s = setup();
  const ask = id => s.say("/news", "77", { chat: { id: 77, type: "private" }, from: { id } });
  await s.say("/news_stats");
  assert.match(s.sent[0][1].text, /ещё не вызывали/);
  for (const id of [111, 222, 111]) await ask(id);
  s.refuse.add("sendMessage");
  await ask(333);  // ответ не дошёл — не считаем
  s.refuse.clear();
  await s.say("/news_stats");
  const text = s.sent.at(-1)[1].text;
  assert.match(text, /: 3 клика, 2 юзера\n7 дней: 3 клика, 2 юзера \(новых 2\)/);
  assert.match(text, /u1: 2 клика, 1 день/);
  assert.doesNotMatch(text + Object.keys(s.kv).join(), /111|222/);
});
