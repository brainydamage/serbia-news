// срочное: пост и опровержение
import test from "node:test";
import assert from "node:assert/strict";
import { setup, BUILD } from "./setup.js";

const POST = { id: "p1", text: "<b>Срочно</b>", theme: "s5", fact: "Взрыв в Бариче" };
const REFUTE = { id: "p1", level: "event", claim: "погибли двое", by: "Танјуг", edit: "<s>Срочно</s>", notice: "Поправка" };
async function posted({ channel = true } = {}) {
  const s = setup();
  if (channel) s.env.LIVE_CHAT_ID = "@live";
  s.live = body => s.call("POST", "/live", body, BUILD);
  assert.equal((await s.live(POST)).status, 200);
  s.sent.length = 0;
  s.item = () => s.read("live").items[0];
  return s;
}
const methods = s => s.sent.map(([method]) => method);

test("срочное: один пост на событие, не дошло — ошибка и без записи", async () => {
  const s = await posted();
  assert.equal(s.item().chan, 101);
  assert.equal((await (await s.live(POST)).json()).already, true);
  assert.equal(s.sent.length, 0);
  assert.equal((await s.live({ id: "p2" })).status, 400);
  s.refuse.add("sendMessage");
  assert.equal((await s.live({ ...POST, id: "p2" })).status, 502);
  assert.equal(s.read("live").items.length, 1);
});

test("опровержение: пост исправлен, поправка ответом, второй раз — ничего", async () => {
  const s = await posted();
  assert.deepEqual(await (await s.live({ refute: REFUTE })).json(), { ok: true, fixed: true });
  assert.deepEqual(methods(s), ["editMessageText", "sendMessage"]);
  assert.equal(s.sent[0][1].message_id, 101);
  assert.deepEqual([s.sent[1][1].text, s.sent[1][1].reply_parameters], ["Поправка", { message_id: 101 }]);
  assert.equal((await (await s.live({ refute: REFUTE })).json()).already, true);
  assert.equal(s.sent.length, 2);
  // прецедент для модели
  assert.deepEqual((await (await s.call("GET", "/live", null, BUILD)).json()).feedback.map(i => [i.refuted, i.claim]), [["event", "погибли двое"]]);
});

test("опровержение: поправка не ушла — правку не повторяем, после трёх попыток бросаем", async () => {
  const s = await posted();
  s.refuse.add("sendMessage");
  for (let n = 0; n < 2; n++) assert.equal((await s.live({ refute: REFUTE })).status, 502);
  assert.deepEqual(methods(s), ["editMessageText"]);
  assert.deepEqual(await (await s.live({ refute: REFUTE })).json(), { ok: true, fixed: false });
  assert.equal(s.item().refute.done, "failed");
  s.refuse.clear();
  await s.live({ refute: REFUTE });
  assert.deepEqual(methods(s), ["editMessageText"]);
});

test("опровержение: пост не исправить — предупреждаем в чат", async () => {
  const s = await posted();
  s.refuse.add("editMessageText");
  for (let n = 0; n < 3; n++) await s.live({ refute: REFUTE });
  assert.equal(s.sent.length, 1);
  assert.equal(s.sent[0][1].chat_id, "-100");
  assert.match(s.sent[0][1].text, /не получилось исправить пост/);
  assert.equal(s.item().refuted, undefined);
});

test("черновик срочного опровергать негде", async () => {
  const s = await posted({ channel: false });
  assert.deepEqual(await (await s.live({ refute: REFUTE })).json(), { ok: true, fixed: false });
  assert.equal(s.sent.length, 0);
});
