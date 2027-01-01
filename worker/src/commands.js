// Команды темам: разбор, запись в ветку commands, ответы сборки (/stories).
import { belgrade, json, telegram } from "./common.js";
import { fromBase64, githubHeaders, REPO, toBase64 } from "./github.js";

// команды — не код: они лежат в своей ветке, чтобы не засорять историю main (до 01.01.2027 — коммитами в main)
const COMMANDS_BRANCH = "commands", COMMANDS_PATH = "stories-commands.json";
const COMMANDS_KEEP = 200;  // последних команд в файле: сборка помнит, до какой дошла
export const GLOSSARY_HELP = [
  "Чтобы добавить название в глоссарий, напиши строку «как в оригинале = как по-русски», можно несколько строк:",
  "Air Serbia = Air Serbia", "Republika Srpska = Республика Сербская", "",
  "Убрать: «удалить Air Serbia». Новости с этим названием переведутся заново в ближайшей сборке.",
  "", "Темы, по команде на строку. Тема — ссылка на её страницу или номер (s21607):",
  "/rename https://vestomat.rs/ru/plot/… Встречи Чупича с послами — своё название теме, модель его больше не меняет",
  "/rename https://vestomat.rs/ru/plot/… — вернуть название модели: назовёт заново в ближайшей сборке",
  "/merge ССЫЛКА1 ССЫЛКА2 — склеить: первая тема целиком во вторую",
  "/unmerge s12970 — отменить склейку; номер темы — в ответе на /merge",
  "", "/silent — какие ленты сейчас числятся молчащими или не открываются",
].join("\n");

// «/move 1234 s471», «/move №1234 new», «/move 1234 1240 new» (вместе), «/split s191 s298», «/unmerge s102», «/merge s1 s2»; в группе Telegram дописывает к команде
// @имя_бота — его отбрасываем. Не команда сюжетам — null
// тема в команде — номер sNNN, ссылка на её страницу (vestomat.rs/ru/plot/<адрес>/, /sr/…, архивная …/arhiv/tema/#<адрес>)
// или сам адрес; номер по адресу находит сборка (themes/commands.py). Номера на сайте не видно, а ссылка есть всегда
function themeRef(arg) {
  const a = String(arg || "").trim().replace(/^<|>$/g, "");
  if (/^s\d+$/.test(a)) return a;
  const url = a.match(/^(?:https?:\/\/)?(?:www\.)?vestomat\.rs\/(?:ru|sr)\/(?:plot\/([a-z0-9-]+)\/?|arhiv\/tema\/?#([a-z0-9-]+))\/?(?:[?#].*)?$/i);
  if (url) return (url[1] || url[2]).toLowerCase();
  return /^[a-z0-9]+(?:-[a-z0-9]+)+$/.test(a) ? a : null;  // адрес — слова через дефис
}

export function storyCommand(line) {
  // «/rename s21607» — назвать тему заново моделью; «/rename s21607 Встречи Чупича с послами» — своё название, закреплённое
  const rename = line.replace(/^(\/\w+)@\w+/, "$1").match(/^\/rename\s+(\S+)(?:\s+(.+))?$/s);
  if (rename && themeRef(rename[1])) {
    const story = themeRef(rename[1]);
    return rename[2]?.trim() ? { do: "rename", story, name: rename[2].trim() } : { do: "rename", story };
  }
  const [head, ...args] = line.replace(/^(\/\w+)@\w+/, "$1").split(/[\s,]+/).filter(Boolean);
  const refs = args.map(themeRef);
  const to = args.at(-1), numbers = args.slice(0, -1);
  if (head === "/move" && numbers.length && numbers.every(a => /^[№#]?\d+$/.test(a)) && (refs.at(-1) || to === "new")) {
    const news = numbers.map(a => Number(a.replace(/^[№#]/, "")));
    return { do: "move", news: news.length === 1 ? news[0] : news, to: to === "new" ? "new" : refs.at(-1) };
  }
  if (head === "/split" && args.length && refs.every(Boolean)) return { do: "split", parts: refs };
  if (head === "/unmerge" && args.length === 1 && refs[0]) return { do: "unmerge", story: refs[0] };
  if (head === "/merge" && args.length === 2 && refs.every(Boolean)) return { do: "merge", story: refs[0], to: refs[1] };
  return head.startsWith("/") && ["/move", "/split", "/unmerge", "/merge", "/rename"].includes(head) ? { do: "bad" } : null;
}

// stories-commands.json в ветке commands — по команде на строку; id растёт, сборка применяет те, что новее последней
// применённой. Поэтому файла нет — ошибка, а не пустой список: с новым счётом id команды молча не применились бы.
// Без бота в ту же ветку пишет tools/command.py
export async function addStoryCommands(env, commands, messageId) {
  const bad = commands.filter(c => c.do === "bad");
  if (bad.length) return GLOSSARY_HELP;
  if (!env.GITHUB_TOKEN) throw new Error("у worker нет секрета GITHUB_TOKEN");
  const api = `${env.GITHUB_API || "https://api.github.com"}/repos/${REPO}/contents/${COMMANDS_PATH}`;
  const headers = githubHeaders(env);
  for (let attempt = 0; attempt < 2; attempt++) {
    const file = await fetch(`${api}?ref=${COMMANDS_BRANCH}`, { headers });
    if (!file.ok) throw new Error(`GitHub не отдал ${COMMANDS_PATH}: ${file.status}`);
    const { content, sha } = await file.json();
    const list = JSON.parse(fromBase64(content)).commands;
    let id = Math.max(0, ...list.map(c => c.id));
    const t = belgrade(Date.now());
    for (const c of commands) list.push({ id: ++id, t, message: messageId, ...c });
    const kept = list.slice(-COMMANDS_KEEP);
    const text = `{\n  "commands": [\n${kept.map(c => `    ${JSON.stringify(c)}`).join(",\n")}\n  ]\n}\n`;
    const label = commands.map(c => c.do === "move" ? `move ${[c.news].flat().join(" ")} → ${c.to}` : c.do === "split" ? `split ${c.parts.join(" ")}`
      : c.do === "merge" ? `merge ${c.story} → ${c.to}`
      : c.do === "rename" ? (c.name ? `rename ${c.story} → «${c.name}»` : `rename ${c.story} — название даст модель`)
      : `unmerge ${c.story}`);
    const saved = await fetch(api, {
      method: "PUT", headers,
      body: JSON.stringify({ message: `Stories from Telegram: ${label.join(", ")}`.slice(0, 200), content: toBase64(text), sha, branch: COMMANDS_BRANCH }),
    });
    if (saved.status === 409) continue;
    if (!saved.ok) throw new Error(`GitHub не сохранил ${COMMANDS_PATH}: ${saved.status}`);
    const when = await startBuild(env) ? "Применится в сборке минуты через 3" : "Запустить сборку сразу не вышло: применится в ближайшей плановой, минут за 15–20";
    return [...label, "", `${when} — отвечу сюда, что вышло.`].join("\n");
  }
  throw new Error(`${COMMANDS_PATH} всё время меняется, попробуй ещё раз`);
}

// коммит в ветку commands сборку не запускает (build.yml ждёт только main), поэтому просим сами. Не вышло — команда уже
// записана, её применит плановая сборка
async function startBuild(env) {
  try {
    const started = await fetch(`${env.GITHUB_API || "https://api.github.com"}/repos/${REPO}/dispatches`, {
      method: "POST", headers: githubHeaders(env), body: JSON.stringify({ event_type: "commands" }),
    });
    if (!started.ok) console.log(`dispatch: ${started.status}`);
    return started.ok;
  } catch (error) {
    console.log(`dispatch: ${error.message}`);
    return false;
  }
}

export async function storyResults(request, env) {
  const { results } = await request.json();
  for (const r of (Array.isArray(results) ? results : []).slice(0, 20)) {
    const text = String(r?.text || "").slice(0, 1000);
    if (!text) continue;
    const payload = { text };
    if (Number.isInteger(r.message)) payload.reply_parameters = { message_id: r.message, allow_sending_without_reply: true };
    await telegram(env, "sendMessage", payload);
  }
  return json({ ok: true });
}
