// Запись в репозиторий через API GitHub и правка glossary.json.

export const REPO = "brainydamage/serbia-news";
const GLOSSARY_PATH = "glossary.json";

export function githubHeaders(env) {
  return {
    Authorization: `Bearer ${env.GITHUB_TOKEN}`, Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "vestomat-bot", "Content-Type": "application/json",
  };
}

// glossary.json — по записи на строку, как его пишем руками; дописываем в конец, существующую — правим на месте
export async function editGlossary(env, changes) {
  if (!env.GITHUB_TOKEN) throw new Error("у worker нет секрета GITHUB_TOKEN");
  const api = `${env.GITHUB_API || "https://api.github.com"}/repos/${REPO}/contents/${GLOSSARY_PATH}`;
  const headers = githubHeaders(env);
  // если файл успели поменять между чтением и записью, GitHub ответит 409 — читаем заново
  for (let attempt = 0; attempt < 2; attempt++) {
    const file = await fetch(`${api}?ref=main`, { headers });
    if (!file.ok) throw new Error(`GitHub не отдал ${GLOSSARY_PATH}: ${file.status}`);
    const { content, sha } = await file.json();
    const names = JSON.parse(fromBase64(content)).names;
    const done = [];
    for (const change of changes) {
      const at = names.findIndex(e => e.sr.toLowerCase() === change.sr.toLowerCase());
      if (!change.ru) {
        if (at < 0) done.push(`«${change.sr}» в глоссарии нет`);
        else done.push(`− ${names.splice(at, 1)[0].sr}`);
      } else if (at < 0) {
        names.push({ sr: change.sr, ru: change.ru });
        done.push(`+ ${change.sr} → ${change.ru}`);
      } else if (names[at].ru !== change.ru) {
        done.push(`✎ ${names[at].sr} → ${change.ru} (было: ${names[at].ru})`);
        names[at] = { ...names[at], ru: change.ru };
      } else done.push(`= ${change.sr} → ${change.ru} уже есть`);
    }
    const changed = done.filter(d => /^[+−✎]/.test(d));
    if (!changed.length) return done.join("\n");
    // все поля записи, а не только sr и ru: иначе пропадёт пояснение note
    const entry = e => `{${Object.entries(e).map(([k, v]) => `${JSON.stringify(k)}: ${JSON.stringify(v)}`).join(", ")}}`;
    const text = `{\n  "names": [\n${names.map(e => `    ${entry(e)}`).join(",\n")}\n  ]\n}\n`;
    const saved = await fetch(api, {
      method: "PUT", headers,
      body: JSON.stringify({ message: `Glossary from Telegram: ${changed.join(", ")}`.slice(0, 200), content: toBase64(text), sha, branch: "main" }),
    });
    if (saved.status === 409) continue;
    if (!saved.ok) throw new Error(`GitHub не сохранил ${GLOSSARY_PATH}: ${saved.status}`);
    return [...done, "", "Новости с этими названиями переведутся заново в ближайшей сборке, минуты через 3."].join("\n");
  }
  throw new Error("glossary.json всё время меняется, попробуй ещё раз");
}

export function fromBase64(text) {
  return new TextDecoder().decode(Uint8Array.from(atob(text.replace(/\s/g, "")), c => c.charCodeAt(0)));
}

export function toBase64(text) {
  let binary = "";
  for (const byte of new TextEncoder().encode(text)) binary += String.fromCharCode(byte);
  return btoa(binary);
}
