// 🗳 Первые результаты президентских выборов 27.12.2026 на сайте РИК — один раз, в чат монитора Polymarket (market.js).
// Страница rezultati/ пустая и берёт цифры отсюда же: POST /get_results/ (без X-Requested-With сайт отвечает пустым).
// Cron — каждую минуту, вместе с бумажной копией (paper.js): у монитора запросов за запуск и так почти 50.
// Сообщили — KV "rik_first_<номер выборов>", дальше сайт не спрашиваем. Следующие выборы — новый ROUND (список — /get-elections/).

import { send, esc } from "./market.js";

const PAGE = "https://www.rik.parlament.gov.rs/542645/rezultati/";
const API = "https://www.rik.parlament.gov.rs/get_results/";
const TYPE = 1; // председнички
const ROUND = 824732; // «Председнички 2026»

// «6.448.150» → 6448150; прочерк и пусто → 0
const number = s => Number(String(s ?? "").replace(/\D/g, "")) || 0;
const spaced = n => n.toLocaleString("ru-RU");

export async function rikTick(env, telegram, { type = TYPE, round = ROUND } = {}) {
  const key = `rik_first_${round}`;
  if (await env.REPORTS.get(key)) return { done: true };
  const response = await fetch(API, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded", "X-Requested-With": "XMLHttpRequest", "User-Agent": "Mozilla/5.0 (compatible; results-check)" },
    body: new URLSearchParams({ should_update_pies: 1, type, election_round: round, region: 0, municipality: 0, election_station: 0 }).toString(),
    signal: AbortSignal.timeout(20000),
  });
  if (!response.ok) throw new Error(`${response.status} get_results`);
  const { stat_sum_numbers: sum, table_data: rows } = await response.json();
  if (!sum || !Array.isArray(rows)) throw new Error("get_results: другой формат ответа");

  const processed = number(sum.processed_stations), stations = number(sum.number_of_stations);
  const list = rows.map(r => ({ name: r.list_name, votes: number(r.won_number), percent: r.won_percent })).sort((a, b) => b.votes - a.votes);
  if (!processed && !list.some(r => r.votes)) return { processed, stations };

  const share = stations ? ` (${(processed / stations * 100).toFixed(1).replace(".", ",")}%)` : "";
  const text = [
    `🗳 <b>РИК: первые результаты — ${esc(sum.election_title)}</b>`,
    `Обработано участков: ${spaced(processed)} из ${spaced(stations)}${share}`,
    "",
    ...list.slice(0, 10).map(r => `${esc(r.name)} — <b>${r.percent == null ? "?" : String(r.percent).replace(".", ",")}%</b> · ${spaced(r.votes)}`),
    "",
    `${sum.datetime && sum.datetime !== "-" ? `Данные на ${esc(sum.datetime)} · ` : ""}<a href="${PAGE}">сайт РИК</a>`,
  ].join("\n");
  // не дошло до Telegram — не отмечаем, следующая минута попробует снова
  if (!(await send(env, telegram, text))) throw new Error("сообщение не отправлено");
  await env.REPORTS.put(key, new Date().toISOString());
  return { processed, stations, sent: true };
}
