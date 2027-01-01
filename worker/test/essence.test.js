// суть одной фразой: правка ответа модели, жалоба на описание, тексты от сборки; жалоба на новость из тем
import test from "node:test";
import assert from "node:assert/strict";
import { setup, BUILD, ITEM } from "./setup.js";

const GOOD = "Правительство Сербии приняло бюджет на следующий год и отправило его в Скупщину";
// answers — ответы модели по очереди; строка вместо JSON — сломанный ответ, Error — сбой API
async function essences(...answers) {
  const s = setup();
  s.asked = [];
  globalThis.model = request => {
    s.asked.push(request);
    const answer = answers.shift();
    if (answer instanceof Error) throw answer;
    return { usage: { input_tokens: 1000, output_tokens: 100 }, content: [{ type: "text", text: JSON.stringify({ essence: answer }) }] };
  };
  const batch = { id: ITEM.tx, system: "правила", system_sr: "pravila", items: { [ITEM.url]: { ru: "Вопрос: ", sr: "Pitanje: ", text: "tekst" } } };
  assert.deepEqual(await (await s.call("POST", "/texts", batch, BUILD)).json(), { ok: true, items: 1 });
  s.ask = async (body = {}) => (await s.call("POST", "/essence", { url: ITEM.url, lang: "ru", ...body })).json();
  s.complain = async () => (await s.call("POST", "/report", { url: ITEM.url, kind: "essence" })).json();
  return s;
}

test("тексты: негодная пачка не сохраняется", async () => {
  const s = setup();
  for (const body of [{}, { id: "1", system: "x", items: {} }, { id: ITEM.tx, items: {} }]) assert.equal((await s.call("POST", "/texts", body, BUILD)).status, 400);
  assert.deepEqual(s.kv, {});
});

test("суть: латиница и сербские буквы внутри слов правятся по таблице", async () => {
  const s = await essences("Министр Зdравкович и Марија Ђурић приняли бюджет на следующий год в Скупщине.");
  assert.equal((await s.ask()).text, "Министр Здравкович и Мария Джурич приняли бюджет на следующий год в Скупщине");
  assert.equal(s.asked.length, 1);
});

test("суть по-сербски — латиницей и со своими правилами", async () => {
  const s = await essences("Влада Србије усвојила је буџет за следећу годину и послала га у Скупштину");
  assert.equal((await s.ask({ lang: "sr" })).text, "Vlada Srbije usvojila je budžet za sledeću godinu i poslala ga u Skupštinu");
  assert.equal(s.asked[0].system, "pravila");
});

test("суть: обрывок переспрашиваем, чужие слова и длину — просим исправить", async () => {
  const s = await essences("Высшая прокуратура", `${GOOD} following`, GOOD);
  assert.equal((await s.ask()).text, GOOD);
  assert.equal(s.asked.length, 3);
  assert.match(s.asked[2].messages[0].content, /латиница: following/);
  const part = `${GOOD}, где за него проголосуют все депутаты правящей партии и союзники`;
  const long = await essences(`${part}; ${part}`, `${part}; ${part}`);
  assert.equal((await long.ask()).text, part);
});

test("суть: сбой модели не запоминаем", async () => {
  const s = await essences(new Error("сбой"), GOOD);
  assert.deepEqual(await s.ask(), { error: "model" });
  assert.equal((await s.ask()).text, GOOD);
});

test("жалоба на описание: переписывает Sonnet, на второй раз прячем", async () => {
  const better = "Кабинет министров Сербии утвердил бюджет на следующий год и передал его депутатам";
  const s = await essences(GOOD, better);
  await s.ask();
  assert.equal((await s.complain()).text, better);
  assert.match(s.asked[1].model, /sonnet/);
  assert.ok(s.asked[1].messages[0].content.includes(`«${GOOD}»`));
  assert.ok(s.sent[0][1].text.includes(`Было: ${GOOD}\nСтало (Sonnet): ${better}`));
  assert.equal((await s.ask()).text, better);
  assert.equal((await s.complain()).text, null);
  assert.match(s.sent[1][1].text, /уже переписано Sonnet/);
  assert.equal((await s.ask()).text, null);
  assert.equal(s.asked.length, 2);
});

test("жалоба на перевод новости, которой в ленте уже нет, но есть в темах", async () => {
  const s = setup();
  const url = "https://rtv.rs/1";
  s.site.themes = { stories: [{ items: [{ url, source: "RTV", sr: "Pupovac", ru: "Пуповича" }] }] };
  await s.call("POST", "/report", { url });
  await s.call("POST", "/report", { url, comment: "Пуповац" });
  assert.match(s.sent[0][1].text, /Плохой перевод — RTV[^]*Оригинал: Pupovac\nПеревод: Пуповича/);
  assert.match(s.sent[1][1].text, /жалоба №2/);
  const reports = async () => (await (await s.call("GET", "/reports", null, BUILD)).json()).reports;
  assert.deepEqual((await reports())[0].comments, ["Пуповац"]);
  await s.call("POST", "/reports", { results: [{ url, status: "error" }, { url, status: "странный" }] }, BUILD);
  assert.deepEqual(s.sent.slice(2).map(([, m]) => m.message_id), [101, 102]);
  assert.equal((await reports()).length, 1);  // не вышло — остаётся в списке
});
