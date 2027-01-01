// сторож лент, упавшие сборки, непереведённое, подключение webhook
import test from "node:test";
import assert from "node:assert/strict";
import { setup, BUILD } from "./setup.js";

const ago = hours => new Date(Date.now() - hours * 3600e3).toISOString();
const A = "https://a.rs/feed", B = "https://b.rs/feed";

test("сторож лент: тревога один раз, отбой — ответом на неё", async () => {
  const s = setup();
  const feeds = (problems, more = {}) => s.call("POST", "/feeds", { feeds: [A, B], problems, ...more }, BUILD);
  const broken = { name: "Альфа", site: "https://a.rs", feed: A, kind: "broken", since: ago(30), detail: "HTTP 403" };
  const silent = { name: "Бета", site: "https://b.rs", feed: B, kind: "silent", since: ago(75), detail: "заголовок", gap_hours: 5 };
  s.refuse.add("sendMessage");
  await feeds([broken, silent]);
  assert.equal(s.kv.feeds, undefined);  // не дошло — напомним в следующую сборку
  s.refuse.clear();
  for (let n = 0; n < 2; n++) await feeds([broken, silent]);
  assert.equal(s.sent.length, 1);
  assert.match(s.sent[0][1].text, /🔴 Альфа не открывается с .+ \(30 ч\)\nОшибка: HTTP 403[^]*🔇 Бета молчит с .+ \(3 дня\)[^]*раз в 5 ч/);
  await s.say("/silent");
  assert.match(s.sent[1][1].text, /СТОРОЖ ЛЕНТ: 2\n🔇 молчит: Бета[^]*🔴 не открывается: Альфа/);

  await feeds([silent]);
  assert.match(s.sent[2][1].text, /Альфа снова открывается/);
  assert.equal(s.sent[2][1].reply_parameters.message_id, 101);
  await feeds([], { newest: { [B]: ago(1) } });
  assert.match(s.sent[3][1].text, /Бета снова пишет/);
  await s.say("/silent");
  assert.match(s.sent[4][1].text, /все ленты пишут/);
});

test("сторож лент: выходной — отбой, убранную ленту забываем молча", async () => {
  const s = setup();
  s.kv.feeds = JSON.stringify({ [A]: { name: "Альфа", kind: "silent", since: ago(30), message: 7 }, [B]: { name: "Бета", kind: "silent", since: ago(30), message: 8 } });
  await s.call("POST", "/feeds", { feeds: [A], problems: [], resting: [A] }, BUILD);
  assert.equal(s.sent.length, 1);
  assert.match(s.sent[0][1].text, /Альфа — отбой: по выходным/);
  assert.deepEqual(s.read("feeds"), {});
});

test("упавшие сборки: одно сообщение и одно «снова проходят»", async () => {
  const s = setup();
  const build = body => s.call("POST", "/build", body, BUILD);
  await build({ state: "up" });
  assert.equal(s.sent.length, 0);
  for (let n = 0; n < 2; n++) await build({ state: "down", streak: 3, url: "https://github.com/run", step: "Tests" });
  assert.equal(s.sent.length, 1);
  assert.match(s.sent[0][1].text, /3 подряд\nУпал шаг: Tests\nhttps/);
  for (let n = 0; n < 2; n++) await build({ state: "up" });
  assert.equal(s.sent.length, 2);
  assert.equal(s.sent[1][1].reply_parameters.message_id, 101);
});

test("непереведённое: каждая новость один раз", async () => {
  const s = setup();
  const item = { url: "https://a.rs/2", source: "A", title: "Naslov", summary: "Lid", reason: "сербские буквы", attempt: "Наслов", attempt_summary: "Лид" };
  const send = items => s.call("POST", "/untranslated", { items }, BUILD).then(r => r.json());
  s.refuse.add("sendMessage");
  assert.equal((await send([item])).sent, false);
  s.refuse.clear();
  assert.deepEqual(await send([item, { title: "без адреса" }]), { ok: true, new: 1, sent: true });
  assert.match(s.sent[0][1].text, /Не перевелось: 1\n\nA: Naslov\nПодводка: Lid\nМодель: Наслов\nМодель, подводка: Лид\nПричина: сербские буквы\nhttps:\/\/a\.rs\/2/);
  assert.equal((await send([item])).new, 0);
});

test("webhook подключается один раз и снова, если Telegram не принял", async () => {
  const s = setup();
  const stats = () => s.call("POST", "/stats", { kinds: { new: { items: 1, in: 1, out: 1, usd: 0.01 } } }, BUILD);
  s.refuse.add("setMyCommands");
  await stats();
  s.refuse.clear();
  for (let n = 0; n < 2; n++) await stats();
  assert.deepEqual(s.sent.map(([method]) => method), ["setWebhook", "setWebhook", "setMyCommands", "setMyCommands"]);
  assert.deepEqual([s.sent[0][1].url, s.sent[0][1].allowed_updates], ["https://w/telegram", ["message", "callback_query"]]);
});
