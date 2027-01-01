"""Названия тем: по-русски, по-сербски и словом адреса (/ru/plot/<адрес>/)."""
import json
import re
import unicodedata
from datetime import datetime, timedelta

import numpy as np

from vestomat import stories
from vestomat.themes.model import STEPS
from vestomat.themes.state import ARHIV_DIR, headline_of, headline_url, is_big, page_stories

# название темы — её заголовок на страницах (headline_of). До 18.11 это было кодовое имя сюжета для редактора, данное
# один раз; у темы ситуация меняется (выборы → учредительное заседание → выбор председателя), и название — по свежим
# новостям, заново раз в NAME_EVERY, если в теме прибавилось NAME_NEW новостей. Карточка темы (stories.cards) при
# новом названии пишется заново. На раскладку не влияет, поэтому и не в отпечатке правил
NAME_PROMPT = """Ты называешь темы агрегатора новостей о Сербии. Название — заголовок темы для читателя.
Вход — JSON: stories — темы, id вида S…: name — прежнее название, если было; news — свежие и самые типичные новости темы (что произошло).
Для каждой темы верни name — по-русски, от двух до семи слов: о чём тема сейчас, по свежим новостям. Как рубрика: именительный падеж, без глагола в личной форме («Учредительное заседание Скупщины Сербии», «Крах «Алта банка»», «Травмы детей на эскалаторе в ТЦ «Галерия»»). Только слова, которые правда говорят по-русски. Отглагольное существительное — лишь привычное («задержание», «избиение», «поджог», «отставка»); не сочиняй таких, как «облитие», «закидывание», «подписание заявления об уходе». Если привычного слова нет, назови событие другим существительным или через участника: не «Облитие йогуртом депутатки Лидии Вукичевич», а «Нападение на депутатку Лидию Вукичевич» или «Инцидент с йогуртом у Скупщины». Название — о сути ситуации, а не об органе, который ею занимается, и не пункт официальной повестки: не «Комитет Скупщины по административно-бюджетным вопросам», а «Штрафы Бакичу и Вучичу за реплики в Скупщине»; не «Назначения и освобождения функционеров в Скупщине», а «Возможное смещение управляющей НБС Йоргованки Табакович». Если слово в названии можно отнести к другой текущей ситуации, уточни: не «Проверка частных самолётов после выборов», а «Проверка частных самолётов в день парламентских выборов». Если прежнее название нарушает эти правила — исправь его. Ситуация целиком, а не один её эпизод и не одно заявление. Если прежнее название ещё верно — верни его как есть. Без оценок, без кавычек вокруг и без точки в конце.
У большой темы есть event — её ситуация — и whole — самые типичные её новости за всё время. Её название — про всю ситуацию по event и whole: о ней пишут несколько дней, и под названием читатель видит все её новости. Свежие news — только чтобы заметить, что ситуация перешла в следующий этап; последний эпизод, спор или заявление — не название большой темы (не «Жалоба СНС на захват постов в Скупщине», а «Учредительное заседание Скупщины Сербии»). Но если свежие news — о таком же событии с другими участниками (в отставку ушёл ещё один депутат), то event — лишь первое из них, и название — про все вместе: не «Отставка депутата Деяна Бодироги», а «Отставки депутатов «Студенческого списка»». Так и с выборами: если в теме несколько кандидатов или партий одних выборов, название — про сами выборы, а не про самого заметного кандидата: не «Президентская кампания Радомира Саичича», а «Президентские выборы в Сербии»."""
NAME_SCHEMA = {
    "type": "object",
    "properties": {
        "names": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "name": {"type": "string"}},
                "required": ["id", "name"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["names"],
    "additionalProperties": False,
}
NAME_BATCH = 30
NAME_EVERY = timedelta(hours=4)
NAME_NEW = 5
NAME_RECENT = timedelta(hours=24)  # свежие новости темы — за столько до её последней
NAME_SHOWN = 8  # сколько новостей темы видит модель: самые типичные из свежих
NAME_MAX = 80
# большая тема — по всей ситуации: 22.11 s9278 (1999 новостей за неделю учредительного заседания Скупщины) называлась
# «Жалоба СНС на захват постов в Скупщине» — по последним суткам, а с новым названием и карточку переписывали по ним
# с stories.BIG новостей тема большая; самые типичные — из stories.WHOLE_POOL её новостей, равномерно за всё время


def name_spun(state: dict, spun: list[tuple[str, str]]) -> None:
    """Выделенному сюжету — имя события, которое дала модель; исходный назовём заново: его имя могло быть и про
    выделенное событие («Adriatic нефтепровод акцизы»)."""
    for sid, name in spun:
        state.setdefault("names", {})[sid] = name
        state.setdefault("named_at", {})[sid] = len(state["stories"][sid]["urls"])
        state["named_at"][state["spun"][sid]] = 0


def name_stories(state: dict, vectors: dict, ask, now: str) -> int:
    """Названия видимым темам (Haiku, пачками): тем, у кого названия ещё нет, и тем, в которых с прошлого названия
    прошло NAME_EVERY и прибавилось NAME_NEW новостей. Новое название — новая карточка (её напишет stories.cards в
    следующей сборке). Возвращает, скольких спросили."""
    names = state.setdefault("names", {})
    named_at = state.setdefault("named_at", {})  # тема → сколько в ней было новостей, когда её назвали
    named_t = state.setdefault("named_t", {})  # тема → когда её назвали
    due = (datetime.fromisoformat(now) - NAME_EVERY).isoformat()
    pinned = state.get("pinned", {})  # названные вручную (rename с названием) — не трогаем
    todo = [sid for sid, story in state["stories"].items() if stories.visible(state, sid) and sid not in pinned
            and (sid not in names or named_t.get(sid, "") <= due and len(story["urls"]) >= named_at.get(sid, 0) + NAME_NEW)]
    for start in range(0, len(todo), NAME_BATCH):
        chunk = todo[start:start + NAME_BATCH]
        content = json.dumps({"stories": [{"id": f"S{n}"} | ({"name": names[sid]} if sid in names else {})
                                          | (big_theme(state, vectors, sid) if is_big(state, sid) else {})
                                          | {"news": recent_news(state, vectors, sid)} for n, sid in enumerate(chunk)]},
                             ensure_ascii=False)
        answer, _ = ask(NAME_PROMPT, content, NAME_SCHEMA)
        for named in answer["names"]:
            n = named["id"][1:]
            if n.isdigit() and int(n) < len(chunk) and named["name"].strip():
                name, sid = stories.clean_name(named["name"]), chunk[int(n)]
                name = name if len(name) <= NAME_MAX else name[:NAME_MAX].rsplit(" ", 1)[0]  # по словам
                if sid in names and names[sid] != name and not is_big(state, sid):
                    # ситуация сменилась — и карточка заново. У большой — нет: карточку пишут по последним новостям,
                    # а она про всю тему, и название большой темы берётся из неё
                    state.get("cards", {}).pop(sid, None)
                names[sid] = name
                named_at[sid] = len(state["stories"][sid]["urls"])
                named_t[sid] = now
    return len(todo)


def big_theme(state: dict, vectors: dict, sid: str) -> dict:
    """Что модель видит о большой теме целиком: event — карточка, whole — NAME_SHOWN самых типичных новостей за всё
    время (stories.whole)."""
    return ({"event": state["cards"][sid]} if sid in state.get("cards", {}) else {}) | {
        "whole": stories.whole(state, vectors, sid, NAME_SHOWN)}


def recent_news(state: dict, vectors: dict, sid: str) -> list[str]:
    """Что модель видит о теме, когда называет её: NAME_SHOWN самых типичных из свежих (NAME_RECENT до последней)
    новостей, по времени."""
    urls = state["stories"][sid]["urls"]
    last = datetime.fromisoformat(state["items"][urls[-1]]["seen"])
    recent = [u for u in urls if u in vectors and last - datetime.fromisoformat(state["items"][u]["seen"]) <= NAME_RECENT] \
        or urls[-NAME_SHOWN:]
    if len(recent) > NAME_SHOWN:
        v = np.stack([vectors[u] for u in recent]).astype(np.float32)
        keep = set(np.argsort(-(v @ v.T).mean(axis=1))[:NAME_SHOWN])
        recent = [u for k, u in enumerate(recent) if k in keep]
    return list(dict.fromkeys(stories.text_of(state["items"][u]) for u in recent))


# заголовок сюжета на /sr/plot/ — тот же, что на /ru/plot/ (headline_of), переведённый на сербский: оригинальные заголовки
# изданий бывают кликбейтом, а русский — ровный пересказ (what). Переводится только новый текст заголовка; кэш —
# state["sr_heads"] {русский: сербский}, в нём только заголовки нынешней страницы. Haiku, около цента в день
SR_HEAD_PROMPT = """Ты переводишь заголовки сюжетов агрегатора новостей о Сербии с русского на сербский язык, латиницей.
Вход — JSON: heads — заголовки, id вида H…: ru — заголовок по-русски, orig — оригинальный заголовок новости, по которой он написан (бывает пустым, на сербском, английском или русском).
Для каждого верни text — точный перевод ru: тот же смысл и тот же нейтральный тон, без добавлений и без кликбейта. Имена людей, мест и организаций — в сербском написании латиницей; как они пишутся, смотри в orig (Vukićević, Galerija, Stara Pazova, SNS, REM). Кавычки — только «ёлочки», как в ru. Точку в конце не ставь."""
SR_HEAD_SCHEMA = {
    "type": "object",
    "properties": {
        "heads": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "text": {"type": "string"}},
                "required": ["id", "text"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["heads"],
    "additionalProperties": False,
}


def sr_head(text: str) -> str:
    """Сербское название из ответа модели: «ёлочки» → „ “. Кавычка без пары — название оборвано, вернём "": 30.12
    модель закрыла „Novi Sad прямой кавычкой, а та закончила строку JSON — «Arest direktora JGSP „Novi Sad»."""
    text = stories.clean_name(text).replace("«", "„").replace("»", "“")
    return "" if text.count("„") > sum(text.count(q) for q in "“”\"") else text


def sr_headlines(state: dict, vectors: dict, ask) -> int:
    """Перевод заголовков сюжетов страницы на сербский (SR_HEAD_PROMPT), только новых. Возвращает, сколько перевели."""
    shown, _, _ = page_stories(state, state["built"])
    heads = {}  # русский заголовок → оригинал новости, по которой он написан
    for sid in shown:
        urls = state["stories"][sid]["urls"]
        heads.setdefault(headline_of(state, vectors, urls), state["items"][headline_url(state, vectors, urls)].get("orig", ""))
    cache = {ru: sr for ru, sr in state.get("sr_heads", {}).items() if sr_head(sr)}  # оборванные — перевести заново
    todo = [ru for ru in heads if ru not in cache]
    if todo:
        content = json.dumps({"heads": [{"id": f"H{k}", "ru": ru, "orig": heads[ru]} for k, ru in enumerate(todo)]},
                             ensure_ascii=False)
        answer, _ = ask(SR_HEAD_PROMPT, content, SR_HEAD_SCHEMA)
        for h in answer["heads"]:
            k = h["id"][1:]
            if k.isdigit() and int(k) < len(todo) and (text := sr_head(h["text"])):
                cache[todo[int(k)]] = text
    state["sr_heads"] = {ru: cache[ru] for ru in heads if ru in cache}
    return len(todo)


# Адрес страницы темы — слово по смыслу названия (/ru/plot/predsednicki-izbori-27-decembra/), а не номер sNNN. Слово
# придумывает модель (SLUG_PROMPT, тот же Haiku и тот же шаг сборки, что у перевода заголовков) по сербскому названию темы
# один раз, когда у темы появилось настоящее название, и записывает в state["slugs"] — больше не меняется, даже если
# тему переименуют: адрес, которым поделились, остаётся прежним. Со старого sNNN на странице остаётся перенаправление
SLUG_PROMPT = """Ты придумываешь адреса страниц (slug) для тем агрегатора новостей о Сербии.
Вход — JSON: themes — темы, id вида T…, title — название темы по-сербски, латиницей.
Для каждой верни slug — короткий адрес по смыслу названия: 2–5 слов, только латинские буквы a–z, цифры и дефисы, всё
строчными, слова через дефис; без диакритики (č, ć → c, š → s, ž → z, đ → dj), без кавычек и знаков препинания; предлоги
и союзы опускай, если смысл не теряется. Только суть темы — кто или что и что произошло («predsednicki-izbori-27-decembra»,
«hapsenje-urednika-informera», «pozar-u-tehnomaniji»), нейтрально, без оценок и кликбейта. Не длиннее 50 символов. Дата и
число — только если они часть сути."""
SLUG_SCHEMA = {
    "type": "object",
    "properties": {
        "slugs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "slug": {"type": "string"}},
                "required": ["id", "slug"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["slugs"],
    "additionalProperties": False,
}
SLUG_MAX = 50


def clean_slug(text: str) -> str:
    """Приводит слово адреса к a–z, 0–9 и дефисам, не длиннее SLUG_MAX (по границе слова). Пусто, если вышло слишком
    коротко или похоже на номер сюжета (sNNN)."""
    text = text.lower().replace("đ", "dj")
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    words = [w for w in re.sub(r"[^a-z0-9]+", "-", text).split("-") if w]
    out = ""
    for w in words:
        if len(out) + len(w) + (1 if out else 0) > SLUG_MAX:
            break
        out = f"{out}-{w}" if out else w
    return "" if len(out) < 3 or re.fullmatch(r"s\d+", out) else out


def name_slugs(state: dict, vectors: dict, ask) -> int:
    """Слово адреса для тем страницы, у которых его ещё нет (SLUG_PROMPT). Только темы с настоящим названием и его
    сербским переводом: до того адрес — sNNN. Не ответила модель или слово негодное — берём первые слова названия
    (clean_slug). Слово уникально среди всех тем (повтор — суффикс -2, -3). Возвращает, сколько слов выдали."""
    shown, _, _ = page_stories(state, state["built"])
    slugs = state.setdefault("slugs", {})
    titles = {}
    for sid in shown:
        if sid in slugs or not state.get("names", {}).get(sid):
            continue
        title = state.get("sr_heads", {}).get(headline_of(state, vectors, state["stories"][sid]["urls"]))
        if title:
            titles[sid] = title
    if not titles:
        return 0
    todo = list(titles)
    content = json.dumps({"themes": [{"id": f"T{k}", "title": titles[sid]} for k, sid in enumerate(todo)]}, ensure_ascii=False)
    answer, _ = ask(SLUG_PROMPT, content, SLUG_SCHEMA)
    asked = {}
    for h in answer["slugs"]:
        k = h["id"][1:]
        if k.isdigit() and int(k) < len(todo):
            asked[todo[int(k)]] = clean_slug(h["slug"])
    used = set(slugs.values())
    for sid in todo:
        base = asked.get(sid) or clean_slug(" ".join(titles[sid].split()[:5])) or sid
        slug, n = base, 2
        # адрес ушедшей в архив темы не переходит к новой: ссылка на старую тему вела бы на новую
        while slug in used or (ARHIV_DIR / "t" / f"{slug}.json").exists():
            slug, n = f"{base}-{n}", n + 1
        slugs[sid] = slug
        used.add(slug)
    state["slugs"] = {sid: sl for sid, sl in slugs.items() if sid in state["stories"]}
    return len(todo)


SR_PAGED_MAX = 60  # сколько названий переводить за сборку


def sr_paged(state: dict, vectors: dict, ask) -> int:
    """Сербские названия тем из paged, у которых их нет: тема ушла из топа до архива (07.12) или её добавила склейка.
    Тот же перевод, что у заголовков страницы (SR_HEAD_PROMPT). Возвращает, сколько перевели."""
    todo = [sid for sid, p in state.get("paged", {}).items() if not sr_head(p.get("sr") or "") and sid in state["stories"]][:SR_PAGED_MAX]
    if not todo:
        return 0
    heads = []
    for sid in todo:
        p, urls = state["paged"][sid], state["stories"][sid]["urls"]
        p["ru"] = state.get("names", {}).get(sid) or p.get("ru") or headline_of(state, vectors, urls)
        heads.append({"id": f"H{len(heads)}", "ru": p["ru"], "orig": state["items"][headline_url(state, vectors, urls)].get("orig", "")})
    answer, _ = ask(SR_HEAD_PROMPT, json.dumps({"heads": heads}, ensure_ascii=False), SR_HEAD_SCHEMA)
    done = 0
    for h in answer["heads"]:
        k = h["id"][1:]
        if k.isdigit() and int(k) < len(todo) and (text := sr_head(h["text"])):
            state["paged"][todo[int(k)]]["sr"] = text
            done += 1
    return done


STEPS.update({NAME_PROMPT: "имена", SR_HEAD_PROMPT: "заголовки sr", SLUG_PROMPT: "адреса"})
