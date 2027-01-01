"""Команды редактора из ветки commands (их пишет Telegram-бот, worker/, или tools/command.py): правка раскладки без модели."""
import json
import re
import sys

from vestomat import stories, stories_audit
from vestomat.themes.state import ARHIV_DIR, ROOT, is_big

COMMANDS_FILE = ROOT / "commands" / "stories-commands.json"  # в сборке commands/ — checkout ветки (build.yml)
COMMANDS_SHOWN = 30  # последних команд с итогом — в состоянии


def apply_commands(state: dict, vectors: dict, now: str) -> list[dict]:
    """Новые команды из stories-commands.json (id больше state["commands_done"]): правка раскладки без модели.
    Итог каждой — в result; последние COMMANDS_SHOWN — в state["commands"]. Возвращает применённые."""
    try:
        commands = json.loads(COMMANDS_FILE.read_text("utf-8"))["commands"]
    except (OSError, ValueError, KeyError):
        return []
    fresh = [c for c in commands if c["id"] > state.get("commands_done", 0)]
    by_n = {it["n"]: u for u, it in state["items"].items() if it.get("story")}
    for c in fresh:
        try:
            c["result"] = "✓ " + _apply(state, vectors, now, c, by_n)
        except (ValueError, KeyError, StopIteration) as exc:
            c["result"] = f"✗ {exc}" if str(exc) else f"✗ {type(exc).__name__}"
        state["commands_done"] = c["id"]
        print(f"Сюжеты: команда {c['id']} {c['do']}: {c['result']}", file=sys.stderr)
    state["commands"] = (state.get("commands", []) + [{**c, "applied": now} for c in fresh])[-COMMANDS_SHOWN:]
    return fresh


def theme_of(state: dict, ref: str, follow: bool = True) -> str:
    """Номер темы по ссылке или адресу (с 08.12 бот берёт их вместо sNNN: номера на сайте не видно). ref — sNNN или
    адрес темы (slug). follow — тему, влитую в другую, заменить той, в которую влили (rename, merge, move); без follow —
    её собственный номер (unmerge, split). Нет такой темы — ValueError."""
    if re.fullmatch(r"s\d+", ref):
        return ref
    sid = next((s_ for s_, sl in state.get("slugs", {}).items() if sl == ref), None) or next(
        (s_ for s_, p in state.get("paged", {}).items() if p.get("slug") == ref), None)
    record = {}
    if not sid:
        try:
            record = json.loads((ARHIV_DIR / "t" / f"{ref}.json").read_text("utf-8"))
        except (OSError, ValueError):
            raise ValueError(f"темы с адресом {ref} нет") from None
        sid = record.get("sid") or record.get("see")
        if record.get("see"):
            return theme_of(state, record["see"], follow)
        if follow and record.get("to"):
            return theme_of(state, record["to"], follow)
        if not sid:
            raise ValueError(f"тема с адресом {ref} влита в другую ({record.get('to', '?')})")
        if "news" in record:
            raise ValueError(f"тема {ref} ({sid}) уже в архиве: её больше нет в работе")
    if follow and sid not in state["stories"]:
        keep = next((it["story"] for it in state["items"].values() if it.get("part") == sid and it.get("story")), None)
        if keep:
            return keep
    return sid


def _apply(state: dict, vectors: dict, now: str, c: dict, by_n: dict) -> str:
    """Одна команда; ошибка — ValueError с текстом для ответа в Telegram. Тема — номер sNNN или адрес (theme_of)."""
    stories_ = state["stories"]
    c = dict(c)
    if c.get("story"):
        c["story"] = theme_of(state, c["story"], follow=c["do"] not in ("unmerge",))
    if c.get("to") and c["to"] != "new":
        c["to"] = theme_of(state, c["to"])
    if c.get("parts"):
        c["parts"] = [theme_of(state, p, follow=False) for p in c["parts"]]
    if c["do"] == "move":  # news — номер или список: несколько новостей — вместе в один сюжет
        # новость — номер или адрес статьи: номеров на сайте не видно, а адрес есть у каждой (так команду можно
        # написать и без бота, tools/command.py)
        numbers = c["news"] if isinstance(c["news"], list) else [c["news"]]
        known = by_n | {u: u for u, it in state["items"].items() if it.get("story")}
        missing = [n for n in numbers if n not in known]
        if missing:
            raise ValueError(f"новост{'и' if len(missing) == 1 else 'ей'} {', '.join(f'№{n}' for n in missing)} нет: "
                             f"забыт{'а' if len(missing) == 1 else 'ы'} или ещё не разложен{'а' if len(missing) == 1 else 'ы'}")
        urls = [known[n] for n in numbers]
        news = ", ".join(f"№{state['items'][u].get('n', '?')}" for u in urls)
        olds = sorted({state["items"][u]["story"] for u in urls}, key=lambda s: int(s[1:]))
        if c["to"] == "new":
            sid = stories.move(state, urls[0], None, now)
            for u in urls[1:]:
                stories.move(state, u, sid, now, part=sid)
            for old in olds:
                if old in stories_:  # новая история: склейка не вернёт её туда, откуда сняли
                    state.setdefault("apart", []).append([[sid], sorted(stories._parts(state, old))])
            return f"{news}: {', '.join(olds)} → новый сюжет {sid}"
        if c["to"] not in stories_:
            raise ValueError(f"сюжета {c['to']} нет")
        parts = []
        for u in urls:
            if state["items"][u]["story"] != c["to"]:
                part = stories._nearest_part(state, c["to"], vectors[u], vectors) if u in vectors else c["to"]
                stories.move(state, u, c["to"], now, part=part)
                parts.append(part)
        if not parts:
            return f"{news} уже в {c['to']}"
        for old in olds:
            if old != c["to"] and old in stories_:
                # склейка не вернёт новости туда, откуда их сняли, а тема, из которой ушли новости, получит название
                # заново: 30.11 s13074 (кризис «Поштанской штедионицы») назвали по попавшим в неё новостям о взломе
                # отделения, а после переноса их число только уменьшилось, и до нового названия дело бы не дошло
                state.setdefault("apart", []).append([sorted(stories._parts(state, c["to"])), sorted(stories._parts(state, old))])
                state.get("names", {}).pop(old, None)
                state.get("cards", {}).pop(old, None)
        return f"{news}: {', '.join(olds)} → {c['to']} (часть {', '.join(sorted(set(parts)))})"
    if c["do"] == "rename":  # назвать тему заново в этой же сборке, не дожидаясь NAME_EVERY и NAME_NEW
        if c["story"] not in stories_:
            raise ValueError(f"сюжета {c['story']} нет")
        if c.get("name", "").strip():
            # название вручную — закреплено: модель его больше не меняет, пока rename без названия не вернёт ей тему.
            # 07.12 s21607 (встречи Чупича с послами Катара, США и Израиля) модель дважды назвала «Встречи Чупича
            # с поверенным в делах США» — по свежим новостям, а их больше всего о США
            name = stories.clean_name(c["name"])
            if state.get("names", {}).get(c["story"]) != name and not is_big(state, c["story"]):
                state.get("cards", {}).pop(c["story"], None)
            state.setdefault("names", {})[c["story"]] = name
            state.setdefault("pinned", {})[c["story"]] = name
            state.setdefault("named_t", {})[c["story"]] = now
            state.setdefault("named_at", {})[c["story"]] = len(stories_[c["story"]]["urls"])
            return f"{c['story']} назван «{name}» и закреплён (вернуть модели — rename без названия)"
        # прежнее название модель видит и может оставить. 30.11 s16649 назвали «Отставка депутата Деяна Бодироги»
        # за час до того, как комитет принял отставки ещё троих, и следующее название было бы лишь через 4 часа
        state.get("pinned", {}).pop(c["story"], None)
        state.setdefault("named_t", {})[c["story"]] = ""
        state.setdefault("named_at", {})[c["story"]] = 0
        return f"{c['story']} будет назван заново (сейчас «{state.get('names', {}).get(c['story'], '—')}»)"
    if c["do"] == "fix":  # находка проверки дня: исправить или вернуть (tools/command.py)
        return stories_audit.apply_fix(state, c["day"], c["which"], now, vectors)
    if c["do"] == "split":
        known = {it["part"] for it in state["items"].values() if it.get("story")}
        missing = [p for p in c["parts"] if p not in known]
        if missing:
            raise ValueError(f"частей {', '.join(missing)} нет")
        olds = sorted({it["story"] for it in state["items"].values() if it.get("story") and it["part"] in c["parts"]})
        sid = stories.split(state, c["parts"], now)
        return f"{', '.join(c['parts'])}: {', '.join(olds)} → свой сюжет {sid}"
    if c["do"] == "merge":  # тема story — в тему to целиком; /unmerge story отменит
        for sid in (c["story"], c["to"]):
            if sid not in stories_:
                raise ValueError(f"сюжета {sid} нет")
        if c["story"] == c["to"]:
            raise ValueError("это один сюжет")
        size = len(stories_[c["story"]]["urls"])
        stories.join(state, c["to"], c["story"], now, "склейка командой /merge", "command")
        state["merge_again"] = sorted(set(state.get("merge_again", [])) | {c["to"]})
        return f"{c['story']} ({size} новостей) влит в {c['to']}: теперь {len(stories_[c['to']]['urls'])}"
    if c["do"] == "unmerge":
        if not any(m["gone"] == c["story"] for m in state.get("merges", [])):
            raise ValueError(f"склейки {c['story']} в журнале нет")
        sid = stories.unmerge(state, c["story"], now)
        return f"склейка {c['story']} отменена: снова сюжет {sid}"
    raise ValueError(f"не знаю команду {c['do']}")
