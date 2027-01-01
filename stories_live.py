"""Темы (сюжеты) в живой сборке: build.py зовёт safe_run, новости архива раскладываются по сюжетам (stories.py).

Что получается: страницы тем для читателей — site/sr/plot/ и site/ru/plot/, site/themes.json — вид «Темы» на главной,
архив ушедших тем (папка arhiv/, ветка arhiv) и служебная страница site/plot/ (vestomat.rs/plot/, не индексируется) —
как разложились новости и сколько это стоило. Отсюда же зовутся сводка дня (daily.py) и срочное (live.py).

Состояние — cache/stories.json, векторы новостей живых сюжетов — cache/story-vectors.npz; оба в кэше GitHub Actions
вместе с архивом. Расход по дням копится в состоянии и виден на странице.

Страница — только новости с START, и вся она — по одним правилам: правила раскладки и склейки (константы stories.py)
изменились — сборка выбрасывает раскладку и раскладывает заново все новости с START (последние stories.LIVE часов),
по сборкам, в которых они появились, как будто новые правила были с самого начала. Так же — если пропал кэш.

Править раскладку руками — командами Telegram-боту (worker/): он дописывает их в stories-commands.json, коммит
запускает сборку, сборка применяет новые команды (apply_commands) и отвечает в Telegram, что вышло:
    /move 1234 s471   — новость №1234 в сюжет s471 (new — в новый сюжет); несколько номеров — вместе:
                        /move 1234 1240 1302 new
    /split s191 s298  — части s191 и s298 в отдельный сюжет
    /unmerge s102     — отменить склейку: части, которые принёс s102, снова сюжет s102

    .venv/bin/python stories_live.py [архив.json]   — локально: сборка сюжетов на архиве (по умолчанию
                                                      cache/archive.json) и страница site/plot/
"""
import hashlib
import html
import json
import os
import re
import sys
import time
import traceback
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

import budget
import daily
import live
import stories
import stories_audit
import theme_card
import translate

ROOT = Path(__file__).parent
STATE_FILE = ROOT / "cache" / "stories.json"
VECTORS_FILE = ROOT / "cache" / "story-vectors.npz"
PAGE_DIR = ROOT / "site" / "plot"
COMMANDS_FILE = ROOT / "stories-commands.json"
ORIG_FILE = ROOT / "stories-orig.json"  # оригинальные заголовки старых новостей, разовый перенос
COMMANDS_SHOWN = 30  # последних команд с итогом — на странице
# начало новой страницы: 12.11 17:05 по Белграду — с этой сборки у новостей части, история переносов и номера для бота
START = "2026-11-12T16:05:00+00:00"
# новость без перевода ждёт одну сборку (перевод мог опоздать), потом идёт по оригинальному заголовку
WAIT_TRANSLATION = timedelta(minutes=20)
# новость, опубликованная раньше, чем мы её увидели, на столько, в темы не идёт: это расследования и длинные тексты,
# которые издание отдаёт в RSS с опозданием (BIRN, KRIK, DW). 22.11 DW от 5.11 о делах против СНС попала в тему
# учредительного заседания Скупщины и та на странице «началась 5 ноября». В ленте сайта такие новости остаются
LATE = timedelta(days=3)
# константы stories.py, которые не меняют раскладку, — не в отпечатке: их правка не раскладывает всё заново
NOT_RULES = {"LINES_STEP", "MERGE_EVERY", "MERGE_AGAIN_EVERY"}
# прежние отпечатки, при которых раскладку не пересобираем — новые правила действуют на следующие новости:
# 93f151fd03 — до 13.11, когда перепроверку больших сюжетов перевели с роста в 1.5 раза на LINES_STEP;
# dfadd2988f — до 13.11, когда склейка стала называть общее событие пары (event);
# 9e34e14300 — до 14.11, когда склейку перевели с раза в час на раз в два часа (MERGE_EVERY ушло из отпечатка);
# a0cbf341ea — до 15.11, когда повод сюжета с карточкой в склейке стал самой карточкой (пересборка с карточками стоила $6);
# 74b3c97a3d — до 16.11, когда копии пошли за оригиналом без модели, перепроверка и склейка стали выбирать тип связи
# (LINKS) вместо «да / нет», а сильная модель — работать только на SHOW_TOP сюжетов страницы
# 37beed8aa5 — до 16.11, когда горячесть стала таять за 12 часов, а не за 6, и зарубежным сюжетам — вчетверо меньше
# 842ae523cb — до 16.11, когда Косово и сербские организации и СМИ стали связью с Сербией (SERBIA_MARKS)
# a4183da04a — до 17.11, когда Sonnet стал перепроверять только join ниже RECHECK_SONNET_MAX, а склейку — только пары,
# которые Haiku не назвал несвязанными (MERGE_FILTER_DROP)
# ebdeb2625d — до 18.11, когда склейка стала называть development / consequence / reaction только при прямой причине
# или том же деле (MERGE_PROMPT): уже склеенное остаётся, новое правило — для следующих пар;
# a965920995 — до 18.11, когда из контрпримеров убран арест владельца банка: по RULES это то же дело, что его крах
# f4bbf5a47d — до 23.11, когда в RULES цепочку этапов остановили на новом процессе: формирование правительства — не этап
# учредительного заседания. 19–20.11 склейка 4 раза влила его в s9278 как «развитие», ровно по прежнему правилу;
# проверка тем 22.11 вынесла 35 новостей. Уже разложенное остаётся, новое правило — для следующих новостей
# 2d392b8fc8 — до 24.11, когда склейка стала видеть название темы, а у большой темы вместо застывшей первой карточки —
# самые типичные новости за всё время (stories.merge_requests). Раскладка новостей не меняется
# 3be278d4b3 — до 25.11, когда то же увидела раскладка (stories._decide): разложенное остаётся, новое — для свежих новостей
# 76151dc3dc — до 29.11, когда в RULES эпизодом заседания стало только то, что о его повестке (сказанное с трибуны или
# в эфире о другом — тема своего предмета; так же development в LINKS), одноимённые объекты — разными темами,
# а перепроверка узнала name и whole большой темы (по совету проверки за неделю: Вучич о другом — в «Учредительном
# заседании», «Алта банка» в Битоле — в сербской). Разложенное остаётся, новое — для свежих новостей
# 894349fa64 — до 07.12, когда одни выборы стали одной темой от назначения до итогов: кандидатуры разных людей —
# эпизоды тех же выборов, а не однотипные случаи (repeat). Склейка (Haiku) называла так каждую пару, и президентские
# выборы 27.12 лежали в 14 темах: «Участие СНС», «Кандидатура Дачича», «Выдвижение Зораны Михайлович», «Выдвижение
# кандидатов», голосование за границей и т. д. Их собрали командами merge, разложенное остаётся
# 0603207000 — до 07.12, когда правила тем свели в одно короткое определение, раскладка перестала заводить новую тему
# «при сомнении» и пошла на medium, а перепроверка — только на слабые join. Разложенное остаётся
# 24d509c44a — до 07.12, когда склейка перестала держаться за «если сомневаешься — topic» и пошла на high (ASK_AGAIN)
# 9426187dff — до 12.12, когда в MERGE_PROMPT появилось «связь через один эпизод — не склейка» (взрыв в Бариче
# влился в президентские выборы). Склеенное остаётся, правило — для следующих пар
# 793a5deab7 — до 12.12, когда склейка перестала вливать большую тему в втрое меньшую по consequence / reaction
# (CAUSE_RATIO): Haiku не удержал правило промпта и влил взрыв в Бариче в маркет в Лознице и съезд СНС
# 3a9408b3f0 — до 14.12, когда в RULES появилось «сводки скорой или полиции за разные ночи — разные темы»: сводка о двух
# ДТП ночью 14.12 вошла в тему пожара на Новом Белграде 13.12 через обзоры «бурная ночь для скорой» (s24454, команда 272)
# fc5f70bd5b — до 14.12, когда раскладка и склейка стали сравнивать с темой и все её новости за STORY_HOURS, а не только
# 30 последних: интервью директора «Прва искра» открыло тему s24766 рядом со взрывом в Бариче
# 35fe8f4695 — до 01.01, когда перепроверка стала видеть подводку (lead): два дела о семерых полицейских сошлись в одной теме
SAME_RULES = {"93f151fd03", "dfadd2988f", "9e34e14300", "a0cbf341ea", "74b3c97a3d", "37beed8aa5", "842ae523cb",
              "a4183da04a", "ebdeb2625d", "a965920995", "f4bbf5a47d", "2d392b8fc8",
              "3be278d4b3", "76151dc3dc", "894349fa64", "0603207000",
              "24d509c44a", "afc40f3993", "9426187dff", "793a5deab7",
              "3a9408b3f0", "fc5f70bd5b", "35fe8f4695"}
# прежние отпечатки, после которых склейка забывает, какие пары признала разными (state["checked"]): с 07.12 (24d509c44a)
# склейка не держится за «если сомневаешься — topic», а прежние «нет» — по старому правилу
ASK_AGAIN = {"24d509c44a"}
# сюжет, который не обновлялся дольше, убираем из состояния вместе с его новостями: архив их уже забыл
# (ARCHIVE_DAYS в build.py — 4 дня), так что заново раскладывать их не придётся
FORGET = timedelta(days=5)
SPENT_DAYS = 14
PAGE_WINDOW = timedelta(hours=24)  # на странице — видимые сюжеты, обновлявшиеся за это время (не больше stories.SHOW_TOP)
# порядок сюжетов — по горячести (stories.heat): новый поворот, о котором пишут многие, поднимает сюжет
# заголовок сюжета — из его новостей за столько часов до последней: самая типичная за всё время 13.11 держала
# анонс «пройдут консультации», когда они давно прошли
HEADLINE_RECENT = timedelta(hours=6)
# склейка, деление больших сюжетов и проверка дня — пакетами (Message Batches API): вдвое дешевле, ответ — обычно
# за минуты, самое позднее за сутки. Пакет отправляет одна сборка, ответы применяет первая сборка после того, как они
# пришли; пока пакет у модели, нового того же вида не шлём. Раскладка заново — сразу: она идёт по сборкам подряд,
# и каждой нужны склейки предыдущей
BATCH_DISCOUNT = 0.5
BATCH_OUT = 3000  # токенов ответа на запрос пакета — для оценки до отправки
BATCH_KINDS = {"merge": "склейка", "lines": "деление", "audit": "проверка дня", "recheck": "перепроверка"}
FIRST_HOURS = timedelta(hours=12)  # состояние пропало: без разрешения на раскладку заново темы — с новостей за столько
BATCH_GIVE_UP = timedelta(days=2)  # пакет, который столько не удаётся проверить, забываем: модель держит его сутки
PROGRESS_FROM = 200  # с стольких новостей за сборку (раскладка заново) — прогресс в лог
LOCAL_TZ = ZoneInfo("Europe/Belgrade")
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


def load_state() -> tuple[dict, dict]:
    try:
        state = json.loads(STATE_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return stories.new_state(), {}
    try:
        z = np.load(VECTORS_FILE)
        vectors = dict(zip(json.loads(str(z["urls"])), z["vectors"].astype(np.float32)))
    except (OSError, ValueError, KeyError):
        vectors = {}
    return state, vectors


def save_state(state: dict, vectors: dict) -> None:
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False), "utf-8")
    urls = list(vectors)
    np.savez(VECTORS_FILE, urls=np.array(json.dumps(urls)),
             vectors=np.stack([vectors[u] for u in urls]).astype(np.float16) if urls else np.zeros((0, 0), np.float16))


def known_sources() -> set[str]:
    """Издания из sources.json — по имени, как в новостях."""
    return {src["name"] for s in json.loads(SOURCES_FILE.read_text("utf-8"))["sections"] for src in s.get("sources", [])}


def late(published: str | None, seen: str) -> bool:
    """Опубликована больше чем за LATE до того, как мы её увидели."""
    try:
        return bool(published) and datetime.fromisoformat(seen) - datetime.fromisoformat(published) > LATE
    except (ValueError, TypeError):  # нет даты или она без часового пояса
        return False


def drop_items(state: dict, vectors: dict, gone: list[str]) -> int:
    """Новости — вон из сюжетов и из памяти вместе с векторами, а сюжеты, в которых ничего не осталось, — тоже (имена,
    карточки и прочее за ними подчистит forget_old). Возвращает, сколько убрано."""
    for u in gone:
        it = state["items"].pop(u)
        vectors.pop(u, None)
        story = state["stories"].get(it["story"]) if it["story"] else None
        if story and u in story["urls"]:
            story["urls"].remove(u)
    for sid in [sid for sid, story in state["stories"].items() if not story["urls"]]:
        del state["stories"][sid]
    return len(gone)


def drop_gone_sources(state: dict, vectors: dict, known: set[str]) -> int:
    """Новости изданий, которых больше нет в sources.json, — вон из сюжетов. Иначе убранное издание (18.11 — Google
    News EN и RU, мелкие сайты со всего мира) ещё дни сидело бы в растущих сюжетах и в счёте изданий. Архив помнит их
    ARCHIVE_DAYS — новые новости таких изданий в сюжеты не берём (run)."""
    return drop_items(state, vectors, [u for u, it in state["items"].items() if it["source"] not in known])


def drop_late(state: dict, vectors: dict) -> int:
    """Поздние новости (LATE), разложенные до 22.11, — вон из тем; новые такие в темы не берём (run)."""
    return drop_items(state, vectors, [u for u, it in state["items"].items() if late(it.get("published"), it["seen"])])


def forget_old(state: dict, vectors: dict, now: str) -> None:
    """Убирает давно не обновлявшиеся сюжеты вместе с векторами их новостей."""
    cutoff = (datetime.fromisoformat(now) - FORGET).isoformat()
    for sid in [s for s, story in state["stories"].items() if story["updated"] < cutoff]:
        for u in state["stories"].pop(sid)["urls"]:
            state["items"].pop(u, None)
    # новости без сюжета (до 12.11 так оставались «непонятные», unclear): забываем по времени
    state["items"] = {u: it for u, it in state["items"].items() if it["story"] or it["seen"] >= cutoff}
    if "audited_news" in state:  # отмеченные вечерней проверкой — пока новость помним
        known = {it["n"] for it in state["items"].values()}
        state["audited_news"] = [n for n in state["audited_news"] if n in known]
    state["checked"] = {k: v for k, v in state.get("checked", {}).items()
                        if all(s in state["stories"] for s in k.split("|"))}
    state["checked_names"] = {k: v for k, v in state.get("checked_names", {}).items()
                              if all(s in state["stories"] for s in k.split("|"))}
    state.pop("merged", None)  # кто в кого склеился — только для разбора прогонов; журнал склеек — merges
    # до 13.11 у имени срезалась и закрывающая кавычка названия внутри: «Разрешение на «Югославию»
    state["names"] = {sid: name + "»" * (name.count("«") - name.count("»"))
                      for sid, name in state.get("names", {}).items() if sid in state["stories"]}
    state["named_at"] = {sid: n for sid, n in state.get("named_at", {}).items() if sid in state["stories"]}
    state["named_t"] = {sid: t for sid, t in state.get("named_t", {}).items() if sid in state["stories"]}
    state["pinned"] = {sid: n for sid, n in state.get("pinned", {}).items() if sid in state["stories"]}
    state["episodes"] = {sid: ep for sid, ep in state.get("episodes", {}).items() if sid in state["stories"]}
    state.pop("names_whole", None)  # прежняя разовая чистка обрезанных имён; теперь имена обновляются, когда сюжет вырос
    state["lines"] = {sid: v for sid, v in state.get("lines", {}).items() if sid in state["stories"]}
    state["spun"] = {sid: p for sid, p in state.get("spun", {}).items() if sid in state["stories"]}
    # события, выделенные из одного сюжета до 13.11, склейка могла соединить друг с другом — теперь не соединит
    for a, parent in state["spun"].items():
        for b, other in state["spun"].items():
            if a < b and parent == other and not stories._apart(state, a, b):
                state.setdefault("apart", []).append([sorted(stories._parts(state, a)), sorted(stories._parts(state, b))])
    # журнал склеек и ручные разделения — пока живы их части
    parts = {it["part"] for it in state["items"].values()}
    state["merges"] = [m for m in state.get("merges", []) if parts & set(m["parts"])]
    state["apart"] = [pair for pair in state.get("apart", []) if parts & set(pair[0]) and parts & set(pair[1])]
    # карточка склеенного сюжета живёт, пока жива его часть: unmerge вернёт сюжет с ней
    state["cards"] = {sid: c for sid, c in state.get("cards", {}).items() if sid in state["stories"] or sid in parts}
    state["serbia"] = {sid: c for sid, c in state.get("serbia", {}).items() if sid in state["cards"]}
    state["routine"] = {sid: c for sid, c in state.get("routine", {}).items() if sid in state["cards"]}
    for u in set(vectors) - set(state["items"]):
        del vectors[u]


def apply_commands(state: dict, vectors: dict, now: str) -> list[dict]:
    """Новые команды из stories-commands.json (id больше state["commands_done"]): правка раскладки без модели.
    Итог каждой — в result; последние COMMANDS_SHOWN — в state["commands"] для страницы. Возвращает применённые."""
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
        # написать в stories-commands.json и без бота)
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
    if c["do"] == "fix":  # кнопка отчёта проверки дня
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


def make_client():
    import anthropic

    return anthropic.Anthropic(max_retries=translate.API_RETRIES)


def step_of(system: str) -> str:
    """Шаг сборки по системному промпту запроса — для расхода по шагам."""
    return {stories.SYSTEM_PROMPT: "раскладка", stories.RECHECK_PROMPT: "перепроверка", stories.MERGE_PROMPT: "склейка",
            stories.LINES_PROMPT: "деление", NAME_PROMPT: "имена", stories.CARD_PROMPT: "карточки",
            stories_audit.AUDIT_PROMPT: "аудит", stories_audit.PARTS_PROMPT: "аудит", stories_audit.PLACE_PROMPT: "аудит",
            stories_audit.ADVICE_PROMPT: "аудит", stories_audit.VERIFY_PROMPT: "аудит", stories_audit.DUPS_PROMPT: "аудит", SR_HEAD_PROMPT: "заголовки sr", SLUG_PROMPT: "адреса", EPISODE_PROMPT: "эпизоды", EPISODE_MORE_PROMPT: "эпизоды", EPISODE_ASSIGN_PROMPT: "эпизоды",
            SUMMARY_PROMPT: "итоги"}.get(system, "другое")


# Предохранитель расходов (08.12): 07.12 после выкатки новых эпизодов порог пересборки срабатывал сразу, и эпизоды
# делились бы заново каждую сборку, по $0.13 каждые 15 минут, пока кто-нибудь не заметит. Пределы шагов и дня — в budget.py
# (с 22.12, вместе с переводом): шаг выше своего предела до полуночи по UTC не спрашивает модель, остальные работают.
# Мелкий шаг (SPEND_SMALL) при этом бросает SpendStop: его вызовы обёрнуты, сайт живёт дальше со старыми эпизодами, без
# итогов и т. п. О каждом пределе — одно сообщение в чат бота за день
SPEND_SMALL = {"эпизоды", "итоги", "заголовки sr", "адреса", "имена"}
SPEND_ALERTS: list[str] = []  # сообщения этой сборки — уходят в чат после сохранения состояния (run)


class SpendStop(RuntimeError):
    """Шаг остановлен предохранителем расходов до полуночи."""


def spender(state: dict, day: str):
    """spend(шаг, usage): расход запроса — в state["spent"][день] и по шагам — в state["spent"][день]["steps"].
    spend.allowed(шаг) — можно ли шагу спрашивать модель (предохранитель); spend.rebuilding = True — раскладка заново,
    предохранитель молчит."""
    import threading

    spent = state.setdefault("spent", {})
    told = state.setdefault("spend_alerts", {})
    state["spend_alerts"] = told = {d: v for d, v in told.items() if d >= day} | {day: told.get(day, [])}
    lock = threading.Lock()  # эпизоды спрашивают модель из нескольких потоков (assign_episodes)

    def tell(key: str, text: str) -> None:
        if key not in told[day]:
            told[day].append(key)
            SPEND_ALERTS.append(text)
            print(f"Сюжеты: {text}", file=sys.stderr)

    def allowed(step: str, need: float = 0.0) -> bool:
        if spend.rebuilding or step in spend.finishing:
            return True
        return budget.allowed(step, need)

    def spend(step: str, usage: dict) -> None:
        with lock:
            _spend(step, usage)

    def _spend(step: str, usage: dict) -> None:
        total = spent.setdefault(day, {"calls": 0, "in": 0, "out": 0, "usd": 0.0})
        total["calls"] += 1
        for k in ("in", "out", "usd", "read"):  # read — часть входа из кэша
            total[k] = round(total.get(k, 0) + usage[k], 6)
        name, step = step, total.setdefault("steps", {}).setdefault(step, {"calls": 0, "usd": 0.0})
        step["calls"] += 1
        step["usd"] = round(step["usd"] + usage["usd"], 6)
        budget.add(name, usage["usd"], rebuild=spend.rebuilding)
        if spend.rebuilding:
            return
        if budget.spent(name) >= (limit := budget.LIMITS.get(name, budget.LIMIT)):
            tell(f"{name} {budget.today()}", f"⚠️ Расход: шаг «{name}» за сутки ${budget.spent(name):.2f} — предел ${limit:.2f}, в 2–3 раза "
                                             "выше обычного. Похоже на сбой. Остальные шаги работают.")
        day_budget()

    def day_budget() -> None:
        """Сообщения о бюджете дня (вместе с переводом)."""
        now = budget.total()
        steps = by_steps(spent.get(day, {}))
        if budget.spent("перевод") >= budget.LIMITS["перевод"]:  # перевод идёт до тем и сам сообщить не может
            tell(f"перевод {budget.today()}", f"⚠️ Расход: перевод за сутки ${budget.spent('перевод'):.2f} — вдвое выше обычного. Похоже на сбой. "
                                              "До полуночи по UTC новые новости выходят без перевода, темы работают.")
        if now >= budget.ceiling(""):  # о второстепенном (budget.EXTRAS) не пишем: ждёт до полуночи, делать ничего не надо
            tell(f"потолок {budget.today()}", f"⛔ Расход за сутки ${now:.2f} — потолок ${budget.hard():.2f}. До полуночи по UTC перевод, темы и "
                                              f"срочное ждут. Похоже на сбой. Темы: {steps}")

    def left(step: str) -> float:
        """Сколько шагу ещё можно потратить сегодня: до его предела и до потолка дня."""
        if spend.rebuilding:
            return float("inf")
        return budget.left(step)

    # finishing — шаги, которые доводят начатое до конца: предохранитель их не обрывает (эпизоды заново: оборванная
    # пересборка не сохраняется, и деньги за неё пропали бы зря). Начинают такое, только если влезает в left
    spend.allowed, spend.rebuilding, spend.left, spend.finishing = allowed, False, left, set()
    spend.day_budget, spend.tell = day_budget, tell
    return spend


def ask_with_spending(client, spend):
    """ask для stories.update и stories.merge: запрос к модели сразу, расход — spend."""

    def ask(system: str, content: str, schema: dict, effort: str = stories.EFFORT,
            model: str = stories.MODEL, price: tuple[float, float] | None = None) -> tuple[dict, dict]:
        # останавливаем только мелкие шаги: их вызовы обёрнуты и переживут остановку. Основные шаги внутри раскладки
        # и склейки (перепроверка, фильтр склейки, карточки) спрашивают модель без обёртки — их держит send и потолок дня
        if (step := step_of(system)) in SPEND_SMALL and not spend.allowed(step):
            raise SpendStop(f"шаг «{step}» остановлен предохранителем расходов до полуночи")
        answer, usage = stories.ask_model(client, system, content, schema, effort, model, price)
        spend(step, usage)
        return answer, usage

    ask.allowed, ask.spend = spend.allowed, spend
    return ask


def batch_usd(calls: list[tuple]) -> float:
    """Во сколько обойдётся пакет, примерно: знаки запроса — в токены (кириллица — ≈2.3 знака), ответ — BATCH_OUT токенов."""
    return sum(((len(c[0]) + len(c[1])) / 2.3 * price[0] + BATCH_OUT * price[1]) / 1e6 * BATCH_DISCOUNT
               for c in calls for price in [c[5] or stories.PRICES[c[4]]])


def send(client, state: dict, kind: str, calls: list[tuple], sent: dict, now: str, ask) -> tuple[dict, float] | None:
    """Запросы calls — [(system, content, schema, effort, model, price)] — пакетом вида kind (BATCH_KINDS); sent —
    что понадобится, чтобы применить ответы. Ушли пакетом — None: ответы соберёт collect. Пакет не ушёл или
    спрашивать нечего — ответы сразу: ({номер запроса: ответ}, во что обошлись)."""
    need = batch_usd(calls)
    if calls and not all(getattr(ask, "allowed", lambda *_: True)(step_of(c[0]), need) for c in calls):
        print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}» не отправлен — предохранитель расходов", file=sys.stderr)
        return None
    if calls:
        try:
            batch = client.messages.batches.create(requests=[{"custom_id": str(k), "params": stories.request(*call[:5])}
                                                             for k, call in enumerate(calls)])
            state.setdefault("batches", {})[kind] = {
                "id": batch.id, "t": now, "steps": [step_of(c[0]) for c in calls],
                "prices": [c[5] or stories.PRICES[c[4]] for c in calls], **sent}
            budget.reserve(kind, need)
            return None
        except Exception as exc:  # noqa: BLE001
            print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}» не ушёл, спрашиваем сразу — {type(exc).__name__}: {exc}"[:300],
                  file=sys.stderr)
    answers, usd = {}, 0.0
    for k, call in enumerate(calls):
        answers[k], usage = ask(*call)
        usd += usage["usd"]
    return answers, usd


def collect(client, state: dict, now: str, spend) -> dict[str, tuple[dict, dict, float]]:
    """Пакеты, на которые модель уже ответила: вид → (что отправили, ответы {номер запроса: ответ}, во что обошлись).
    Расход — со скидкой BATCH_DISCOUNT. Запрос без ответа (ошибка, обрезан) пропадает: его сюжеты попадут в следующий
    пакет того же вида, если всё ещё подходят."""
    done = {}
    for kind, sent in list(state.get("batches", {}).items()):
        try:
            if client.messages.batches.retrieve(sent["id"]).processing_status != "ended":
                continue
            results = list(client.messages.batches.results(sent["id"]))
        except Exception as exc:  # noqa: BLE001
            print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}» не проверить — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
            if datetime.fromisoformat(now) - datetime.fromisoformat(sent["t"]) > BATCH_GIVE_UP:
                del state["batches"][kind]
                budget.reserve(kind, 0)
            continue
        budget.reserve(kind, 0)
        answers, usd = {}, 0.0
        for r in results:
            k = int(r.custom_id)
            if r.result.type != "succeeded":
                continue
            try:
                answer, usage = stories.answer_of(r.result.message, sent["prices"][k])
            except (RuntimeError, ValueError) as exc:
                print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}», запрос {k} — {exc}"[:300], file=sys.stderr)
                continue
            usage = {**usage, "usd": usage["usd"] * BATCH_DISCOUNT}
            spend(sent["steps"][k], usage)
            answers[k], usd = answer, usd + usage["usd"]
        if len(answers) < len(results):
            print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}» — без ответа {len(results) - len(answers)} из {len(results)}",
                  file=sys.stderr)
        del state["batches"][kind]
        done[kind] = (sent, answers, usd)
    return done


def cancel(client, state: dict) -> None:
    """Раскладка заново: пакеты, ещё ждущие ответа, — отменить. Их ответы про сюжеты прежней раскладки, применить их
    не к чему, а запросы, до которых модель не дошла, при отмене не оплачиваются."""
    for kind, sent in state.get("batches", {}).items():
        budget.reserve(kind, 0)
        try:
            client.messages.batches.cancel(sent["id"])
            print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}» отменён — раскладываем заново", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 — уже закончился или недоступен: заплачено, ответы просто не нужны
            print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}» не отменить — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)


def merge_later(client, state: dict, now: str, vectors: dict, ask) -> int:
    """Склейка пакетом: пары — к модели, ответы применит сборка, в которую они придут. Сколько склеено сразу (пакет
    не ушёл)."""
    asked = stories.merge_todo(state, now, vectors)
    todo, haiku = stories.merge_filter(state, now, asked, vectors, ask)
    print(f"Сюжеты: склейка — пар {len(asked)}, Haiku отсеял {len(asked) - len(todo)}, Sonnet — {len(todo)}", file=sys.stderr)
    calls = [(stories.MERGE_PROMPT, c, stories.MERGE_SCHEMA, stories.MERGE_EFFORT, stories.MERGE_MODEL, None)
             for c in stories.merge_requests(state, todo, vectors)]
    sent = {"todo": todo, "haiku": haiku}
    got = send(client, state, "merge", calls, sent, now, ask)
    return 0 if got is None else apply_merge(state, now, sent, got[0])


def recheck_later(client, state: dict, now: str, ask) -> None:
    """Перепроверка пакетом: запросы, накопленные раскладкой (state["recheck_queue"]), — к модели одним пакетом,
    если прежний уже вернулся; ответы применит сборка, в которую они придут. Пакет не ушёл — ответы сразу."""
    if not state.get("recheck_queue") or "recheck" in state.get("batches", {}):
        return
    queue = state.pop("recheck_queue")
    calls = [(stories.RECHECK_PROMPT, r["content"], stories.RECHECK_SCHEMA, stories.RECHECK_EFFORT, r["model"], None)
             for r in queue]
    sent = {"news": [r["news"] for r in queue]}
    if got := send(client, state, "recheck", calls, sent, now, ask):
        apply_recheck(state, now, sent, got[0])


def apply_recheck(state: dict, now: str, sent: dict, answers: dict) -> int:
    return sum(stories.recheck_apply(state, sent["news"][k], answer, now) for k, answer in answers.items())


def apply_merge(state: dict, now: str, sent: dict, answers: dict) -> int:
    todo = [tuple(pair) for pair in sent["todo"]]
    same, asked = {}, set()
    for k, answer in answers.items():
        same |= stories.merge_answer(state, todo, answer, k)
        asked |= set(range(k * stories.MERGE_BATCH, min((k + 1) * stories.MERGE_BATCH, len(todo))))
    stories.merge_note(state, now, todo, sent.get("haiku", []), answers)
    return stories.merge_apply(state, now, todo, same, asked)


def apply_lines(state: dict, now: str, sent: dict, answers: dict) -> tuple[int, int]:
    """Ответы проверки больших сюжетов на отдельные события: (проверено, выделено событий)."""
    found = 0
    for k, answer in answers.items():
        sid = sent["sids"][k]
        if sid in state["stories"]:  # мог уйти склейкой, пока ждали ответа
            lines = stories.lines_apply(state, now, sid, answer, sent["sizes"][k])
            name_spun(state, [(line["to"], line["name"]) for line in lines])
            found += len(lines)
    return len(answers), found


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


def is_big(state: dict, sid: str) -> bool:
    return stories.is_big(state, sid)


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


def fingerprint() -> str:
    """Отпечаток правил: правила, промпты, модели и пороги stories.py (константы), LAYOUT_VERSION — для логики."""
    # множество — отсортированным: его repr меняет порядок от запуска к запуску, и каждая вторая сборка раскладывала заново
    rules = {k: repr(sorted(v) if isinstance(v, (set, frozenset)) else v) for k, v in sorted(vars(stories).items())
             if k.isupper() and k not in NOT_RULES}
    return hashlib.sha1(json.dumps(rules, ensure_ascii=False).encode()).hexdigest()[:10]


def run(archive: dict, sections: dict) -> None:
    """Одна сборка: ответы пакетов, пришедшие с прошлой сборки, — в раскладку; новые новости архива — в сюжеты,
    раз в MERGE_EVERY склейка, деление больших сюжетов топа, вечером проверка дня, потом страница. sections — {id: название}."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state, vectors = load_state()
    client = make_client()
    rebuilt = ""
    if state.get("fingerprint") in SAME_RULES:
        if state["fingerprint"] in ASK_AGAIN and state["fingerprint"] != fingerprint():
            # пары, признанные разными по прежним правилам склейки, спрашиваем заново, когда одна из тем вырастет
            state["checked"] = {}
        state["fingerprint"] = fingerprint()
    asks_rebuild = state.get("fingerprint") != fingerprint() or state.get("start") != START
    held = asks_rebuild and os.environ.get("STORIES_REBUILD") != "true"
    if held and not state.get("fingerprint"):  # состояние пропало: темы — с новостей последних часов, а не всего архива
        state |= {"start": START, "fingerprint": fingerprint(), "rebuilt": now,
                  "since": (datetime.fromisoformat(now) - FIRST_HOURS).isoformat()}
    if asks_rebuild and not held:
        rebuilt = "правила изменились" if state.get("start") == START else "новое начало" if state.get("start") else "начало"
        cancel(client, state)
        try:  # темы прежней раскладки — в архив: их адреса не должны пропасть
            archive_gone(state, vectors, ask_with_spending(client, spender(
                state, datetime.fromisoformat(now).astimezone(LOCAL_TZ).date().isoformat())), now, everything=True)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        # номера новостей и сюжетов дальше растут, а не начинаются заново: старый №1234 из Telegram не попадёт в другую
        # новость. Применённые команды заново не применяем: к новой раскладке они могут не подходить
        keep = {k: state[k] for k in ("spent", "next_n", "next_id", "commands_done", "commands") if k in state}
        state = {**stories.new_state(), **keep, "start": START, "fingerprint": fingerprint(), "rebuilt": now}
    known = known_sources()
    if gone := drop_gone_sources(state, vectors, known):
        print(f"Сюжеты: убрано {gone} новостей изданий, которых больше нет в sources.json", file=sys.stderr)
    if gone := drop_late(state, vectors):
        print(f"Сюжеты: убрано из тем {gone} поздних новостей (опубликованы раньше, чем пришли, больше чем на "
              f"{LATE.days} дня)", file=sys.stderr)
    since = max(START, (datetime.fromisoformat(now) - stories.LIVE).isoformat(), state.get("since", ""))
    wait = (datetime.fromisoformat(now) - WAIT_TRANSLATION).isoformat()
    items = [(u, a) for u, a in archive.items()
             if u not in state["items"] and a["source"] in known and stories.eligible(a) and a["seen"] >= since
             and not late(a.get("date"), a["seen"]) and (a.get("ru") or a.get("what") or a["seen"] < wait)]
    items.sort(key=lambda x: x[1]["seen"])
    print(f"Сюжеты: новых новостей {len(items)}{f' (раскладываем заново: {rebuilt})' if rebuilt else ''}", file=sys.stderr)

    # векторы всех новостей в памяти: для раскладки нужны последние новости живых сюжетов, а для страницы — все
    need = [u for u, _ in items] + [u for u in state["items"] if u not in vectors]
    texts = {u: stories.text_of(archive.get(u) or state["items"][u]) for u in need}
    if need:
        t = time.monotonic()
        for u, v in zip(need, stories.embed([texts[u] for u in need])):
            vectors[u] = v
        if len(need) >= PROGRESS_FROM:
            print(f"Сюжеты: векторы для {len(need)} новостей — {time.monotonic() - t:.0f} с", file=sys.stderr)
    done = apply_commands(state, vectors, now)

    day = datetime.fromisoformat(now).astimezone(LOCAL_TZ).date().isoformat()
    spend = spender(state, day)
    spend.rebuilding = bool(rebuilt)
    if held:
        spend.tell("раскладка заново", "⚠️ Темы просят раскладку заново (изменились правила или пропало состояние) — ≈$6, выше бюджета "
                                       "дня. Без разрешения не начинаю: новые новости идут в темы как обычно. Разрешить — запуск build "
                                       "в GitHub Actions с галочкой «Раскладка заново».")
    ask = ask_with_spending(client, spend)
    usd, merges = state.get("spent", {}).get(day, {}).get("usd", 0), len(state.get("merges", []))
    # ответы пакетов прошлых сборок — до новых новостей: склейки и выделения применяем к раскладке, которую видела модель
    arrived = collect(client, state, now, spend)
    checked = found = 0
    merged = apply_merge(state, now, *arrived["merge"][:2]) if "merge" in arrived else 0
    if "lines" in arrived:
        checked, found = apply_lines(state, now, *arrived["lines"][:2])
    if "recheck" in arrived:
        apply_recheck(state, now, *arrived["recheck"][:2])
    # по сборкам, в которых новости впервые появились (seen), как в прогонах на снимках: при старте с нуля так
    # время сюжетов настоящее, а не время этой сборки. Новость, ждавшая перевода, идёт со временем прошлой сборки
    builds = {}
    for url, item in items:
        builds.setdefault(max(item["seen"], state.get("built", "")), []).append((url, item))
    decided = laid = 0
    started, step = time.monotonic(), max(len(items) // 10, 1)  # большая раскладка — в лог примерно каждые 10%
    for seen, group in sorted(builds.items()):
        if not spend.allowed("раскладка"):  # остальные новости разложит первая сборка нового дня
            print(f"Сюжеты: бюджет дня израсходован — {len(items) - laid} новостей ждут раскладки", file=sys.stderr)
            break
        decided += stories.update(state, group, seen, vectors, ask, later=not rebuilt)["decided"]
        if stories.merge_due(state, seen, soon=not rebuilt) and "merge" not in state.get("batches", {}):
            merged += (stories.merge(state, seen, vectors, ask)["merged"] if rebuilt
                       else merge_later(client, state, seen, vectors, ask))
        laid += len(group)
        if len(items) >= PROGRESS_FROM and laid // step > (laid - len(group)) // step and laid < len(items):
            took = time.monotonic() - started
            print(f"Сюжеты: разложено {laid} из {len(items)} ({laid * 100 // len(items)}%), склеено {merged}, "
                  f"≈ ${state['spent'].get(day, {}).get('usd', 0) - usd:.2f}, прошло {took / 60:.0f} мин, "
                  f"осталось ≈ {took * (len(items) - laid) / laid / 60:.0f} мин", file=sys.stderr)
    if len(items) >= PROGRESS_FROM:
        print(f"Сюжеты: разложено всё за {(time.monotonic() - started) / 60:.0f} мин; "
              "имена и поиск отдельных событий в больших сюжетах…", file=sys.stderr)
    recheck_later(client, state, now, ask)
    try:  # имена — мелкий шаг: его может остановить предохранитель расходов, темы останутся с прежними именами
        name_stories(state, vectors, ask, now)
    except SpendStop as exc:
        print(f"Сюжеты: {exc}", file=sys.stderr)
    try:  # эпизоды больших тем — для страниц тем; не вышло — темы покажутся без них, по дням
        name_episodes(state, vectors, ask, page_stories(state, now)[0])
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        print(f"Сюжеты: эпизоды не названы — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
    # сюжеты, которые сейчас в топе, — для вечерней проверки и деления: на отдельные события проверяем только топ
    # (сюжеты за день, хоть раз бывшие в нём), остальные читатель почти не открывает
    cutoff = (datetime.fromisoformat(now) - PAGE_WINDOW).isoformat()
    if days := freeze_days(state, day):  # топ вчерашнего дня — в архив, пока note_top его не забыл
        print(f"Сюжеты: темы дня в архиве — {days} дн.", file=sys.stderr)
    stories_audit.note_top(state, day, {sid: heat(state, sid, now) for sid, s in state["stories"].items()
                                        if s["updated"] >= cutoff and stories.visible(state, sid)})
    top = set(state["top"][day])
    if rebuilt:
        lines = stories.find_lines(state, now, ask, top)
        name_spun(state, lines["spun"])
        checked, found = checked + lines["checked"], found + lines["found"]
    elif stories.LINES_ON and "lines" not in state.get("batches", {}):
        sids = stories.lines_todo(state, top)
        calls = [(stories.LINES_PROMPT, stories.lines_request(state, sid), stories.LINES_SCHEMA, stories.LINES_EFFORT,
                  stories.MERGE_MODEL, None) for sid in sids]
        sent = {"sids": sids, "sizes": [len(state["stories"][sid]["urls"]) for sid in sids]}
        if got := send(client, state, "lines", calls, sent, now, ask):
            c, f = apply_lines(state, now, sent, got[0])
            checked, found = checked + c, found + f
    # проверка топа — раз в день (stories_audit.AUDIT_HOURS), пакетом; отчёт — в сборке, в которую придут ответы.
    # Ошибка проверки не роняет сборку: не пришли ответы — отправим заново в следующей
    audit, audit_day = None, ""
    if "audit" in arrived or stories_audit.due(state, now, LOCAL_TZ):
        try:
            if "audit" in arrived:
                sent, answers, spent_usd = arrived["audit"]
                audit_day = sent["day"]
                audit = stories_audit.finish(state, sent, answers, spent_usd, ask, vectors, now)
            else:
                audit_day = stories_audit.due(state, now, LOCAL_TZ)
                calls, sent = stories_audit.prepare(state, audit_day, now, vectors)
                if got := send(client, state, "audit", calls, sent, now, ask):
                    audit = stories_audit.finish(state, sent, *got, ask, vectors, now)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            print(f"Сюжеты: проверка дня не прошла — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
    if rebuilt:  # во сколько обошлась раскладка заново — отдельно: в обычный день её нет
        today = state["spent"].setdefault(day, {"calls": 0, "in": 0, "out": 0, "usd": 0.0})
        today["rebuild"] = round(today.get("rebuild", 0) + today["usd"] - usd, 6)
    # оригиналы новостей старше архива, разложенных до 18.11, — из снимков архива (snapshot.py), один раз: файл
    # можно удалить, когда сборка их перенесла (у всех новостей в состоянии есть orig)
    backfill = json.loads(ORIG_FILE.read_text("utf-8")) if ORIG_FILE.exists() else {}
    # время публикации из RSS — для порядка новостей в сюжете. Позже, чем мы её увидели, — неверный часовой пояс у
    # издания (RTS и др.): тогда время, когда увидели
    for u, it in state["items"].items():
        if "published" not in it and u in archive:
            it["published"] = min(archive[u].get("date") or it["seen"], it["seen"])
        # оригинальный заголовок — для /sr/plot/: в it["title"] — перевод, а архив помнит новость только ARCHIVE_DAYS
        if "orig" not in it and (archive.get(u, {}).get("title") or u in backfill):
            it["orig"] = archive.get(u, {}).get("title") or backfill[u]
        # перевод могли исправить (glossary.json), а новость уже разложена: на страницах тем — нынешний, как в ленте
        if ru := ((archive.get(u) or {}).get("ru") or {}).get("title"):
            it["title"] = ru
    # что сделала эта сборка — сводкой наверху страницы
    state["last"] = {"t": now, "rebuilt": rebuilt, "news": [u for u, _ in items], "commands": [c["result"] for c in done],
                     "merges": [[m["keep"], m["gone"]] for m in state.get("merges", [])[merges:]],
                     "lines": [checked, found],
                     "usd": round(state.get("spent", {}).get(day, {}).get("usd", 0) - usd, 4)}
    try:  # до forget_old: ей нужны новости уходящих тем
        frozen, moved = archive_gone(state, vectors, ask, now)
        if frozen or moved:
            print(f"Сюжеты: в архив — {frozen} тем, перенаправлений со склеенных — {moved}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 — не вышло: темы забудутся без архива, ссылки на них — 404
        traceback.print_exc()
        print(f"Сюжеты: архив тем не записан — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
    forget_old(state, vectors, now)
    state["spent"] = {d: s for d, s in sorted(state.get("spent", {}).items())[-SPENT_DAYS:]}
    state["built"] = now
    try:
        sr_headlines(state, vectors, ask)
    except Exception as exc:  # noqa: BLE001 — без перевода /sr/plot/ покажет оригинальный заголовок
        traceback.print_exc()
        print(f"Сюжеты: заголовки по-сербски не переведены — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
    try:
        name_slugs(state, vectors, ask)
    except Exception as exc:  # noqa: BLE001 — без слова адрес темы остаётся sNNN, в следующую сборку попробуем снова
        traceback.print_exc()
        print(f"Сюжеты: адреса тем не придуманы — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
    remember_paged(state, vectors, now)
    try:
        sr_paged(state, vectors, ask)
    except Exception as exc:  # noqa: BLE001 — без перевода архив покажет русское название, попробуем в следующей сборке
        traceback.print_exc()
        print(f"Сюжеты: сербские названия архива не переведены — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
    # сводка за сутки в @vestomat_daily — вечером, раз в день (daily.py); до сохранения: отметка «отправлено» — в состоянии
    daily.post(state, vectors, now, LOCAL_TZ, spend)
    # срочное в @vestomat_live — каждую сборку, если тема резко пошла и модель сочла её срочной (live.py)
    live.post(state, vectors, now, LOCAL_TZ, spend)
    spend.day_budget()
    save_state(state, vectors)
    if SPEND_ALERTS:  # предохранитель расходов — в чат бота, после сохранения: отметка «написали» уже в состоянии
        translate.reports_api({"results": [{"text": t} for t in SPEND_ALERTS]}, "stories")
    if done:  # ответы в Telegram — после сохранения: не сохранилось — команды применятся заново в следующей сборке
        translate.reports_api({"results": [{"message": c.get("message"), "text": c["result"]} for c in done]}, "stories")
    if audit is not None:
        a = state["audits"][audit_day]
        print(f"Сюжеты: проверка дня — {a['flagged']} из {a['news']} новостей не на месте, ≈ ${a['usd']:.2f}", file=sys.stderr)
        for f in audit["found"]:
            if "done" in f:
                print(f"  исправлено: {f['kind']} «{f.get('old') or state.get('names', {}).get(f['story'], f['story'])}» → "
                      f"{f.get('name') or f.get('into') or state.get('names', {}).get(f['done']['to'], f['done']['to'])}: {f['why']}"[:300],
                      file=sys.stderr)
        messages = stories_audit.report(audit)
        for k in range(0, len(messages), stories_audit.MESSAGES):  # приёмник берёт не больше MESSAGES за раз
            translate.reports_api({"results": messages[k:k + stories_audit.MESSAGES]}, "stories")
    today = state["spent"].get(day, {})
    print(f"Сюжеты: решено {decided}, склеено {merged}, сюжетов {len(state['stories'])}, "
          f"за сегодня ≈ ${today.get('usd', 0):.3f} (входа из кэша {today.get('read', 0) * 100 // max(today.get('in', 0), 1)}%"
          f"{'; ' + by_steps(today) if today.get('steps') else ''})", file=sys.stderr)
    write_page(state, vectors, sections)
    write_sr_page(state, vectors, archive)


def by_steps(spent: dict) -> str:
    """Расход дня по шагам, дорогие первыми; пересборка — отдельно (она входит в шаги)."""
    parts = [f"{k} ${v['usd']:.2f}" for k, v in sorted(spent.get("steps", {}).items(), key=lambda kv: -kv[1]["usd"])]
    if spent.get("rebuild"):
        parts.append(f"из них раскладка заново ${spent['rebuild']:.2f}")
    return " · ".join(parts)


def count(n: int, one: str, few: str, many: str) -> str:
    """Число со словом: 1 новость, 3 новости, 5 новостей."""
    word = one if n % 10 == 1 and n % 100 != 11 else few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many
    return f"{n} {word}"


NEWS, OUTLETS = ("новость", "новости", "новостей"), ("издание", "издания", "изданий")
LINK_NAMES = {"same": "то же событие", "development": "развитие", "consequence": "последствие", "reaction": "реакция"}


def heat(state: dict, sid: str, now: str) -> float:
    return stories.heat(state, sid, now)


def typical(state: dict, vectors: dict, urls: list[str], fits) -> str | None:
    """Самая типичная из свежих новостей сюжета (HEADLINE_RECENT до последней), подходящих под fits: больше всех
    похожая на остальные такие же. Свежих нет — из всех подходящих; подходящих с вектором нет — None."""
    last = max(datetime.fromisoformat(state["items"][u]["seen"]) for u in urls)
    good = [u for u in urls if u in vectors and fits(u)]
    good = [u for u in good if last - datetime.fromisoformat(state["items"][u]["seen"]) <= HEADLINE_RECENT] or good
    if not good:
        return None
    v = np.stack([vectors[u] for u in good]).astype(np.float32)
    return good[int((v @ v.T).mean(axis=1).argmax())]


def page_stories(state: dict, now: str) -> tuple[list[str], dict[str, float], int]:
    """Сюжеты страницы и их порядок — общие для /plot/ и /sr/plot/: видимые за PAGE_WINDOW, по горячести, SHOW_TOP
    первых. (сюжеты, горячесть, сколько видимых всего)."""
    cutoff = (datetime.fromisoformat(now) - PAGE_WINDOW).isoformat()
    shown = [sid for sid, s in state["stories"].items() if s["updated"] >= cutoff and stories.visible(state, sid)]
    heats = {sid: heat(state, sid, now) for sid in shown}
    shown.sort(key=lambda sid: (heats[sid], state["stories"][sid]["updated"]), reverse=True)
    return shown[:stories.SHOW_TOP], heats, len(shown)


SHIFT_HOURS = 6  # «место за 6 ч» в списке тем на главной


def rank_shifts(state: dict, shown: list[str], now: str) -> dict[str, int | None]:
    """На сколько мест тема поднялась (+) или опустилась (−) за SHIFT_HOURS; None — тема тогда ещё не писалась или была
    за пределами топа (SHOW_TOP): места считаются только по топу, иначе выходит «▲99» с 130-го места.
    Историю не храним: горячесть пересчитывается на тот момент по новостям, вышедшим до него (как stories.heat), и
    сравниваются места среди видимых сюжетов. Состав сюжета берётся нынешний — после склеек цифра приблизительная."""
    then = datetime.fromisoformat(now) - timedelta(hours=SHIFT_HOURS)
    heats = {}
    for sid, story in state["stories"].items():
        if not stories.visible(state, sid):
            continue
        latest = {}
        for u in story["urls"]:
            it = state["items"][u]
            t = datetime.fromisoformat(it.get("published", it["seen"]))
            if t <= then:
                latest[it["source"]] = max(latest.get(it["source"], t), t)
        if not latest or max(latest.values()) < then - PAGE_WINDOW:
            continue
        weight = stories.FOREIGN_HEAT if state.get("serbia", {}).get(sid) == "foreign" else 1
        weight *= stories.ROUTINE_HEAT if state.get("routine", {}).get(sid) else 1
        heats[sid] = weight * sum(0.5 ** ((then - t) / stories.HEAT_HALF_LIFE) for t in latest.values())
    before = {sid: i for i, sid in enumerate(sorted(heats, key=lambda sid: heats[sid], reverse=True)[:stories.SHOW_TOP])}
    return {sid: (before[sid] - k if sid in before else None) for k, sid in enumerate(shown)}


def headline_url(state: dict, vectors: dict, urls: list[str]) -> str:
    """Новость, по которой назван сюжет: самая типичная из свежих с what (typical), без них — первая."""
    return typical(state, vectors, urls, lambda u: bool(state["items"][u].get("what"))) or urls[0]


def headline_of(state: dict, vectors: dict, urls: list[str]) -> str:
    """Заголовок темы — её название (name_stories). Пока названия нет — «что произошло» (what, ровный пересказ без
    кликбейта из перевода) новости headline_url, без what — её заголовок. urls — не вся тема (часть на /plot/) — тоже."""
    sid = state["items"][urls[0]]["story"]
    if len(urls) == len(state["stories"][sid]["urls"]) and (name := state.get("names", {}).get(sid)):
        return name
    it = state["items"][headline_url(state, vectors, urls)]
    return it.get("what") or it["title"]


def write_page(state: dict, vectors: dict, sections: dict, error: str = "") -> None:
    """site/plot/index.html — статичная страница: видимые сюжеты за PAGE_WINDOW, крупные сверху; у каждого видимого
    сюжета — своя страница site/plot/sX/."""
    e = html.escape
    names = state.get("names", {})
    now = state.get("built") or datetime.now(timezone.utc).isoformat(timespec="seconds")
    cutoff = (datetime.fromisoformat(now) - PAGE_WINDOW).isoformat()
    shown, heats, visible_count = page_stories(state, now)

    def sources(sid):
        return {state["items"][u]["source"] for u in state["stories"][sid]["urls"]}

    def local_time(iso: str) -> str:
        return datetime.fromisoformat(iso).astimezone(LOCAL_TZ).strftime("%d.%m %H:%M")

    def headline(urls: list[str]) -> str:
        return headline_of(state, vectors, urls)

    def closest(urls: list[str], among: list[str]) -> dict[str, tuple[float, int]]:
        """Для каждой новости urls — лучшее сходство с новостями among (кроме неё самой) и номер той новости."""
        have = [u for u in urls if u in vectors]
        other = [u for u in among if u in vectors]
        if not have or not other:
            return {}
        sims = np.stack([vectors[u] for u in have]).astype(np.float32) @ np.stack([vectors[u] for u in other]).astype(np.float32).T
        sims[np.array(have)[:, None] == np.array(other)[None, :]] = -1
        return {u: (float(sims[n].max()), int(sims[n].argmax())) for n, u in enumerate(have)}

    def sim_mark(sim: float | None) -> str:
        """Сходство цифрой: ниже RECHECK_SIM — жёлтым, ниже CANDIDATE_SIM — красным."""
        if sim is None or sim < -0.5:
            return ""
        level = "low" if sim < stories.CANDIDATE_SIM else "mid" if sim < stories.RECHECK_SIM else "ok"
        return f' · <span class="sim {level}">{sim:.3f}</span>'

    opened = {}  # (сюжет, время) → номера новостей, открывших его одной сборкой
    for it in state["items"].values():
        if it["history"][0]["story"] and it["history"][0]["why"] not in ("join", "copy"):
            opened.setdefault((it["history"][0]["story"], it["history"][0]["t"]), []).append(it["n"])

    def how(u: str, here: str = "", link=None, sim: bool = False) -> str:
        """Что случилось с новостью — словами: как попала в сюжет и куда её потом переносили. here — сюжет, в котором
        её показываем («этот сюжет»); link — как писать другой сюжет (ссылкой или текстом)."""
        it = state["items"][u]

        def where(sid: str) -> str:
            if sid == here:
                return "этот сюжет"
            return link(sid) if link else e(sid + (f' «{names[sid]}»' if sid in names else ""))

        first, *later = it["history"]
        if not first["story"]:
            text = "без сюжета: модель не поняла, о чём новость"
        elif first["why"] == "join":
            text = f'модель добавила в {where(first["story"])}' + (
                f' (сходство {first["sim"]:.3f})' if sim and first.get("sim") else "")
        elif first["why"] == "copy":
            text = f'копия №{first.get("of", "?")} — легла за ней в {where(first["story"])}' + (
                f' (сходство {first["sim"]:.3f})' if sim and first.get("sim") else "")
        else:
            others = sorted(m for m in opened.get((first["story"], first["t"]), []) if m != it["n"])
            text = (f'открыла {where(first["story"])}' + (" вместе с " + ", ".join(f"№{m}" for m in others) if others else "")
                    + {"alone": ": похожих сюжетов не было", "new": ": модель сочла событие новым",
                       "unclear": ": модель не поняла, о чём новость"}.get(first["why"], ""))
        steps = {"recheck": "перепроверка не согласилась{event} — новость ушла в {}", "merge": "её сюжет {from_} влит в {}{event}",
                 "line": "выделена отдельным событием в {}", "move": "перенесена командой /move в {}", "split": "отделена командой /split в {}",
                 "unmerge": "склейка отменена командой /unmerge — вернулась в {}"}
        for h in later:
            text += "; " + steps.get(h["why"], h["why"] + " → {}").format(
                where(h["story"]) if h["story"] else "без сюжета", from_=e(h.get("from") or "—"),
                event=(f" ({e(h['link'])}: {e(h['event'])})" if h.get("link") else f" (общее: {e(h['event'])})")
                if h.get("event") else "")
        return text

    def item_row(u: str, it: dict, extra: str) -> str:
        what = it.get("what", "")
        anchor = f' id="n{it["n"]}"' if it.get("n") is not None else ""  # ссылки из отчёта проверки тем ведут сюда
        return (f'<li{anchor}><span class="meta">№{it.get("n", "")} ·{local_time(it.get("published", it["seen"]))} · {e(it["source"])} · '
                f'{e(sections.get(it["section"], it["section"]))}{extra}</span><br>'
                f'<a href="{e(u)}" rel="noopener" target="_blank">{e(it["title"])}</a>'
                f'{f"<br><span class=what>{e(what)}</span>" if what and what != it["title"] else ""}</li>')

    children = {}  # сюжет → выделенные из него
    for child, parent in state.get("spun", {}).items():
        children.setdefault(parent, []).append(child)

    def page_link(sid: str) -> str:  # абсолютная ссылка: работает и на главной, и на странице сюжета
        text = sid + (f' «{names[sid]}»' if sid in names else "")
        return (f'<a href="/plot/{sid}/" target="_blank">{e(text)}</a>' if stories.visible(state, sid)
                else e(text)) if sid in state["stories"] else e(sid)

    def lines_note(sid: str) -> str:
        """Отдельные события, выделенные из сюжета в свои (stories.find_lines), — или что их не нашлось."""
        check = state.get("lines", {}).get(sid)
        why = {line.get("to"): line["why"] for c in state.get("lines", {}).values() for line in c["found"]}
        out = [c for c in children.get(sid, []) if c in state["stories"]]
        checked = (f'проверено {e(local_time(check["t"]))}, когда в сюжете стало {count(check["size"], *NEWS)}'
                   if check else "")
        if out:
            return ('<div class="lines">Из этого сюжета ушли в свои сюжеты (новости перенесены туда):<ul>'
                    + "".join(f'<li>→ {page_link(c)} — {count(len(state["stories"][c]["urls"]), *NEWS)}'
                              f'{" · " + e(why[c]) if c in why else ""}</li>' for c in out)
                    + f'</ul><span class="meta">{checked}</span></div>')
        if check and not check["found"]:
            return f'<p class="meta">Отдельных событий внутри не нашлось: {checked}.</p>'
        return ""

    came = {}  # часть → склейка, которой она пришла: своя склейка сюжета-части важнее той, что принесла её в составе другого
    for m in state.get("merges", []):
        for p in m["parts"]:
            if p == m["gone"] or p not in came:
                came[p] = m

    def chain(sid: str) -> list[dict]:
        """Сюжет как цепочка событий — проба двух уровней (заметка «Событие и цепочка»): событие — часть сюжета
        (stories.py: сюжет, в котором новость появилась), связь — та, что назвала склейка (журнал state["merges"]).
        Часть, пришедшая как same, — то же событие, что и то, в которое её влили. По времени первой новости;
        у события: urls, link, event (общее по словам склейки), parent — к какому событию связь, t — когда влито."""
        by_part = {}
        for u in state["stories"][sid]["urls"]:
            by_part.setdefault(state["items"][u]["part"], []).append(u)

        def first(urls: list[str]) -> str:
            return min(state["items"][u].get("published", state["items"][u]["seen"]) for u in urls)

        root = sid if sid in by_part else min(by_part, key=lambda p: first(by_part[p]))

        def parent(p: str) -> str:
            keep = came[p]["keep"] if p in came else root
            return keep if keep in by_part and keep != p else root

        def event_of(p: str) -> str:  # same — в то же событие; круг (склеили, отменили, склеили иначе) обрываем
            seen = set()
            while p != root and p not in seen and came.get(p, {}).get("link") == "same":
                seen.add(p)
                p = parent(p)
            return p

        events = {}
        for p, urls in by_part.items():
            events.setdefault(event_of(p), []).extend(urls)
        out = [{"part": p, "urls": urls, "first": first(urls), "main": p == root,
                **({"link": came[p].get("link"), "event": came[p].get("event"), "t": came[p]["t"],
                    "parent": event_of(parent(p))} if p in came and p != root else {})}
               for p, urls in events.items()]
        return sorted(out, key=lambda ev: ev["first"])

    chains = {}

    def chain_note(sid: str) -> str:
        """Цепочка событий сюжета, если их больше одного: строка на событие. Новости ниже — по-прежнему общим списком."""
        chains[sid] = events = chain(sid)
        if len(events) < 2:
            return ""
        titles = {ev["part"]: headline(ev["urls"]) for ev in events}
        root = next(ev["part"] for ev in events if ev["main"])

        def short(text: str) -> str:
            return text if len(text) <= 60 else text[:60].rsplit(" ", 1)[0] + "…"

        def row(ev: dict) -> str:
            numbers = sorted(state["items"][u]["n"] for u in ev["urls"])
            if ev["main"]:
                link = "основное событие"
            elif "t" not in ev:
                link = "новости перенесены из другого сюжета (перепроверка или команда), связь не названа"
            else:
                link = (f'{LINK_NAMES.get(ev["link"], ev["link"]) if ev["link"] else "связь не записана (склейка до 16.11)"}'
                        + (f' к «{e(short(titles[ev["parent"]]))}»' if ev["parent"] != root and ev["parent"] in titles else "")
                        + (f': {e(ev["event"])}' if ev.get("event") else "") + f' · влито {e(local_time(ev["t"]))}')
            return (f'<li>{e(local_time(ev["first"]))} · <b>{e(titles[ev["part"]])}</b><br><span class="meta">{link} · '
                    f'{count(len(ev["urls"]), *NEWS)} · {count(len({state["items"][u]["source"] for u in ev["urls"]}), *OUTLETS)}'
                    f' · {", ".join(f"№{n}" for n in numbers[:10])}{" …" if len(numbers) > 10 else ""}</span></li>')

        return ('<div class="lines">Цепочка событий — проба: события — части сюжета, связи назвала склейка. '
                f'Новости ниже — общим списком.<ul>{"".join(row(ev) for ev in events)}</ul></div>')

    def story_parts(sid: str) -> tuple[str, str, str, str]:
        """Сюжет: (заголовок, строка о нём, что можно выделить, список новостей)."""
        story = state["stories"][sid]
        urls = story["urls"]
        items = [state["items"][u] for u in urls]
        camps = Counter(sections.get(it["section"], it["section"]) for it in items)
        near = closest(urls, urls)

        def nearby(u: str) -> str:  # самая похожая новость этого же сюжета
            if u not in near:
                return ""
            sim, k = near[u]
            return f' · ближе всего к №{state["items"][urls[k]]["n"]}{sim_mark(sim)}'

        def rows(part_urls: list[str]) -> str:  # свежие сверху, по времени публикации
            return "".join(item_row(u, state["items"][u], f' · {how(u, sid)}{nearby(u)}')
                           for u in sorted(part_urls, key=lambda u: (state["items"][u].get("published", state["items"][u]["seen"]),
                                                                     state["items"][u]["n"]), reverse=True))

        # новости по частям (stories.py) не делим: 12.11 части делили сюжеты случайно, по тому, где новость оказалась
        # первой. Части со связями склейки — отдельной строкой над списком (chain_note), список общий
        body = rows(urls)
        about = (f'{f"горячесть {heats[sid]:.1f} · " if sid in heats else ""}'
                 f'{count(len(urls), *NEWS)} · {count(len(sources(sid)), *OUTLETS)} · '
                 f'{e(", ".join(f"{c} {n}" for c, n in camps.most_common()))} · '
                 f'{local_time(story["created"])} — {local_time(story["updated"])} · {sid}'
                 f'{f" «{e(names[sid])}»" if sid in names else ""}'
                 f'{" · выделен из " + page_link(state["spun"][sid]) if sid in state.get("spun", {}) else ""}')
        mark = {"serbia": "в Сербии", "affects": "за рубежом, касается Сербии",
                "foreign": f"за рубежом, без связи с Сербией — горячесть ×{stories.FOREIGN_HEAT}"}.get(state.get("serbia", {}).get(sid))
        if state.get("routine", {}).get(sid):
            mark = (f"{mark} · " if mark else "") + f"регулярная сводка — горячесть ×{stories.ROUTINE_HEAT}"
        card = (f'<p class="meta">Событие сюжета: {e(state["cards"][sid])}{f" · {e(mark)}" if mark else ""}</p>'
                if sid in state.get("cards", {}) else "")
        return headline(urls), about, card + chain_note(sid) + lines_note(sid), body

    # у каждого видимого сюжета — своя страница /plot/sX/; у сюжетов, которые уже не на главной странице (старше
    # PAGE_WINDOW), тоже: на них ведут ссылки, отправленные раньше
    pages = {sid: story_parts(sid) for sid in state["stories"] if stories.visible(state, sid)}

    def story_link(sid: str, text: str = "") -> str:
        """Ссылка на страницу сюжета — в новом окне, с кодовым именем; у сюжета из одного издания страницы нет."""
        text = text or sid + (f' «{names[sid]}»' if sid in names else "")
        return f'<a href="{sid}/" target="_blank">{e(text)}</a>' if sid in pages else e(text)

    def label(sid: str) -> str:  # короткая подпись сюжета для оглавления и переходов
        title = names.get(sid) or pages[sid][0]
        return title if len(title) <= 60 else title[:60].rsplit(" ", 1)[0] + "…"

    def neighbours(sid: str, href: str) -> str:
        """Переходы к соседним сюжетам в порядке главной страницы; href — как ссылаться на сюжет."""
        if sid not in shown:
            return ""
        n = shown.index(sid)
        prev = f'<a href="{href.format(shown[n - 1])}" title="{e(label(shown[n - 1]))}">← пред.</a>' if n else ""
        after = (f'<a href="{href.format(shown[n + 1])}" title="{e(label(shown[n + 1]))}">след. →</a>'
                 if n + 1 < len(shown) else "")
        return " · ".join(x for x in (prev, after) if x)

    cards = [f'<details class="story" id="{sid}" open><summary><b>{e(pages[sid][0])}</b><br><span class="meta">'
             f'{pages[sid][1]} · {story_link(sid, "страница сюжета")} · '
             f'{neighbours(sid, "#{}") + " · " if len(shown) > 1 else ""}<a href="#top">↑</a>'
             f'</span></summary>{pages[sid][2]}<ul>{pages[sid][3]}</ul></details>'
             for sid in shown]
    toc = ('<nav class="toc"><details id="toc"><summary>Оглавление</summary><ol>'
           + "".join(f'<li><a href="#{sid}">{e(label(sid))}</a> <span class="meta">{len(state["stories"][sid]["urls"])}</span></li>'
                     for sid in shown)
           + '</ol><p><a href="#lonely">Не попали в видимые</a><br><a href="#commands">Правки через бота</a><br>'
             '<a href="#spent">Расход</a><br><a href="#top">↑ Наверх</a></p></details></nav>')

    # новости, которых на странице не видно: сюжет из одного издания. Сверху — самые похожие на видимый сюжет:
    # среди них и те, что должны были в него попасть
    hidden = [u for sid, s in state["stories"].items() if s["updated"] >= cutoff and not stories.visible(state, sid)
              for u in s["urls"]]
    visible_urls = [u for sid in shown for u in state["stories"][sid]["urls"]]
    near = closest(hidden, visible_urls)
    hidden.sort(key=lambda u: near.get(u, (-1,))[0], reverse=True)

    def nearest(u: str) -> str:
        if u not in near:
            return ""
        sim, k = near[u]
        target = state["items"][visible_urls[k]]["story"]
        return f' · из видимых ближе всего {story_link(target)}{sim_mark(sim)}'

    def company(u: str) -> str:  # другие новости того же сюжета из одного издания
        sid = state["items"][u]["story"]
        others = [state["items"][x]["n"] for x in state["stories"][sid]["urls"] if x != u] if sid else []
        return f' · там же {", ".join(f"№{m}" for m in others)}' if others else ""

    lonely = "".join(item_row(u, state["items"][u], f' · {how(u)}{company(u)}{nearest(u)}') for u in hidden)

    def command(c: dict) -> str:
        args = {"move": lambda: f"{' '.join(map(str, c['news'])) if isinstance(c['news'], list) else c['news']} {c['to']}",
                "split": lambda: " ".join(c["parts"]), "unmerge": lambda: c["story"],
                "merge": lambda: f"{c['story']} {c['to']}",
                "rename": lambda: f"{c['story']} {c.get('name', '')}".strip(),
                "fix": lambda: f"{c['day']} {c['which']} (кнопка отчёта)"}.get(c["do"], lambda: "")()
        return f"<li>{e(local_time(c['applied']))} · /{e(c['do'])} {e(args)} — {e(c['result'])}</li>"

    commands = "".join(command(c) for c in reversed(state.get("commands", [])))

    spent = "".join(f"<tr><td>{d}</td><td>{s['calls']}</td><td>${s['usd']:.3f}</td><td>{e(by_steps(s))}</td></tr>"
                    for d, s in sorted(state.get("spent", {}).items(), reverse=True))
    total = len(state["stories"])
    style = """<style>body{font:15px/1.45 system-ui,sans-serif;max-width:900px;margin:24px auto;padding:0 16px;color:#222;background:#fff}
summary{cursor:pointer;padding:6px 0}details{border-bottom:1px solid #eee}ul{margin:4px 0 12px;padding-left:20px}
li{margin:6px 0}li:target{background:#fff3b0}.meta{color:#888;font-size:13px}a{color:#1a5fb4}table{border-collapse:collapse;font-size:13px}
td{padding:2px 14px 2px 0}.what{color:#777;font-size:13px}
.toc ol{padding-left:3em;font-size:13px}.toc li{margin:3px 0}
@media (min-width:1400px){.toc{position:fixed;left:16px;top:16px;width:calc(50vw - 490px);max-height:calc(100vh - 32px);overflow:auto}}
.lines{background:#f2f2f2;border-radius:6px;padding:8px 12px;margin:8px 0}.lines ul{margin:4px 0}
.sim.mid{color:#b7791f}.sim.low{color:#c0392b;font-weight:600}.err{background:#fde8d8;color:#a33;padding:8px 12px}
@media (prefers-color-scheme:dark){body{background:#161616;color:#ddd}details{border-color:#333}a{color:#78aeed}.lines{background:#262626}}</style>"""
    head = '<!doctype html><html lang="ru"><head><meta charset="utf-8">\n<meta name="viewport" ' \
           'content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow">'
    toggle = "document.querySelectorAll('details.story').forEach(d => d.open = %s)"
    last = state.get("last") or {}
    merges = last.get("merges", [])

    # что сделала каждая новость этой сборки — словами (how): открыла сюжет, добавлена в сюжет, без сюжета; и куда её
    # перенесли потом (перепроверка, склейка)
    fresh = [u for u in last.get("news", []) if u in state["items"]] if isinstance(last.get("news"), list) else []
    kinds, notes = Counter(), {}
    for u in fresh:
        h = state["items"][u]["history"][0]
        kinds["без сюжета" if not h["story"] else "добавлены в сюжет" if h["why"] == "join"
              else "копии" if h["why"] == "copy" else "открыли сюжет"] += 1
        notes[u] = how(u, link=story_link, sim=True)
    arrived = "".join(item_row(u, state["items"][u], f" · {notes[u]}")
                      for u in sorted(fresh, key=lambda u: (state["items"][u]["seen"], state["items"][u]["n"])))
    done = [f"<b>раскладка заново ({e(last['rebuilt'])})</b>: все новости с {e(local_time(START))} по нынешним правилам"
            if last.get("rebuilt") else "",
            f"новых новостей {len(fresh)}" + (": " + ", ".join(f"{e(k)} — {n}" for k, n in kinds.most_common()) if fresh else ""),
            f"склеено {len(merges)}" + (": " + ", ".join(f'{story_link(k)} ← {e(g)}' for k, g in merges[:20])
                                       + (" …" if len(merges) > 20 else "") if merges and not last.get("rebuilt") else ""),
            "команды: " + "; ".join(e(r) for r in last["commands"]) if last.get("commands") else "",
            (f"большие сюжеты проверены на отдельные события: {last['lines'][0]}, выделено событий {last['lines'][1]}"
             if last.get("lines", [0])[0] else ""),
            f"запросы к модели ≈ ${last.get('usd', 0):.3f}",
            "ждут ответа модели: " + ", ".join(f"{BATCH_KINDS[k]} (с {e(local_time(b['t']))})"
                                               for k, b in state.get("batches", {}).items()) if state.get("batches") else ""]
    summary = " · ".join(x for x in done if x)
    rebuilt_note = (f'<p class="meta">Раскладка заново: здесь все новости с {e(local_time(START))} по порядку, как они '
                    f'приходили; «открыла сюжет» — была в нём первой, остальные добавлялись позже.</p>'
                    if last.get("rebuilt") else "")
    page = f"""{head}
<title>Сюжеты — служебная страница</title>
{style}
</head><body>
<h1 id="top">Сюжеты — служебная страница</h1>
{toc}
<p class="meta">Сборка {e(local_time(now))} · видимых сюжетов (от двух изданий) за сутки: {visible_count}, на странице {stories.SHOW_TOP} самых горячих · всего в памяти: {total}.
Новости с {e(local_time(START))}; правила {e(state.get("fingerprint", ""))}, по ним разложено с {e(local_time(state.get("rebuilt", now)))}:
поменялись правила — страница раскладывается заново целиком.
Страница не индексируется и на сайте нигде не упомянута.
Цепочки событий (проба): из {len(shown)} сюжетов страницы больше одного события в {sum(len(chains[sid]) > 1 for sid in shown)}.</p>
{f'<p>В этой сборке: {summary}.</p>' if summary else ""}
{f'<details><summary>Новости этой сборки — что сделала каждая</summary>{rebuilt_note}<ul>{arrived}</ul></details>' if arrived else ""}
{f'<p class="err">Сюжеты в этой сборке не обновились: {e(error)}</p>' if error else ""}
<p class="meta">Сюжеты — по горячести: каждое издание даёт очко за свою последнюю новость в сюжете, очко вдвое тает
за {int(stories.HEAT_HALF_LIFE.total_seconds() // 3600)} ч (час назад — почти 1, {int(stories.HEAT_HALF_LIFE.total_seconds() // 3600)} ч назад — 0.5, сутки назад — {0.5 ** (24 / (stories.HEAT_HALF_LIFE.total_seconds() / 3600)):.2f}).
Сюжет о событии за рубежом без прямой связи с Сербией (так решает карточка) горяч в {1 / stories.FOREIGN_HEAT:.0f} раза меньше.
Цифра у новости — сходство с самой похожей другой новостью сюжета (у одиночных — с новостью видимого сюжета).
Модель видит новость с сюжетом, только если сходство не ниже {stories.CANDIDATE_SIM}; <span class="sim mid">жёлтые</span> — ниже
{stories.RECHECK_SIM}, такое добавление (и любое в тему этой страницы) перепроверяет Haiku (пакетом: снятая новость уходит через сборку); копии (сходство от {stories.COPY_SIM}) идут за оригиналом без модели; <span class="sim low">красные</span> — ниже {stories.CANDIDATE_SIM}.
Серым под заголовком — «что произошло» (what): по нему считается сходство.</p>
<p><button onclick="{toggle % 'true'}">Раскрыть все</button> <button onclick="{toggle % 'false'}">Свернуть все</button>
<span class="meta">· клавиши j / k — следующий / предыдущий сюжет</span></p>
{"".join(cards) or "<p>Пока пусто.</p>"}
<h2 id="lonely">Не попали в видимые сюжеты</h2>
<details><summary>{len(hidden)} новостей за сутки в сюжетах из одного издания — самые похожие на видимый сюжет сверху</summary>
<ul>{lonely}</ul></details>
<h2 id="commands">Правки через бота</h2>
<p class="meta">Боту в Telegram: /move 1234 s471 — новость №1234 в сюжет s471 (new — в новый), /split s191 — часть
в отдельный сюжет, /unmerge s102 — отменить склейку.</p>
{f"<ul>{commands}</ul>" if commands else "<p class=meta>Пока не было.</p>"}
<h2 id="spent">Расход</h2><table><tr><td>день</td><td>запросов</td><td>≈ $</td><td>по шагам</td></tr>{spent}</table>
<script>
// оглавление сбоку на широком экране открыто, на узком — свёрнуто наверху
if (matchMedia('(min-width:1400px)').matches) document.getElementById('toc').open = true;
// j / k — к следующему / предыдущему сюжету: к первому, чей верх ниже (выше) верха окна
document.addEventListener('keydown', ev => {{
  if (ev.target.closest('input,textarea') || ev.metaKey || ev.ctrlKey || ev.altKey || !'jk'.includes(ev.key)) return;
  const cards = [...document.querySelectorAll('details.story')];
  const next = ev.key === 'j' ? cards.find(c => c.getBoundingClientRect().top > 5)
                              : cards.reverse().find(c => c.getBoundingClientRect().top < -5);
  if (next) next.scrollIntoView();
}});
</script>
</body></html>"""
    PAGE_DIR.mkdir(parents=True, exist_ok=True)
    (PAGE_DIR / "index.html").write_text(page, "utf-8")
    for sid, (title, about, lines, body) in pages.items():
        (PAGE_DIR / sid).mkdir(exist_ok=True)
        (PAGE_DIR / sid / "index.html").write_text(f"""{head}
<title>{e(title)}</title>
{style}
</head><body>
<p class="meta"><a href="../#{sid}">← все сюжеты</a>{" · " + neighbours(sid, "../{}/") if sid in shown else ""} · сборка {e(local_time(now))}</p>
<h1>{e(title)}</h1>
<p class="meta">{about}</p>
{lines}
<ul>{body}</ul>
</body></html>""", "utf-8")


SR_PAGE_DIR = ROOT / "site" / "sr" / "plot"
SOURCES_FILE = ROOT / "sources.json"
SR_NEWS, SR_OUTLETS = ("vest", "vesti", "vesti"), ("medij", "medija", "medija")
# заголовок сюжета на /sr/plot/ — тот же, что на /plot/ (headline_of), переведённый на сербский: оригинальные заголовки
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


# Архив тем (с 07.12): ссылка на тему вечная. Страница темы есть, только пока тема в топе (SHOW_TOP), а через FORGET
# без новостей тема уходит из состояния. Поэтому у каждой темы, побывавшей в топе (state["paged"]), есть запись
# /arhiv/t/<адрес>.json: пока тема жива — из состояния каждую сборку (в site, не в ветку), а когда уходит — замороженная,
# с итогом от модели, в ветке arhiv (в сборке — папка ARHIV_DIR, коммитит её build.yml). Тема, влитая в другую, —
# запись-перенаправление {"to": куда}. 404.html со старого /ru/plot/<адрес>/ ведёт на ту же тему: страница темы, если
# она снова в топе, иначе — архивная страница /ru/arhiv/tema/#<адрес>. Топ каждого дня — в ветке, dni/<день>.json,
# страницы дней — /ru/arhiv/<день>/. Адрес архивной темы новой теме не достаётся (name_slugs).
# Хранится только JSON: страницы тем целиком — 12–25 ГБ в год, больше лимита GitHub Pages (1 ГБ); JSON — 100–200 МБ
ARHIV_DIR = ROOT / "arhiv"
ARHIV_SITE = ROOT / "site" / "arhiv"
ARHIV_NEWS = 24  # сколько заголовков темы видит модель для итога: половина равномерно по времени, половина типичных
SUMMARY_PROMPT = """Ты пишешь итог темы для архива агрегатора новостей о Сербии. Тема ушла из новостей; читатель откроет её через недели или месяцы и должен за десять секунд понять, что было.
Вход — JSON: theme — название темы по-русски, from и to — даты первой и последней новости, count — сколько было новостей, news — заголовки и пересказы новостей темы по-русски (часть — самые типичные, часть — равномерно по времени, по порядку).
Верни:
- ru — итог по-русски, 1–2 предложения: что произошло и чем кончилось или на чём остановилось к последней новости. Только то, что есть в новостях: без оценок, догадок и общих слов («вызвало широкий резонанс»). Даты — только если они важны для сути;
- sr — тот же итог по-сербски, латиницей;
- title_sr — название темы по-сербски, латиницей: точный перевод theme. Имена — в сербском написании (Vučić, Čupić, REM)."""
SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {"ru": {"type": "string"}, "sr": {"type": "string"}, "title_sr": {"type": "string"}},
    "required": ["ru", "sr", "title_sr"],
    "additionalProperties": False,
}


def _arhiv_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), "utf-8")


def arhiv_key(state: dict, sid: str) -> str:
    """Адрес темы: слово (state["slugs"] или запомненное в paged), пока его нет — sNNN."""
    return state.get("slugs", {}).get(sid) or state.get("paged", {}).get(sid, {}).get("slug") or sid


def theme_record(state: dict, sid: str) -> dict:
    """Запись темы для архива: названия, даты, дни в топе и новости [время, издание, раздел, по-русски, оригинал, адрес]
    по времени. Компактно: у большой темы — тысячи новостей."""
    story, p = state["stories"][sid], state.get("paged", {}).get(sid, {})
    urls = sorted(story["urls"], key=lambda u: (_when(state, u), state["items"][u]["n"]))
    news = [[_when(state, u), state["items"][u]["source"], state["items"][u]["section"], state["items"][u]["title"],
             state["items"][u].get("orig") or "", u] for u in urls]
    return {"sid": sid, "slug": arhiv_key(state, sid), "ru": state.get("names", {}).get(sid) or p.get("ru") or "",
            "sr": p.get("sr") or "", "created": story["created"], "updated": story["updated"],
            "days": p.get("days", []), "news": news}


def remember_paged(state: dict, vectors: dict, now: str) -> None:
    """Темы страницы — в state["paged"]: адрес, названия на двух языках (сербское есть только у тем страницы, sr_heads)
    и дни, в которые тема была в топе. Каждую сборку, после name_slugs."""
    paged = state.setdefault("paged", {})
    day = datetime.fromisoformat(now).astimezone(LOCAL_TZ).date().isoformat()
    for sid in page_stories(state, now)[0]:
        ru = headline_of(state, vectors, state["stories"][sid]["urls"])
        p = paged.setdefault(sid, {"days": []})
        p.update({"slug": arhiv_key(state, sid), "ru": ru, "sr": state.get("sr_heads", {}).get(ru) or p.get("sr", "")})
        if day not in p["days"]:
            p["days"].append(day)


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


def summarize(state: dict, vectors: dict, sid: str, ask) -> dict:
    """Итог темы от модели (SUMMARY_PROMPT): {"ru", "sr", "title_sr"}. Не вышло — {}: тема уйдёт в архив без итога."""
    urls = sorted(state["stories"][sid]["urls"], key=lambda u: _when(state, u))
    spread = urls[::max(len(urls) // (ARHIV_NEWS // 2), 1)][:ARHIV_NEWS // 2]
    picked = set(typical_of(vectors, urls, ARHIV_NEWS // 2)) | set(spread)
    content = json.dumps({"theme": state.get("names", {}).get(sid) or state["paged"].get(sid, {}).get("ru", ""),
                          "from": _when(state, urls[0])[:10], "to": _when(state, urls[-1])[:10], "count": len(urls),
                          "news": list(dict.fromkeys(stories.text_of(state["items"][u]) for u in urls if u in picked))},
                         ensure_ascii=False)
    try:
        answer, _ = ask(SUMMARY_PROMPT, content, SUMMARY_SCHEMA)
        return {k: " ".join(str(answer.get(k, "")).split()) for k in ("ru", "sr", "title_sr")}
    except Exception as exc:  # noqa: BLE001
        print(f"Сюжеты: итог {sid} для архива не получен — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
        return {}


# Поиск по архиву (/ru/arhiv/): строка темы — адрес, названия, итог, даты, число новостей. Замороженные — в ветке,
# idx/<месяц последней новости>.json (дописываются при заморозке), живые темы из paged — site/arhiv/idx/live.json каждую
# сборку. Ищет браузер: ~600 байт на тему, около 10 МБ в год, грузит месяцы от новых к старым
def index_entry(record: dict) -> dict:
    return {"k": record["slug"], "ru": record["ru"], "sr": record.get("sr", ""), "s": record.get("summary", {}),
            "a": record["created"][:10], "b": record["updated"][:10], "n": len(record["news"])}


def index_add(record: dict) -> None:
    """Строка замороженной темы — в ARHIV_DIR/idx/<месяц>.json; тема с тем же адресом заменяется."""
    path = ARHIV_DIR / "idx" / f"{record['updated'][:7]}.json"
    try:
        rows = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        rows = []
    entry = index_entry(record)
    _arhiv_write(path, [r for r in rows if r["k"] != entry["k"]] + [entry])


def index_backfill() -> int:
    """Поиска ещё нет (ветка старше него) — строки всех замороженных тем из ARHIV_DIR/t/, один раз."""
    if (ARHIV_DIR / "idx").is_dir() or not (ARHIV_DIR / "t").is_dir():
        return 0
    done = 0
    for path in sorted((ARHIV_DIR / "t").glob("*.json")):
        try:
            record = json.loads(path.read_text("utf-8"))
        except ValueError:
            continue
        if "news" in record and record["news"]:
            index_add(record)
            done += 1
    (ARHIV_DIR / "idx").mkdir(exist_ok=True)
    return done


def archive_gone(state: dict, vectors: dict, ask, now: str, everything: bool = False) -> tuple[int, int]:
    """Перед forget_old: темы страницы, которые сейчас забудутся, — в архив (ARHIV_DIR/t/) с итогом; влитые в другую —
    перенаправлением. everything — все темы страницы (раскладка заново: у новых тем будут новые номера). Ветки архива
    нет (локальный запуск) — ничего не делает: темы помнятся, пока она не появится. Возвращает (заморожено, перенаправлено)."""
    if not ARHIV_DIR.is_dir():
        return 0, 0
    index_backfill()
    paged = state.setdefault("paged", {})
    # до архива страницы тем были только у топа: их адреса (slugs) — тоже в архив
    for sid, slug in state.get("slugs", {}).items():
        paged.setdefault(sid, {"slug": slug, "ru": state.get("names", {}).get(sid, ""), "sr": "", "days": []})
    cutoff = (datetime.fromisoformat(now) - FORGET).isoformat()
    owner = {it["part"]: it["story"] for it in state["items"].values() if it.get("story") and it.get("part")}
    frozen = moved = 0
    for sid in list(paged):
        key = arhiv_key(state, sid)
        if sid not in state["stories"]:  # влита в другую (её новости там) или убрана целиком
            keep = owner.get(sid)
            if keep and keep != sid and keep in state["stories"]:
                for k in {key, sid}:  # sid — для /unmerge по адресу (theme_of)
                    _arhiv_write(ARHIV_DIR / "t" / f"{k}.json", {"to": keep, "sid": sid})
                # тема, в которую влили, тоже должна уйти в архив, когда её забудут, — даже если в топе её не было
                paged.setdefault(keep, {"slug": arhiv_key(state, keep), "ru": state.get("names", {}).get(keep, ""),
                                        "sr": "", "days": []})
                moved += 1
            del paged[sid]
        elif everything or state["stories"][sid]["updated"] < cutoff:
            record = theme_record(state, sid)
            if summary := summarize(state, vectors, sid, ask):
                record["summary"] = {"ru": summary["ru"], "sr": summary["sr"]}
                record["sr"] = record["sr"] or summary["title_sr"]
            record["frozen"] = now
            _arhiv_write(ARHIV_DIR / "t" / f"{key}.json", record)
            index_add(record)
            if key != sid:
                _arhiv_write(ARHIV_DIR / "t" / f"{sid}.json", {"see": key})
            del paged[sid]
            frozen += 1
    return frozen, moved


def day_top(state: dict, day: str) -> list[dict]:
    """Темы дня: все, что за день побывали в топе (state["top"][day] — у каждой своя страница и ссылка), по самой
    большой горячести за день. Тема, влитая с тех пор в другую, — той другой;
    у темы — новости и издания за этот день (по Белграду)."""
    owner = {it["part"]: it["story"] for it in state["items"].values() if it.get("story") and it.get("part")}
    heats = {}
    for sid, h in state.get("top", {}).get(day, {}).items():
        sid = sid if sid in state["stories"] else owner.get(sid, "")
        if sid in state["stories"]:
            heats[sid] = max(heats.get(sid, 0.0), h)
    out = []
    for sid in sorted(heats, key=heats.get, reverse=True):
        mine = [state["items"][u] for u in state["stories"][sid]["urls"]
                if datetime.fromisoformat(_when(state, u)).astimezone(LOCAL_TZ).date().isoformat() == day]
        p = state.get("paged", {}).get(sid, {})
        out.append({"sid": sid, "slug": arhiv_key(state, sid), "ru": state.get("names", {}).get(sid) or p.get("ru", ""),
                    "sr": p.get("sr", ""), "heat": heats[sid], "news": len(mine), "outlets": len({it["source"] for it in mine})})
    return out


def freeze_days(state: dict, today: str) -> int:
    """До note_top: топ прошедших дней (state["top"] помнит только сегодня) — в ARHIV_DIR/dni/<день>.json."""
    if not ARHIV_DIR.is_dir():
        return 0
    done = 0
    for day in sorted(state.get("top", {})):
        path = ARHIV_DIR / "dni" / f"{day}.json"
        if day < today and not path.exists():
            _arhiv_write(path, {"day": day, "themes": day_top(state, day)})
            done += 1
    return done


# основные стороны в порядке спектра: от критичных к SNS через нейтральные. Место в строке — не ранг: порядок один для
# всех сюжетов. Ни «кто больше» (всегда побеждала сторона с большим числом изданий), ни ротация по дням
SR_SPECTRUM = ["independent", "mainstream", "state", "progov"]
SR_FIRST = 5  # сколько свежих новостей сюжета видно на главной; все — на странице сюжета
# 03.12: пять самых свежих часто были перепечатками одного лагеря (Informer, Pink, Srbija Danas за 15 минут), так что
# на главной — по одной свежей от каждой стороны, а не просто пять последних. Окно сперва было 36 часов, и 05.12 в
# «Сбор подписей за Зорану Михайлович» государственные и близкие к SNS (писали 3-го) выпали, а места заняли четыре синие
# перепечатки одного заявления. Новость двухдневной давности с датой рядом — тоже сведения: кто о новом повороте молчит.
# Окно — неделя, чтобы в долгой теме не всплывало совсем старое; в доборе — не больше SR_FIRST_PER_CAMP от стороны
SR_FIRST_WINDOW = timedelta(days=7)
SR_FIRST_PER_CAMP = 2


def diverse_preview(news: list, section_of, source_of, when_of, core: list, n: int = SR_FIRST) -> list:
    """n новостей для карточки темы из news (свежие сверху): сначала самая свежая от каждой основной стороны (core),
    потом от остальных разделов (региональные, иностранные…) — внутри — кто писал позже, первыми; затем свежие от ещё
    не показанных изданий (не больше SR_FIRST_PER_CAMP от стороны); затем что осталось.
    Берутся только новости не старше SR_FIRST_WINDOW от самой свежей; если их меньше n — просто самые свежие.
    Порядок показа — по времени, свежие сверху."""
    if len(news) <= n:
        return list(news)
    top = datetime.fromisoformat(when_of(news[0]))
    recent = [u for u in news if top - datetime.fromisoformat(when_of(u)) <= SR_FIRST_WINDOW]
    if len(recent) <= n:
        return news[:n]
    picked, camps, outlets = [], set(), set()
    for main in (True, False):  # по одной от стороны: первой встречается самая свежая
        for u in recent:
            if (section_of(u) in core) == main and section_of(u) not in camps and len(picked) < n:
                picked.append(u)
                camps.add(section_of(u))
                outlets.add(source_of(u))
    per_camp = Counter(section_of(u) for u in picked)

    def add(u: str) -> None:
        picked.append(u)
        outlets.add(source_of(u))
        per_camp[section_of(u)] += 1

    for u in recent:  # добор — издания, которых ещё нет, не больше SR_FIRST_PER_CAMP от стороны
        if len(picked) < n and u not in picked and source_of(u) not in outlets and per_camp[section_of(u)] < SR_FIRST_PER_CAMP:
            add(u)
    for u in recent:  # затем повторы изданий, с тем же пределом; и только если не хватило — что угодно
        if len(picked) < n and u not in picked and per_camp[section_of(u)] < SR_FIRST_PER_CAMP:
            add(u)
    for u in recent:
        if len(picked) < n and u not in picked:
            add(u)
    order = {u: i for i, u in enumerate(news)}
    return sorted(picked, key=order.get)


SR_CAMP_FIRST = 8  # на странице сюжета — сколько новостей каждой стороны видно сразу
# большая тема на странице — по эпизодам: 22.11 s9278 (учредительное заседание Скупщины, 2000 новостей за неделю)
# сплошной лентой по дням читать было невозможно. На странице — самые горячие эпизоды сверху, как темы.
# До 08.12 эпизоды были группами похожих новостей (k-means по векторам), модель только называла готовые группы. Похожесть
# ловит слова, а не события: в теме выборов (2500 новостей, 9 групп) всё со словами «РИК», «кандидатура», «подписи»
# смешивалось — Вулин, не сумевший выдвинуться, шёл в «Кандидатуру Зораны Михайлович», а регистрация Карича — свежий
# поворот без своей группы — расползалась по «Подаче подписей» и «Срокам работы РИК»: новости после сборки групп шли в
# ближайшую по вектору. Теперь эпизоды делает модель по заголовкам: EPISODE_PROMPT по выборке выделяет эпизоды с
# определением (about), EPISODE_ASSIGN_PROMPT относит к ним все новости пачками, а новые — каждую сборку. Новость не о
# каком эпизоде («new») — в «Другое»; набралось таких EPISODE_NEW — эпизоды заново, как и при росте темы в EPISODES_REDO раза
EPISODES_FROM = 300  # со скольких новостей тема показывается по эпизодам (22.11: со 100 делились и темы, которые лентой читаются и так)
EPISODES_REDO = 1.25
EPISODE_PLAN = 80  # сколько заголовков за всё время темы видит модель, выделяя эпизоды (равномерно по времени)
EPISODE_PLAN_RECENT, EPISODE_RECENT = 40, timedelta(hours=48)  # и ещё столько — за последние 48 часов: новые повороты
EPISODE_CHUNK = 150  # сколько новостей относить к эпизодам за запрос
EPISODE_WORKERS = 6  # запросов одновременно при сборке эпизодов заново
# 21.12 тема Барича (10 тыс. новостей) делилась заново два раза за сутки, по 66 запросов — $0.6 из $2.8 дня. Поэтому тема
# от EPISODES_WHOLE новостей заново не делится: новости «ни к одному» дают новые эпизоды к прежним (more_episodes, 2–4 запроса)
EPISODES_WHOLE = 1500
EPISODES_MAX = 18  # с добавленными
EPISODE_NEW = (15, 0.03)  # эпизоды заново, когда «ни к одному» набралось столько новостей или такая доля темы
EPISODE_EFFORT = "medium"
# сколько стоит один запрос эпизодов — для прикидки пересборки (21.12: 65 запросов пересборки Барича — $0.285, по $0.0044;
# с запасом). Не влезает пересборка в остаток дня — откладываем, а новые новости относим к прежним эпизодам
EPISODE_CALL_USD = 0.005
EPISODE_OTHER = {"ru": "Другое", "sr": "Ostalo"}
EPISODE_PROMPT = """Ты делишь большую тему агрегатора новостей о Сербии на эпизоды для читателя.
Вход — JSON: theme — название темы; count — сколько в ней новостей; news — выборка её заголовков и пересказов по-русски с датами, по порядку времени: часть — равномерно за всё время темы, часть — за последние два дня.
Выдели от 4 до 12 эпизодов — отдельных событий или линий внутри темы, которые читатель захочет читать по отдельности. Эпизод — одно событие или цепочка шагов одного участника (выдвижение, сбор подписей и регистрация одного кандидата; решения одного органа по одному вопросу), а не тип новостей и не набор слов. Эпизоды не пересекаются: любая новость темы должна подходить ровно к одному. Заметное событие — свой эпизод, даже если оно свежее и новостей о нём пока мало; мелочи одного рода — вместе.
Для каждого верни id (E0, E1, …), ru — название по-русски, sr — то же по-сербски латиницей, about — одной фразой по-русски, какие новости сюда относятся (и, если есть похожий эпизод, — чем они отличаются): общим описанием, а не перечнем уже известных случаев — к эпизоду должны подойти и новые новости того же рода (не «снятие кандидатур Шаровича и Антониевича», а «кандидаты, которые сняли кандидатуру или не смогли выдвинуться»).
Название — от двух до шести слов, как подзаголовок раздела: именительный падеж, без глагола в личной форме, без оценок, без кавычек вокруг и без точки в конце («Выбор председателя Скупщины», «Нападение на Лидию Вукичевич», «Выдвижение Ивицы Дачича»). Не повторяй название темы. Имена людей и организаций по-сербски — в сербском написании (Vukićević, Čupić, SNS)."""
EPISODE_MORE_PROMPT = """Большая тема агрегатора новостей о Сербии уже разделена на эпизоды. Накопились новости, которые ни к одному не подошли, — выдели среди них новые эпизоды.
Вход — JSON: theme — название темы; episodes — нынешние эпизоды: ru — название, about — какие новости к нему относятся; news — новости, не подошедшие ни к одному, с датами.
Верни от 0 до 4 новых эпизодов — отдельных событий или линий, о которых в news несколько новостей. Новый эпизод не пересекается с нынешними. Разрозненные мелочи в эпизод не собирай: нет заметных событий — верни пустой список.
Для каждого верни id (E0, E1, …), ru — название по-русски, sr — то же по-сербски латиницей, about — одной фразой по-русски, какие новости сюда относятся.
Название — от двух до шести слов, как подзаголовок раздела: именительный падеж, без глагола в личной форме, без оценок, без кавычек вокруг и без точки в конце. Не повторяй название темы. Имена людей и организаций по-сербски — в сербском написании (Vukićević, Čupić, SNS)."""
EPISODE_SCHEMA = {
    "type": "object",
    "properties": {
        "episodes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "ru": {"type": "string"}, "sr": {"type": "string"},
                               "about": {"type": "string"}},
                "required": ["id", "ru", "sr", "about"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["episodes"],
    "additionalProperties": False,
}
EPISODE_ASSIGN_PROMPT = """Ты относишь новости большой темы агрегатора новостей о Сербии к её эпизодам.
Вход — JSON: theme — название темы; episodes — эпизоды: id, ru — название, about — какие новости к нему относятся; news — новости: id, date, text — заголовок и пересказ по-русски.
Для каждой новости верни id и e — id эпизода, о котором она. Новость о нескольких эпизодах — к тому, о котором она прежде всего (о чём заголовок). Новый случай того же рода, что эпизод (другой кандидат, который не смог выдвинуться, — к эпизоду об отказах), — к этому эпизоду. Если новость не подходит ни к одному эпизоду — она о другом событии, которого среди эпизодов нет, — e равно "new". Верни ответ для каждой новости из news."""
EPISODE_ASSIGN_SCHEMA = {
    "type": "object",
    "properties": {
        "a": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "e": {"type": "string"}},
                "required": ["id", "e"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["a"],
    "additionalProperties": False,
}
SR_COLORS = {"independent": "#1d4ed8", "investigations": "#8ec7c3", "progov": "#dc2626", "state": "#c084fc",
             "mainstream": "#71827a", "economy": "#9e8f55", "foreign-sr": "#e6b690", "foreign": "#ef7f16",
             "reddit": "#8a423a", "trends": "#3087b3", "regional": "#38d64e"}  # как --c-* в template.html
SR_STYLE = """:root{--bg:#fff;--text:#333;--strong:#000;--muted:#8a8a8a;--faint:#a8a8a8;--soft:#ececec;--read:#afafaf;--hover:#9b9b9b;--tip-bg:#282c35;--tip-text:#ddd;COLORS}
@media (prefers-color-scheme:dark){:root{--bg:#282c35;--text:#ddd;--strong:#fff;--muted:#9a9ca3;--faint:#7c7f87;--soft:#383d49;--read:#737373;--tip-bg:#3a404d;--tip-text:#eee}}
*{box-sizing:border-box}
[hidden]{display:none!important}
/* как на главной: в приложении на iPhone размыта строка состояния и полоса ~28pt под ней — опускаем страницу ниже */
:root{--safe-top:env(safe-area-inset-top)}
@supports (-webkit-touch-callout:none){@media (display-mode:standalone){:root{--safe-top:calc(env(safe-area-inset-top) + 28px)}}}
body{padding:var(--safe-top) env(safe-area-inset-right) 0 env(safe-area-inset-left);margin:0;background:var(--bg);color:var(--text);font:16px/1.3 "Nunito",-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif}
a{color:inherit}
.wrap{max-width:820px;margin:0 auto;padding:18px 20px 40px}
h1{margin:14px 0 4px;font-size:32px;font-weight:900;color:var(--strong);line-height:1.15}
.lead{margin:0 0 8px;color:var(--muted);font-size:14px}
.story{padding:26px 0 12px;border-bottom:1.5px solid var(--soft)}
.story h2{margin:0;font-size:22px;line-height:1.25;font-weight:700;color:var(--strong);display:flex;gap:12px}
.story h2 a{text-decoration:none}.story h2 a:hover{color:var(--hover)}
.rank{flex:none;min-width:22px;color:var(--faint);font-weight:900}
.meta{margin:6px 0 10px;color:var(--muted);font-size:13px}
.cov{margin:4px 0 14px;color:var(--muted);font-size:12px;line-height:1.9}
.cov>span,.pair>span{display:inline-flex;align-items:center;gap:5px;margin-right:14px;white-space:nowrap}
.cov .what{font-weight:700;display:block}
.cov .none{opacity:.55}
.cov .rest{display:block;white-space:normal}
.cov .sides{display:block;white-space:normal;margin:0}
.cov .pair{display:inline-block;white-space:nowrap;margin:0}
.dot{width:8px;height:8px;border-radius:50%;flex:none;display:inline-block}
.items{list-style:none;margin:0;padding:0}
.row{display:flex;gap:10px;margin-bottom:9px}
.time{flex:none;width:44px;white-space:nowrap;color:var(--faint);font-size:12px;padding-top:2px;font-variant-numeric:tabular-nums}
.head{flex:1;min-width:0;text-decoration:none;overflow-wrap:anywhere;-webkit-user-drag:none}
.head:hover{color:var(--hover)}
.src{font-size:13px;font-weight:700;color:var(--muted);display:inline-flex;align-items:center;gap:5px;margin-right:6px;white-space:nowrap}
.all{display:inline-block;margin:2px 0 8px;color:var(--muted);font-size:14px;font-weight:700;text-decoration:none}
.all:hover{color:var(--strong)}
.indent{margin-left:34px}
.seg{display:inline-flex;background:var(--soft);border-radius:20px;padding:3px;margin:18px 0 6px}
.seg button{border:0;background:none;padding:5px 14px;border-radius:20px;cursor:pointer;font:inherit;font-size:14px;color:var(--muted)}
.seg button[aria-pressed=true]{background:var(--strong);color:var(--bg);font-weight:700}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0 4px}
.chip{border:1.5px solid var(--soft);background:var(--bg);color:var(--text);border-radius:20px;padding:3px 12px 3px 9px;font:inherit;font-size:14px;font-weight:700;cursor:pointer;display:inline-flex;align-items:center;gap:6px}
.chip:hover{border-color:var(--muted)}
.chip.none{cursor:default;opacity:.55;font-weight:400}.chip.none:hover{border-color:var(--soft)}
.chip[aria-pressed=true]{background:var(--tip-bg);color:var(--tip-text);border-color:var(--tip-bg)}
.group{margin:22px 0 4px;font-size:17px;font-weight:700;color:var(--strong);display:flex;align-items:center;gap:8px}
.group.none{opacity:.55;font-weight:400}
.group .n{color:var(--faint);font-weight:400;font-size:14px}
.more summary{cursor:pointer;color:var(--muted);font-size:14px;font-weight:700;padding:2px 0 8px;list-style:none}
.more summary::-webkit-details-marker{display:none}.more summary::after{content:" ↓"}.more[open] summary::after{content:" ↑"}
.more summary:hover{color:var(--strong)}
/* «По сюжетам»: каждый сюжет раскрыт — название, полоска по дням, 3 свежие новости и «Ещё», остальные по дням */
.ep{padding:18px 0 8px;border-bottom:1.5px solid var(--soft)}
.ep-t{margin:0;font-size:19px;line-height:1.3;color:var(--strong)}
.ep-line{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;margin:4px 0 10px;color:var(--faint);font-size:13px}
.ep-line>span{white-space:nowrap}
.spark{display:inline-flex;gap:2px;align-items:flex-end;height:16px;max-width:100%}
.spark i{display:block;width:6px;min-width:1px;background:var(--muted);border-radius:1px;opacity:.55}
.spark i.z{opacity:.2}
.ep .group:first-of-type{margin-top:6px}
.ep-more{border:0;background:none;padding:2px 0 8px;font:inherit;font-size:14px;font-weight:700;color:var(--muted);cursor:pointer}
.ep-more:hover{color:var(--strong)}
.nav{display:flex;justify-content:space-between;gap:16px;margin-top:28px;font-size:14px;font-weight:700;color:var(--muted)}
.nav a{text-decoration:none}.nav a:hover{color:var(--strong)}
/* компьютер: на главной сюжет в две колонки — слева заголовок и стороны, справа новости; на странице сюжета
   «Po stranama» — стороны рядом колонками, «Po vremenu» — узкой колонкой для чтения */
@media (min-width:1100px){.wrap{max-width:1240px;padding:28px 40px 48px}h1{font-size:38px;max-width:1000px}
.lead{font-size:15px}.story{display:grid;grid-template-columns:5fr 7fr;gap:48px;padding:30px 0 18px}
.story h2{font-size:24px}.rhs{margin-left:0;padding-top:4px}
.cols:not([hidden]){display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:8px 44px;align-items:start}
.narrow{max-width:880px}}
/* шапка — как на главной (template.html: .topline, header, .bar, .seg, #lang, #script, #view, .search) */
.topline{max-width:1300px;margin:0 auto;padding:8px 20px 0;color:var(--muted);font-size:13px;text-align:right}
.topline:empty{display:none}#info>span{white-space:nowrap}#info .dot{width:7px;height:7px;margin-left:5px;vertical-align:1px}
.site{position:sticky;top:var(--safe-top);z-index:5;background:color-mix(in srgb,var(--bg) 94%,transparent);backdrop-filter:blur(10px)}
.site .bar{max-width:1300px;margin:0 auto;padding:14px 20px;display:flex;flex-wrap:wrap;gap:10px 20px;align-items:center}
.site .brand{display:flex;flex-direction:column;align-items:flex-start;flex:1 1 0;min-width:280px}
.site .name{font-size:29px;font-weight:700;line-height:1.2;white-space:nowrap;text-decoration:none;color:var(--text)}
.site .logo{width:28px;height:28px;vertical-align:-4px;margin-right:10px}
.site .updated{color:var(--muted);font-size:13px;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.site .updated b{font-weight:800}
.site .controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center}.site .controls-row{display:contents}
.site .seg{display:inline-flex;background:var(--soft);border-radius:20px;padding:3px;margin:0}
.site .seg button,.site .seg a{border:0;background:none;padding:5px 12px;border-radius:20px;cursor:pointer;font:inherit;font-size:14px;font-weight:700;color:var(--muted);text-decoration:none;text-align:center}
.site .seg button:hover,.site .seg a:hover{color:var(--text)}
#script [data-v=orig]{width:92px}#script [data-v=lat]{width:50px}#script [data-v=cyr]{width:54px}#lang a{width:80px}
#view a{width:84px;padding-left:4px;padding-right:4px}
.site .seg button[aria-pressed=true],.site .seg a[aria-current]{background:var(--tip-bg);color:var(--tip-text)}
#lang .short{display:none}
.search{border:1.5px solid var(--soft);background:var(--bg);color:var(--text);border-radius:20px;padding:6px 34px 6px 14px;font:inherit;font-size:14px;width:180px}
.search:focus{outline:none;border-color:var(--text)}.search::-webkit-search-cancel-button{-webkit-appearance:none}
.search-box{position:relative;display:inline-flex}
.search-clear{position:absolute;right:7px;top:50%;transform:translateY(-50%);width:20px;height:20px;padding:0;border:0;border-radius:50%;cursor:pointer;background:var(--soft);color:var(--muted);font:inherit;font-size:15px;line-height:20px}
.search-clear:hover{background:var(--tip-bg);color:var(--tip-text)}
.back{display:inline-block;color:var(--muted);font-size:14px;font-weight:700;text-decoration:none}.back:hover{color:var(--strong)}
@media (max-width:800px){.site .name{font-size:24px}}
@media (max-width:640px){.site{position:static}
.site .bar{display:grid;grid-template-columns:auto 1fr;gap:10px 8px;padding:8px 16px 12px}
.site .controls,.site .controls-row{display:contents}
.site .brand{grid-row:1;grid-column:1/-1;flex-direction:column;align-items:flex-start;gap:0;margin:0;min-width:0}
.site .name{font-size:21px;line-height:1.4}.site .logo{width:22px;height:22px;vertical-align:-3px;margin-right:8px}.site .updated{font-size:12px;white-space:normal}
#lang{grid-row:2;grid-column:1}#lang .full{display:none}#lang .short{display:inline}
#script{grid-row:2;grid-column:2}#script button{flex:1}
#view{grid-row:3;grid-column:1/-1}#view a{flex:1}
.search-box{grid-row:4;grid-column:1/-1;min-width:0}
.site .seg button,.site .seg a,#view a,#script button[data-v],#lang a{width:auto;padding:8px 14px;font-size:15px}
.search{width:100%;height:100%;font-size:16px}.search-clear{width:26px;height:26px;line-height:26px;font-size:18px}
.topline{padding:8px 16px 0;text-align:left;font-size:12px}#info .unit{display:none}
.to-top{position:fixed;right:16px;bottom:calc(16px + env(safe-area-inset-bottom));z-index:6;width:44px;height:44px;border:0;border-radius:50%;cursor:pointer;background:var(--tip-bg);color:var(--tip-text);font:inherit;font-size:20px;font-weight:700;box-shadow:0 4px 16px rgb(0 0 0 / .25)}}
@media (max-width:640px){.chip{padding:7px 14px 7px 11px;font-size:15px}.chips{gap:8px}}
@media (max-width:600px){.wrap{padding:14px 16px 32px}h1{font-size:26px}.story h2{font-size:19px;gap:8px}.indent{margin-left:0}.head{font-size:15px}}
/* плашка (стили — из template.html, см. plate_parts): тёмный фон на 20px за края колонки, текст — под заголовком
   (время 44 + зазор 10); подводка в плашке — не серая мелкая .lead страницы */
.wrap .item{--edge:20px}.details{margin-left:54px}.details .lead{color:inherit;font-size:inherit}
@media (max-width:600px){.wrap .item{--edge:16px}}
""".replace("COLORS", "".join(f"--c-{c}:{v};" for c, v in SR_COLORS.items()))
TEMPLATE_FILE = ROOT / "template.html"
ARTICLES_FILE = ROOT / "cache" / "articles.json"  # essences.py: у каких новостей worker знает текст статьи ("tx")


def share_parts() -> tuple[str, str]:
    """«Поделиться» — тот же код и стили, что на главной (метки /*share*/ и /*share-css*/ в template.html)."""
    text = TEMPLATE_FILE.read_text("utf-8")
    js = re.findall(r"/\*share\*/(.*?)/\*/share\*/", text, re.S)
    css = re.findall(r"/\*share-css\*/(.*?)/\*/share-css\*/", text, re.S)
    if len(js) != 1 or len(css) != 1:
        raise ValueError(f"template.html: меток «Поделиться» {len(js)} js и {len(css)} css, ждали по одной")
    return css[0], js[0]


def winter_parts() -> tuple[str, str, str]:
    """Праздничный скин (бадняк, искры, снежинки в шапке) — те же стили и скрипты, что на главной: куски template.html
    между метками /*winter-css*/, /*winter-head*/ (классы по дате — до шапки) и /*winter*/ (искры и снежинки — после).
    Меток нет — без скина."""
    text = TEMPLATE_FILE.read_text("utf-8")
    parts = [re.findall(rf"/\*{m}\*/(.*?)/\*/{m}\*/", text, re.S) for m in ("winter-css", "winter-head", "winter")]
    if any(len(p) != 1 for p in parts):
        return "", "", ""
    css, head, body = (p[0] for p in parts)
    return css, f"<script>{head}</script>", f"<script>{body}</script>"


def plate_parts() -> tuple[str, str]:
    """Плашка новости — тот же код и те же стили, что на главной: куски template.html между метками /*plate*/ и
    /*plate-css*/. Так страница темы не расходится с главной, когда плашку меняют."""
    text = TEMPLATE_FILE.read_text("utf-8")
    js = re.findall(r"/\*plate\*/(.*?)/\*/plate\*/", text, re.S)
    css = re.findall(r"/\*plate-css\*/(.*?)/\*/plate-css\*/", text, re.S)
    if len(js) != 3 or len(css) != 1:
        raise ValueError(f"template.html: меток плашки {len(js)} js и {len(css)} css, ждали 3 и 1")
    return css[0], "".join(js)


# Плашка на страницах тем: строки уже в HTML, скрипт навешивает на них ту же плашку, что на главной (wirePlate).
# Данные новостей (оригинал, подводка, перевод, tx) — в PLATE, только для новостей этой страницы. Вокруг кода из шаблона —
# то, что на главной берётся из остального скрипта: состояние, статистика, высота липкой шапки
PLATE_SCRIPT = """<script>
(() => {
const PLATE = /*PLATE*/;
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};
// алфавит плашки — как в оригинале: латиницу или кириллицу ставит applyScript шапки, как и всему тексту страницы
const state = { lang: PLATE.lang, script: "orig", leads: store.get("leads", "ai"), dev: store.get("dev", false),
  read: new Set(store.get("read", [])), open: null };
function markRead(url) {
  state.read.add(url);
  store.set("read", [...state.read].slice(-3000));
}
const HOVER = matchMedia("(hover: hover)").matches, FRESH_MS = 3 * 3600e3;
let now = Date.now();
function track(path, title) {
  window.goatcounter?.count?.({ path, title, event: true });
}
const newsPath = (kind, item) => `${kind}/${item.url.replace(/^https?:\\/\\/(www\\.)?/, "").replace(/[?#].*$/, "")}`;
const trackNews = (kind, item) => track(newsPath(kind, item), item.ru?.title || item.title);
const toTop = document.getElementById("to-top"), header = document.querySelector("header.site");
let stickyHeight = 0;
const measureSticky = () => {
  const s = getComputedStyle(header);
  stickyHeight = s.position === "sticky" ? parseFloat(s.top) + header.getBoundingClientRect().height : 0;
};
addEventListener("resize", measureSticky);
measureSticky();
/*CODE*/
for (const li of document.querySelectorAll(".items li.item")) {
  const head = li.querySelector("a.head"), url = head.getAttribute("href"), d = PLATE.items[url];
  if (!d) continue;
  const item = { url, title: d.title, summary: d.summary, lang: d.lang, ru: d.ru, tx: d.tx };
  const src = { name: d.src, section: li.dataset.s, lang: d.lang };
  if (state.read.has(url)) li.classList.add("read");
  const flag = reportFlag(item, src);
  if (flag) head.after(flag);
  wirePlate(li, head, item, src, null);
}
// по-сербски латиницей или кириллицей: новый текст плашки переписываем тем же алфавитом, что и страницу
if (PLATE.lang === "sr") {
  let queued = false;
  new MutationObserver(() => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; window.applyScript?.(); });
  }).observe(document.body, { childList: true, subtree: true });  // и окно жалобы — оно в body
}
})();
</script>
<script data-goatcounter="https://vestomat.goatcounter.com/count" async src="https://gc.zgo.at/count.v5.js"
        integrity="sha384-atnOLvQb9t+jTSipvd75X2yginT4PjVbqDdlJAmxMm+wYElFmeR6EmLP5bYeoRVQ" crossorigin="anonymous"></script>"""
SR_HEAD = """<!doctype html><html lang="{lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">{robots}
<meta name="theme-color" content="#ffffff" media="(prefers-color-scheme: light)"><meta name="theme-color" content="#282c35" media="(prefers-color-scheme: dark)">
<title>{title}</title>
<link rel="icon" href="/favicon.ico" sizes="32x32"><link rel="icon" href="/icon.svg" type="image/svg+xml">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Nunito:wght@400;700;900&display=swap">
<style>{style}</style></head><body>{site}<div class="wrap">"""
# время новости — как на главной: «5 min», «3 h», старше суток — дата. Переключатель на странице сюжета — по времени
# (по дням) или по сторонам (разделам)
SR_SCRIPT = """<script>
const now = Date.now();
document.querySelectorAll('time.time').forEach(t => {
  const at = Date.parse(t.getAttribute('datetime')), m = Math.round((now - at) / 60000);
  if (m < 0) return;
  if (m < 60) t.textContent = m + ' MIN';
  else if (m < 24 * 60) t.textContent = Math.floor(m / 60) + ' HOURS';
  else { const d = new Date(at); t.textContent = d.getDate() + '.' + (d.getMonth() + 1) + '.'; }
});
// выделили часть заголовка мышью — это не клик по ссылке
document.addEventListener('click', ev => {
  const a = ev.target.closest('a.head'), sel = getSelection();
  if (a && !sel.isCollapsed && a.contains(sel.anchorNode)) ev.preventDefault();
});
document.querySelectorAll('.wrap .seg button').forEach(b => b.addEventListener('click', () => {
  document.querySelectorAll('.wrap .seg button').forEach(x => x.setAttribute('aria-pressed', x === b));
  document.querySelectorAll('[data-view]').forEach(v => v.hidden = !v.dataset.view.split(' ').includes(b.dataset.show));
  window.resetChips?.();  // другой вид — фильтр разделов снимается
}));
// «По сюжетам»: в свёрнутом сюжете — EP_FIRST свежих новостей из тех, что проходят фильтр разделов (secOn) и поиск
// (qHit), без заголовков дней; «Ещё» раскрывает остальные по дням. Число новостей — сколько проходят. Сюжет, в котором
// не осталось ни одной, прячется; при поиске сюжеты с находками раскрыты
const EP_FIRST = 3;
window.layoutEps = layoutEps;
function layoutEps() {
  const box = document.querySelector('[data-view=eps]');
  if (!box) return;
  const [one, few, many] = box.dataset.forms.split('|');
  const news = n => n + ' ' + (n % 10 === 1 && n % 100 !== 11 ? one : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? few : many);
  box.querySelectorAll('section.ep').forEach(ep => {
    const rows = [...ep.querySelectorAll('li[data-s]')];
    const ok = rows.filter(r => (!window.secOn || window.secOn.has(r.dataset.s)) && (!window.qHit || window.qHit(r)));
    const open = ep.dataset.open === '1' || !!window.qHit;
    rows.forEach(r => r.hidden = true);
    ok.forEach((r, i) => r.hidden = !open && i >= EP_FIRST);
    ep.querySelectorAll('.items').forEach(ul => {
      const any = !!ul.querySelector('li[data-s]:not([hidden])'), h = ul.previousElementSibling;
      ul.hidden = !any;
      if (h && h.matches('h3.group')) h.hidden = !any || !open;
    });
    ep.hidden = !ok.length;
    ep.querySelector('.k').textContent = news(ok.length);
    const more = ep.querySelector('.ep-more');
    more.hidden = ok.length <= EP_FIRST || !!window.qHit;
    more.textContent = open ? box.dataset.less + ' ↑' : box.dataset.more + ' ' + news(ok.length - EP_FIRST) + ' ↓';
  });
}
document.addEventListener('click', ev => {
  const b = ev.target.closest('.ep-more');
  if (!b) return;
  const ep = b.closest('section.ep'), closing = ep.dataset.open === '1';
  ep.dataset.open = closing ? '0' : '1';
  layoutEps();
  if (closing && ep.getBoundingClientRect().top < 0) ep.scrollIntoView();  // свернули длинный — назад к его началу
});
layoutEps();
// фильтр на странице темы — только в виде «По времени» (в «По сторонам» стороны и так колонками), как в общей ленте: «Все» или выбранные разделы. Первый клик по разделу оставляет
// только его, следующие добавляют или убирают; убрали последний — снова «Все»
const chips = document.querySelectorAll('.chips button.chip');
if (chips.length) {
  const ids = [...chips].map(c => c.dataset.s).filter(Boolean);
  let on = new Set(ids);
  const apply = next => {
    on = next.size ? next : new Set(ids);
    const all = on.size === ids.length;
    chips.forEach(c => c.setAttribute('aria-pressed', c.dataset.s ? !all && on.has(c.dataset.s) : all));
    document.querySelectorAll('.items li[data-s]').forEach(r => r.hidden = !on.has(r.dataset.s));
    // день без новостей выбранных разделов — без заголовка
    document.querySelectorAll('[data-view=time] .items').forEach(ul => {
      const h = ul.previousElementSibling, empty = !ul.querySelector('li[data-s]:not([hidden])');
      ul.hidden = empty;
      if (h && h.matches('h3.group')) h.hidden = empty;
    });
    window.secOn = all ? null : on;
    layoutEps();
  };
  window.resetChips = () => { if (on.size !== ids.length) apply(new Set(ids)); };
  chips.forEach(c => c.addEventListener('click', () => {
    const all = on.size === ids.length, s = c.dataset.s;
    if (!s) return apply(new Set(ids));
    if (all) return apply(new Set([s]));
    const next = new Set(on);
    next.has(s) ? next.delete(s) : next.add(s);
    apply(next);
  }));
}
</script>"""

# шапка как на главной: курс, погода и воздух — из /version.json (их пишет build.py), алфавит и поиск — на месте.
# Переводы букв, иконки погоды и уровни воздуха — как в template.html
HEADER_SCRIPT = r"""<script>
(() => {
const CFG = /*CFG*/;
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};
store.set('lang', CFG.lang);  // главная по ссылкам из шапки откроется на языке этой страницы
const C2L = { А:"A",Б:"B",В:"V",Г:"G",Д:"D",Ђ:"Đ",Е:"E",Ж:"Ž",З:"Z",И:"I",Ј:"J",К:"K",Л:"L",Љ:"Lj",М:"M",Н:"N",Њ:"Nj",О:"O",П:"P",Р:"R",С:"S",Т:"T",Ћ:"Ć",У:"U",Ф:"F",Х:"H",Ц:"C",Ч:"Č",Џ:"Dž",Ш:"Š" };
for (const [c, l] of Object.entries(C2L)) C2L[c.toLowerCase()] = l.toLowerCase();
const L2C = {};
for (const [c, l] of Object.entries(C2L)) L2C[l] = c;
Object.assign(L2C, { LJ: "Љ", NJ: "Њ", DŽ: "Џ", Q: "Ку", W: "В", X: "Кс", Y: "И", q: "ку", w: "в", x: "кс", y: "и" });
const toLatin = s => s.replace(/[Ѐ-ӿ]/g, (ch, i) => {
  const l = C2L[ch];
  if (!l) return ch;
  if (l.length === 2 && ch === ch.toUpperCase()) {
    const next = s[i + 1] || "";
    if (next && next === next.toUpperCase() && next !== next.toLowerCase()) return l.toUpperCase();
  }
  return l;
});
const KEEP_LATIN = new Set(["Ctrl", "RSS", "EN", "RU", "SR", "BIRN", "RFE", "RL", "Lat", "Vestomat"]);
const toCyrillic = s => s.replace(/[A-Za-zČĆŽŠĐčćžšđ]+/g, w => KEEP_LATIN.has(w) ? w
  : w.replace(/Lj|LJ|lj|Nj|NJ|nj|Dž|DŽ|dž|[A-Za-zČĆŽŠĐčćžšđ]/g, ch => L2C[ch] ?? ch));
const norm = s => toLatin(s).toLowerCase().replace(/đ/g, "dj").normalize("NFD").replace(/[̀-ͯ]/g, "");

// алфавит: Original — как написали издания, Lat / Ћир — всё латиницей или кириллицей (выбор общий с главной)
let mode = CFG.lang === 'sr' ? store.get('script', 'orig') : 'orig';
const originals = new WeakMap();
const q = document.getElementById('q'), placeholder = q.placeholder;
function applyScript() {
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, { acceptNode: n =>
    n.parentElement.closest('script, style, #lang') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
  for (let n; (n = walk.nextNode());) {
    if (!originals.has(n)) originals.set(n, n.nodeValue);
    const text = originals.get(n);
    // кнопки алфавита — как на главной: кириллицей «Оригинал», в остальных режимах как есть («Ћир» не латинизируем)
    if (n.parentElement.closest('#script')) { n.nodeValue = mode === 'cyr' ? toCyrillic(text) : text; continue; }
    const cyr = (text.match(/[Ѐ-ӿ]/g) || []).length;
    n.nodeValue = mode === 'lat' ? toLatin(text) : mode === 'cyr' && cyr <= text.length / 3 ? toCyrillic(text) : text;
  }
  q.placeholder = mode === 'cyr' ? toCyrillic(placeholder) : placeholder;
  document.querySelectorAll('#script button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.v === mode)));
  if (CFG.lang === 'sr') document.documentElement.lang = mode === 'cyr' ? 'sr-Cyrl' : 'sr-Latn';
}
window.applyScript = applyScript;  // плашки (PLATE_SCRIPT) появляются позже — их текст переписывается тем же алфавитом
document.getElementById('script')?.addEventListener('click', e => {
  const v = e.target.closest('button')?.dataset.v;
  if (v) { mode = v; store.set('script', v); applyScript(); }
});

// курс, погода, воздух и «обновлено» — свежие, из той же сборки, что и главная
const locale = CFG.lang === 'ru' ? 'ru' : 'sr-Latn-RS';
const AQI_LEVELS = [[20, "#50f0e6"], [40, "#50ccaa"], [60, "#f0e641"], [80, "#ff5050"], [100, "#960032"], [Infinity, "#7d2181"]];
function weatherIcon(code, day) {
  if (code <= 1) return day ? "☀️" : "🌙";
  if (code === 2) return day ? "⛅" : "☁️";
  if (code === 3) return "☁️";
  if (code === 45 || code === 48) return "🌫️";
  if ((code >= 71 && code <= 77) || code === 85 || code === 86) return "🌨️";
  if (code >= 95) return "⛈️";
  return "🌧️";
}
function plural(n, [one, few, many]) {
  const m10 = n % 10, m100 = n % 100;
  return m10 === 1 && m100 !== 11 ? one : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? few : many;
}
const el = (tag, attrs, ...kids) => { const x = document.createElement(tag); Object.assign(x, attrs); x.append(...kids); return x; };
fetch('/version.json?t=' + Date.now(), { cache: 'no-store' }).then(r => r.json()).then(v => {
  const info = v.info || {}, parts = [];
  const num = x => new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(x);
  if (info.rates) {
    const day = new Intl.DateTimeFormat(locale, { timeZone: 'Europe/Belgrade', day: 'numeric', month: 'short' })
      .format(new Date(info.rates.date)).replace(/\.$/, '');
    const title = CFG.rateHint + ' ' + day;
    parts.push(el('span', { title }, '€ ' + num(info.rates.EUR), el('span', { className: 'unit' }, ' ' + CFG.din)));
    parts.push(el('span', { title }, '₽ ' + num(info.rates.RUB), el('span', { className: 'unit' }, ' ' + CFG.din)));
  }
  if (info.weather) {
    const t = Math.round(info.weather.temp);
    parts.push(el('span', {}, `${CFG.city} ${t > 0 ? '+' : ''}${t}° ${weatherIcon(info.weather.code, info.weather.day)}`));
  }
  if (info.air) {
    const level = AQI_LEVELS.findIndex(([max]) => info.air.aqi < max);
    const dot = el('span', { className: 'dot' });
    dot.style.background = AQI_LEVELS[level][1];
    parts.push(el('span', { title: `${CFG.airHint}: ${Math.round(info.air.aqi)}, PM2.5 ${Math.round(info.air.pm25)} µg/m³` },
      `${CFG.air}: ${CFG.aqi[level]}`, dot));
  }
  document.getElementById('info').replaceChildren(...parts.flatMap((p, i) => i ? [' · ', p] : [p]));
  if (v.generated) {
    const time = new Intl.DateTimeFormat(locale, { timeZone: 'Europe/Belgrade', hour: '2-digit', minute: '2-digit' }).format(new Date(v.generated));
    document.getElementById('updated').replaceChildren(el('b', {}, 'Vestomat'),
      ` · ${CFG.updated} ${time}` + (v.outlets ? ` · ${v.outlets} ${plural(v.outlets, CFG.outlets)}` : ''));
  }
  applyScript();
}).catch(() => {});

// поиск — по новостям этой страницы: лишние строки, дни, стороны и темы прячутся
const qInput = document.getElementById('q'), qClear = document.getElementById('q-clear');
const hit = (node, q) => node && norm(node.textContent).includes(q);
function search() {
  const q = norm(qInput.value.trim());
  qClear.hidden = !qInput.value;
  document.querySelectorAll('.wrap .items li').forEach(li => li.hidden = !!q && !hit(li, q));
  document.querySelectorAll('.wrap article.story').forEach(a => {
    const title = q && hit(a.querySelector('h2'), q);
    if (title) a.querySelectorAll('li').forEach(li => li.hidden = false);
    a.hidden = !!q && !title && !a.querySelector('li:not([hidden])');
  });
  document.querySelectorAll('.wrap details.more').forEach(d => d.open = !!q);
  document.querySelectorAll('.wrap section.col').forEach(s => s.hidden = !!q && !s.querySelector('li:not([hidden])'));
  document.querySelectorAll('.wrap h3.group').forEach(h => {
    const ul = h.nextElementSibling;
    if (ul && ul.tagName === 'UL') h.hidden = !!q && !ul.querySelector('li:not([hidden])');
  });
  window.qHit = q ? (li => hit(li, q)) : null;  // «По сюжетам» раскладывает свои новости сам (layoutEps)
  if (window.layoutEps) layoutEps();
}
qInput.addEventListener('input', search);
qInput.addEventListener('keydown', e => { if (e.key === 'Escape' && qInput.value) { qInput.value = ''; search(); } });
qClear.addEventListener('click', () => { qInput.value = ''; search(); qInput.focus(); });
if (qInput.value) search();
// ↑ — как на главной: на телефоне шапка не липнет, и кнопка появляется, когда шапка уехала за верх экрана
const toTop = document.getElementById('to-top'), header = document.querySelector('header.site');
toTop.addEventListener('click', () => scrollTo({ top: 0, behavior: 'smooth' }));
const onScroll = () => { toTop.hidden = getComputedStyle(header).position === 'sticky' || header.getBoundingClientRect().bottom > 0; };
addEventListener('scroll', onScroll, { passive: true });
addEventListener('resize', onScroll);
onScroll();
applyScript();
})();
</script>"""


# тексты страниц тем на двух языках: /sr/plot/ — сербский (заголовки новостей оригинальные), /ru/plot/ — русский
# (заголовок сюжета — тот же, что на /plot/, новости — в переводе, как на /ru/)
READER = {
    "sr": {
        "dir": SR_PAGE_DIR, "html_lang": "sr-Latn", "home": "/", "news": SR_NEWS, "outlets": SR_OUTLETS,
        "title": "Teme dana", "lead": "O čemu piše najviše medija", "site": "Srbija: vesti",
        "views": ("Mediji", "Sve vesti", "Teme"), "lang_names": ("Srpski", "Русский"), "search": "Pretraga", "to_top": "Na vrh",
        "info": {"din": "din", "city": "Beograd", "air": "vazduh", "rateHint": "Srednji kurs NBS za",
                 "airHint": "Evropski indeks kvaliteta vazduha", "updated": "ažurirano", "outlets": SR_OUTLETS,
                 "aqi": ["dobar", "prihvatljiv", "umeren", "loš", "veoma loš", "izuzetno loš"]}, "updated": "ažurirano", "at": "u",
        "since": "od", "all": "Sve", "page": "Stranica teme", "wrote": "Pisali su:", "silent": "nisu pisali", "kicker": "Kako o tome pišu u Srbiji",
        "card_foot": "Jedna vest očima različitih medija", "share": "Podeli",
        "others": "Ostali mediji:", "nth": "tema dana", "last": "poslednja", "by_time": "Po vremenu",
        "by_side": "Po stranama", "by_ep": "Po događajima", "more": "Još", "less": "Skupi", "prev": "Prethodna tema", "next": "Sledeća tema",
        "none": "Još nema tema.", "min": "min", "h": "h",
        "arhiv": "Arhiva tema", "arhiv_lead": "Teme dana — sve teme koje su tog dana bile među glavnim",
        "day_lead": "sve teme koje su tog dana bile među glavnim", "day_going": "dan još traje, lista se dopunjava",
        "that_day": "tog dana", "prev_day": "Prethodni dan", "next_day": "Sledeći dan", "to_arhiv": "Arhiva po danima",
        "in_days": "Među temama dana:", "live": "Tema se još prati, ali trenutno nije među glavnim.",
        "find": "Pronađi temu: dizel, Čupić, REM…", "found_none": "Ništa nije pronađeno", "live_now": "o temi se još piše",
        "notfound": "Ove teme nema u arhivi", "notfound_lead": "Možda je adresa netačna. Teme po danima su u arhivi.",
        "months_nom": ["Januar", "Februar", "Mart", "April", "Maj", "Jun", "Jul", "Avgust", "Septembar", "Oktobar",
                       "Novembar", "Decembar"],
        "days": ["ponedeljak", "utorak", "sreda", "četvrtak", "petak", "subota", "nedelja"],
        "months": ["januara", "februara", "marta", "aprila", "maja", "juna", "jula", "avgusta", "septembra",
                   "oktobra", "novembra", "decembra"],
    },
    "ru": {
        "dir": ROOT / "site" / "ru" / "plot", "html_lang": "ru", "home": "/ru/", "news": NEWS, "outlets": OUTLETS,
        "title": "Темы дня", "lead": "О чём пишет больше всего изданий", "site": "Сербия: новости",
        "views": ("Издания", "Лента", "Темы"), "lang_names": ("Srpski", "Русский"), "search": "Поиск", "to_top": "Наверх",
        "info": {"din": "дин", "city": "Белград", "air": "воздух", "rateHint": "Средний курс Народного банка Сербии на",
                 "airHint": "Европейский индекс качества воздуха", "updated": "обновлено", "outlets": OUTLETS,
                 "aqi": ["хороший", "приемлемый", "умеренный", "плохой", "очень плохой", "крайне плохой"]}, "updated": "обновлено", "at": "в",
        "since": "с", "all": "Все", "page": "Страница темы", "wrote": "Писали:", "silent": "не писали", "kicker": "Как об этом пишут в Сербии",
        "card_foot": "Одна новость глазами разных изданий", "share": "Поделиться",
        "others": "Остальные издания:", "nth": "тема дня", "last": "последняя", "by_time": "По времени",
        "by_side": "По сторонам", "by_ep": "По сюжетам", "more": "Ещё", "less": "Свернуть", "prev": "Предыдущая тема", "next": "Следующая тема",
        "none": "Тем пока нет.", "min": "мин", "h": "ч",
        "arhiv": "Архив тем", "arhiv_lead": "Темы дня — все темы, которые за день побывали среди главных",
        "day_lead": "все темы, которые за день побывали среди главных", "day_going": "день ещё идёт, список пополняется",
        "that_day": "за день", "prev_day": "Предыдущий день", "next_day": "Следующий день", "to_arhiv": "Архив по дням",
        "in_days": "В темах дня:", "live": "Тему ещё пишут, но сейчас её нет среди главных.",
        "find": "Найти тему: дизель, Чупич, REM…", "found_none": "Ничего не нашлось", "live_now": "тему ещё пишут",
        "notfound": "Такой темы в архиве нет", "notfound_lead": "Возможно, адрес неточный. Темы по дням — в архиве.",
        "months_nom": ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь",
                       "Ноябрь", "Декабрь"],
        "days": ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"],
        "months": ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
                   "ноября", "декабря"],
    },
}
SITE_URL = "https://vestomat.rs"
THEMES_FILE = ROOT / "site" / "themes.json"


def _when(state: dict, u: str) -> str:
    return state["items"][u].get("published", state["items"][u]["seen"])


def _unit(v: np.ndarray) -> np.ndarray:
    return v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-9)


def typical_of(vectors: dict, urls: list[str], n: int) -> list[str]:
    """n новостей, больше всех похожих на остальные (из не больше 400 — равномерно)."""
    pool = [u for u in urls[::max(len(urls) // 400, 1)] if u in vectors]
    if len(pool) <= n:
        return pool
    v = _unit(np.stack([vectors[u] for u in pool]).astype(np.float32))
    return [pool[i] for i in np.argsort(-(v @ v.mean(axis=0)))[:n]]


def _episode_line(state: dict, u: str) -> str:
    return f"{_when(state, u)[:10]} {stories.text_of(state['items'][u])}"


def plan_episodes(state: dict, sid: str, ask) -> list[dict]:
    """Эпизоды темы от модели (EPISODE_PROMPT) по выборке заголовков: [{"id", "ru", "sr", "about"}]."""
    urls = sorted(state["stories"][sid]["urls"], key=lambda u: _when(state, u))
    last = datetime.fromisoformat(_when(state, urls[-1]))
    recent = [u for u in urls if last - datetime.fromisoformat(_when(state, u)) <= EPISODE_RECENT]
    picked = urls[::max(len(urls) // EPISODE_PLAN, 1)] + recent[::max(len(recent) // EPISODE_PLAN_RECENT, 1)]
    picked = sorted(set(picked), key=lambda u: _when(state, u))
    content = json.dumps({"theme": state.get("names", {}).get(sid, ""), "count": len(urls),
                          "news": list(dict.fromkeys(_episode_line(state, u) for u in picked))}, ensure_ascii=False)
    answer, _ = ask(EPISODE_PROMPT, content, EPISODE_SCHEMA, EPISODE_EFFORT)
    eps = _episodes_of(answer)
    if len(eps) < 2:
        raise ValueError(f"эпизодов {len(eps)}")
    return eps


def _episodes_of(answer: dict) -> list[dict]:
    eps, seen = [], set()
    for x in answer["episodes"]:
        ru = stories.clean_name(x.get("ru", ""))
        if ru and x["id"] not in seen:
            seen.add(x["id"])
            eps.append({"id": x["id"], "ru": ru, "sr": stories.clean_name(x.get("sr", "")) or ru,
                        "about": " ".join(x.get("about", "").split())})
    return eps


def more_episodes(state: dict, sid: str, stored: dict, ask) -> int:
    """Новые эпизоды большой темы из новостей «ни к одному» (EPISODE_MORE_PROMPT) — к прежним, те не трогаем. Меняет stored;
    возвращает, сколько добавлено."""
    none = set(stored["none"])
    urls = sorted((u for u in state["stories"][sid]["urls"] if state["items"][u]["n"] in none), key=lambda u: _when(state, u))
    picked = urls[::max(len(urls) // (EPISODE_PLAN + EPISODE_PLAN_RECENT), 1)]
    content = json.dumps({"theme": state.get("names", {}).get(sid, ""),
                          "episodes": [{"ru": ep["ru"], "about": ep["about"]} for ep in stored["eps"]],
                          "news": list(dict.fromkeys(_episode_line(state, u) for u in picked))}, ensure_ascii=False)
    answer, _ = ask(EPISODE_MORE_PROMPT, content, EPISODE_SCHEMA, EPISODE_EFFORT)
    first = max((int(ep["id"][1:]) for ep in stored["eps"] if ep["id"][1:].isdigit()), default=-1) + 1
    room = max(EPISODES_MAX - len(stored["eps"]), 0)
    new = [{**ep, "id": f"E{first + k}"} for k, ep in enumerate(_episodes_of(answer)[:room])]
    if new:
        got = assign_episodes(state, sid, new, urls, ask, EPISODE_WORKERS)
        new = [{**ep, "ns": ns} for ep in new if (ns := sorted(n for n, e in got.items() if e == ep["id"]))]
        stored["eps"] = stored["eps"] + new
        none -= {n for ep in new for n in ep["ns"]}
    stored["none"] = sorted(none)
    stored["none_at"] = len(none)
    return len(new)


def assign_episodes(state: dict, sid: str, eps: list[dict], urls: list[str], ask, workers: int = 1) -> dict[int, str]:
    """К какому эпизоду каждая новость (EPISODE_ASSIGN_PROMPT): {номер новости: id эпизода или "new"}. Пачками по
    EPISODE_CHUNK, до workers запросов сразу. Пачка без ответа — её новостей нет в итоге (отнесём в следующей сборке)."""
    from concurrent.futures import ThreadPoolExecutor

    ids = {ep["id"] for ep in eps}
    known = {state["items"][u]["n"] for u in urls}
    episodes_ = [{"id": ep["id"], "ru": ep["ru"], "about": ep["about"]} for ep in eps]

    def one(chunk: list[str]) -> dict[int, str]:
        content = json.dumps({"theme": state.get("names", {}).get(sid, ""), "episodes": episodes_, "news": [
            {"id": f"N{state['items'][u]['n']}", "date": _when(state, u)[:10], "text": stories.text_of(state["items"][u])}
            for u in chunk]}, ensure_ascii=False)
        try:
            answer, _ = ask(EPISODE_ASSIGN_PROMPT, content, EPISODE_ASSIGN_SCHEMA, EPISODE_EFFORT)
        except SpendStop:  # не сохранять эпизоды без новостей: остаются прежние
            raise
        except Exception as exc:  # noqa: BLE001
            print(f"Сюжеты: эпизоды {sid} — пачка не отнесена: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
            return {}
        out = {}
        for x in answer["a"]:
            n = x["id"][1:]
            if n.isdigit() and int(n) in known:
                out[int(n)] = x["e"] if x["e"] in ids else "new"
        return out

    chunks = [urls[k:k + EPISODE_CHUNK] for k in range(0, len(urls), EPISODE_CHUNK)]
    got = {}
    with ThreadPoolExecutor(max(1, min(workers, len(chunks)))) as pool:
        for part in pool.map(one, chunks):
            got.update(part)
    return got


def name_episodes(state: dict, vectors: dict, ask, sids: list[str]) -> int:
    """Эпизоды больших тем страницы (EPISODES_FROM). Заново (plan_episodes и все новости — assign_episodes) — если
    эпизодов ещё нет, они старого вида (k-means до 08.12), тема выросла в EPISODES_REDO раза или новостей «ни к
    одному» набралось EPISODE_NEW; иначе к эпизодам относятся только новые новости. Возвращает, сколько тем делили заново."""
    store = state.setdefault("episodes", {})
    redone = 0
    for sid in sids:
        urls = state["stories"][sid]["urls"]
        if len(urls) < EPISODES_FROM:
            continue
        stored = store.get(sid)
        none = set(stored.get("none", [])) if stored else set()
        # «ни к одному» считаем только с прошлой сборки эпизодов: сразу после неё их бывает 4% (104 в теме выборов),
        # и порог заставлял бы делить заново каждую сборку
        fresh = not stored or "about" not in stored["eps"][0]
        whole = len(urls) < EPISODES_WHOLE
        if (fresh or whole and len(urls) >= stored["size"] * EPISODES_REDO
                or len(none) - stored.get("none_at", len(none)) >= max(EPISODE_NEW[0], EPISODE_NEW[1] * len(urls))):
            # пересборка — разовый расход на весь размер темы: начинаем, только если она влезает в остаток дня,
            # и тогда доводим до конца, предохранитель её не обрывает (spend.finishing)
            cost = (-(-(len(urls) if fresh or whole else len(none)) // EPISODE_CHUNK) + 1) * EPISODE_CALL_USD
            spend = getattr(ask, "spend", None)
            room = spend.left("эпизоды") if spend else float("inf")
            if cost <= room and not (fresh or whole):
                added = more_episodes(state, sid, stored, ask)
                print(f"Сюжеты: эпизоды {sid} — новых к прежним: {added}", file=sys.stderr)
                none = set(stored["none"])
            elif cost <= room:
                if spend:
                    spend.finishing.add("эпизоды")
                try:
                    eps = plan_episodes(state, sid, ask)
                    got = assign_episodes(state, sid, eps, urls, ask, EPISODE_WORKERS)
                finally:
                    if spend:
                        spend.finishing.discard("эпизоды")
                store[sid] = {"size": len(urls), "eps": [{**ep, "ns": sorted(n for n, e in got.items() if e == ep["id"])} for ep in eps],
                              "none": sorted(n for n, e in got.items() if e == "new")}
                store[sid]["none_at"] = len(store[sid]["none"])
                redone += 1
                continue
            else:
                print(f"Сюжеты: эпизоды {sid} заново отложены — ≈${cost:.2f}, а до порога осталось ${max(room, 0):.2f}", file=sys.stderr)
            if fresh:  # относить новые новости не к чему
                continue
        placed = {n for ep in stored["eps"] for n in ep["ns"]} | none
        late = [u for u in urls if state["items"][u]["n"] not in placed][-EPISODE_CHUNK:]
        if not late:
            continue
        got = assign_episodes(state, sid, stored["eps"], late, ask)
        for ep in stored["eps"]:
            ep["ns"] = sorted(set(ep["ns"]) | {n for n, e in got.items() if e == ep["id"]})
        stored["none"] = sorted(none | {n for n, e in got.items() if e == "new"})
    return redone


def episodes(state: dict, vectors: dict, sid: str) -> list[tuple[dict, list[str]]]:
    """Эпизоды темы для страницы: [(эпизод с ru и sr, его новости)], самые горячие сверху — как темы на главной
    (stories.heat): каждое издание даёт очко за свою последнюю новость в эпизоде, очко вдвое тает за 12 часов. Так
    наверху то, о чём много изданий пишут сейчас, а одна запоздалая новость старый эпизод не поднимает. Новости ни
    к одному эпизоду (и ещё не отнесённые) — «Другое», последним. Эпизодов нет — []."""
    stored = state.get("episodes", {}).get(sid)
    urls = state["stories"][sid]["urls"]
    if not stored or len(urls) < EPISODES_FROM:
        return []
    of = {n: k for k, ep in enumerate(stored["eps"]) for n in ep["ns"]}
    members = [[] for _ in stored["eps"]]
    other = []
    for u in urls:
        k = of.get(state["items"][u]["n"])
        (members[k] if k is not None else other).append(u)
    out = [(ep, sorted(m, key=lambda u: _when(state, u))) for ep, m in zip(stored["eps"], members) if m]
    now = datetime.fromisoformat(state.get("built") or datetime.now(timezone.utc).isoformat())

    def hotness(members: list[str]) -> float:
        latest = {}
        for u in members:
            latest[state["items"][u]["source"]] = max(latest.get(state["items"][u]["source"], ""), _when(state, u))
        return sum(0.5 ** ((now - datetime.fromisoformat(t)) / stories.HEAT_HALF_LIFE) for t in latest.values())
    out.sort(key=lambda em: (hotness(em[1]), _when(state, em[1][-1])), reverse=True)
    if other:
        out.append((EPISODE_OTHER, sorted(other, key=lambda u: _when(state, u))))
    return out


ARHIV_STYLE = """.dtop{list-style:none;margin:18px 0 0;padding:0;max-width:880px}
.dtop li{display:flex;gap:10px;padding:12px 0;border-bottom:1.5px solid var(--soft)}
.dtop .rank{padding-top:1px}.dtop a{font-weight:700;font-size:17px;color:var(--strong);text-decoration:none}
.dtop a:hover{text-decoration:underline}.dtop .meta{margin:2px 0 0}
.dlist{list-style:none;margin:0;padding:0;max-width:880px}.dlist li{padding:5px 0}
.dlist a{font-weight:700;color:var(--strong);text-decoration:none}.dlist a:hover{text-decoration:underline}
.dlist .first{color:var(--muted);font-size:14px}
.sum{max-width:880px;font-size:17px;line-height:1.5;margin:10px 0 14px}
.indays a{color:var(--muted);font-weight:700}
.to-arhiv{margin:28px 0 0;font-size:14px;font-weight:700}.to-arhiv a{color:var(--muted);text-decoration:none}
.arh-q{width:100%;max-width:880px;margin:6px 0 4px;padding:10px 16px;border:1.5px solid var(--soft);border-radius:22px;
background:var(--bg);color:var(--text);font:inherit;font-size:16px}.arh-q:focus{outline:none;border-color:var(--hover)}
.dtop .snip{margin:4px 0 0;font-size:14px;color:var(--text)}
"""

# поиск по архиву тем (index_entry): всё — латиницей без диакритики, так «Чупич», «Čupić» и «Чупић» — одно слово;
# каждое слово запроса должно найтись в названиях или итоге, совпадения в названии — выше, дальше — свежие
ARHIV_SEARCH = r"""<script>
(() => {
const C = /*CFG*/, q = document.getElementById('arh-q'), res = document.getElementById('arh-res'), days = document.getElementById('arh-days');
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const count = (n, f) => n + ' ' + (n % 10 === 1 && n % 100 !== 11 ? f[0] : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? f[1] : f[2]);
const T = {а:'a',б:'b',в:'v',г:'g',д:'d',ђ:'dj',е:'e',ё:'e',ж:'z',з:'z',и:'i',й:'j',ј:'j',к:'k',л:'l',љ:'lj',м:'m',н:'n',њ:'nj',о:'o',п:'p',р:'r',с:'s',т:'t',ћ:'c',у:'u',ф:'f',х:'h',ц:'c',ч:'c',џ:'dz',ш:'s',щ:'s',ъ:'',ы:'y',ь:'',э:'e',ю:'ju',я:'ja',đ:'dj'};
const norm = s => String(s || '').toLowerCase().replace(/./g, c => T[c] ?? c)
  .normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9]+/g, ' ');
const date = (a, b) => { const d = x => x.slice(8) + '.' + x.slice(5, 7) + '.'; return (a === b ? d(b) : d(a) + '–' + d(b)) + b.slice(0, 4); };
let rows = null;
async function load() {
  if (rows) return rows;
  const get = f => fetch('/arhiv/idx/' + f + '.json').then(r => r.ok ? r.json() : []).catch(() => []);
  const months = await get('months');
  const parts = await Promise.all(['live', ...months].map(get));
  const seen = new Set();
  rows = parts.flatMap((p, i) => p.map(r => ({...r, live: i === 0}))).filter(r => !seen.has(r.k) && seen.add(r.k));
  rows.forEach(r => { r.hn = ' ' + norm(r.ru + ' ' + r.sr); r.hs = ' ' + norm((r.s && r.s.ru || '') + ' ' + (r.s && r.s.sr || '')); });
  return rows;
}
let timer;
async function search() {
  const text = q.value.trim(), words = norm(text).split(' ').filter(w => w.length >= 2);
  history.replaceState(null, '', text ? '?q=' + encodeURIComponent(text) : location.pathname);
  if (!words.length) { res.hidden = true; days.hidden = false; return; }
  const all = await load();
  if (q.value.trim() !== text) return;
  const found = [];
  for (const r of all) {
    let score = 0, ok = true;
    for (const w of words) {
      if (r.hn.includes(' ' + w)) score += 3; else if (r.hn.includes(w)) score += 2;
      else if (r.hs.includes(w)) score += 1; else { ok = false; break; }
    }
    if (ok) found.push([score, r]);
  }
  found.sort((x, y) => y[0] - x[0] || (y[1].b > x[1].b ? 1 : y[1].b < x[1].b ? -1 : 0));
  days.hidden = true; res.hidden = false;
  res.innerHTML = found.length ? '<ol class="dtop">' + found.slice(0, 60).map(([, r]) => {
    const name = C.lang === 'sr' ? (r.sr || r.ru) : r.ru, sum = r.s && r.s[C.lang];
    return '<li><div><a href="/' + C.lang + '/arhiv/tema/#' + esc(r.k) + '">' + esc(name) + '</a><p class="meta">' + count(r.n, C.news) + ' · '
      + date(r.a, r.b) + (r.live ? ' · ' + esc(C.live_now) : '') + '</p>' + (sum ? '<p class="snip">' + esc(sum) + '</p>' : '') + '</div></li>';
  }).join('') + '</ol>' : '<p class="lead">' + esc(C.found_none) + '</p>';
}
q.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(search, 150); });
q.addEventListener('focus', load, {once: true});
const start = new URLSearchParams(location.search).get('q');
if (start) { q.value = start; search(); }
})();
</script>"""

# архивная страница темы — одна на все темы: данные — /arhiv/t/<адрес>.json (archive_gone, write_arhiv), разметка —
# как у страницы темы (строки «время · издание заголовок», по дням)
ARHIV_VIEW = r"""<script>
(async () => {
const C = /*CFG*/, box = document.getElementById('arh');
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const count = (n, f) => n + ' ' + (n % 10 === 1 && n % 100 !== 11 ? f[0] : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? f[1] : f[2]);
const parts = iso => { const p = {}; new Intl.DateTimeFormat('en-US', {timeZone: 'Europe/Belgrade', year: 'numeric', month: '2-digit',
  day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', weekday: 'short'}).formatToParts(new Date(iso)).forEach(x => p[x.type] = x.value); return p; };
const wd = {Mon: 0, Tue: 1, Wed: 2, Thu: 3, Fri: 4, Sat: 5, Sun: 6};
const dayName = p => { const d = C.days[wd[p.weekday]], m = C.months[+p.month - 1]; return d[0].toUpperCase() + d.slice(1) + ', ' + (+p.day) + (C.lang === 'sr' ? '. ' : ' ') + m; };
const short = iso => { const p = parts(iso); return p.day + '.' + p.month + '.'; };
document.querySelectorAll('#lang a').forEach(a => a.href = a.getAttribute('href').split('#')[0] + location.hash);
async function resolve(k) {
  for (let i = 0; i < 8 && /^[a-z0-9-]+$/.test(k); i++) {
    let r; try { r = await fetch('/arhiv/t/' + k + '.json'); } catch (e) { return null; }
    if (!r.ok) return null;
    const d = await r.json();
    if (d.to || d.see) { k = d.to || d.see; continue; }
    return d;
  }
  return null;
}
const d = await resolve(decodeURIComponent(location.hash.slice(1)));
if (d && d.page) { location.replace('/' + C.lang + '/plot/' + d.page + '/'); return; }
if (!d) { box.innerHTML = '<h1>' + esc(C.notfound) + '</h1><p class="lead">' + esc(C.notfound_lead) + '</p><p class="to-arhiv"><a href="/' + C.lang + '/arhiv/">' + esc(C.to_arhiv) + ' →</a></p>'; return; }
const title = C.lang === 'sr' ? (d.sr || d.ru) : d.ru;
document.title = title + ' — Vestomat';
const news = d.news.slice().reverse();
const outlets = new Set(news.map(n => n[1])).size, wrote = new Set(news.map(n => n[2]));
const dot = s => '<span class="dot" style="background:var(--c-' + esc(s) + ')"></span>';
const side = c => wrote.has(c) ? '<span>' + dot(c) + esc(C.camps[c] || c) + '</span>' : '<span class="none">' + dot(c) + esc(C.camps[c] || c) + ': ' + esc(C.silent) + '</span>';
const sides = C.core.map(side); let pairs = '';
for (let i = 0; i < sides.length; i += 2) pairs += '<span class="pair">' + sides.slice(i, i + 2).join('') + '</span>';
const others = [...wrote].filter(c => !C.core.includes(c)).map(c => esc(C.camps[c] || c));
const first = short(d.news[0][0]), last = short(d.news[d.news.length - 1][0]);
let html = '<a class="back" href="/' + C.lang + '/arhiv/">← ' + esc(C.arhiv) + '</a><h1>' + esc(title) + '</h1>'
  + '<p class="meta">' + count(news.length, C.news) + ' · ' + count(outlets, C.outlets) + ' · ' + (first === last ? first : first + '–' + last) + '</p>';
if (d.summary && d.summary[C.lang]) html += '<p class="sum">' + esc(d.summary[C.lang]) + '</p>';
else if (d.live) html += '<p class="lead">' + esc(C.live) + '</p>';
if (d.days && d.days.length) html += '<p class="meta indays">' + esc(C.in_days) + ' ' + d.days.map(x => '<a href="/' + C.lang + '/arhiv/' + x + '/">' + x.slice(8) + '.' + x.slice(5, 7) + '.</a>').join(', ') + '</p>';
html += '<p class="cov"><span class="what">' + esc(C.wrote) + '</span><span class="sides">' + pairs + '</span>'
  + (others.length ? '<span class="rest">' + esc(C.others) + ' ' + others.join(' · ') + '</span>' : '') + '</p><div class="narrow">';
let cur = null;
for (const [when, source, section, ru, orig, url] of news) {
  const p = parts(when), day = dayName(p);
  if (day !== cur) { html += (cur ? '</ul>' : '') + '<h3 class="group">' + esc(day) + '</h3><ul class="items">'; cur = day; }
  html += '<li class="item" data-s="' + esc(section) + '"><div class="row"><time class="time" datetime="' + esc(when) + '">' + p.hour + ':' + p.minute
    + '</time><a class="head" href="' + esc(url) + '" target="_blank" rel="noopener"><span class="src">' + dot(section) + esc(source) + '</span>'
    + esc(C.lang === 'sr' ? (orig || ru) : ru) + '</a></div></li>';
}
box.innerHTML = html + (cur ? '</ul>' : '') + '</div>';
})();
</script>"""


def write_arhiv(state: dict, shown: list[str]) -> list[dict]:
    """Данные архива для сайта: ветка (ARHIV_DIR) — в site/arhiv/, поверх — записи живых тем, бывших в топе: тема
    страницы — {"page": адрес} (404.html отправит на её страницу), остальные — целиком, с "live". Возвращает дни
    для страниц дней: [{"day", "themes"}], последний — сегодняшний, из state["top"]."""
    import shutil

    if ARHIV_DIR.is_dir():
        shutil.copytree(ARHIV_DIR, ARHIV_SITE, ignore=shutil.ignore_patterns(".git", "*.md"), dirs_exist_ok=True)
    on_page = set(shown)
    live = []
    for sid in state.get("paged", {}):
        if sid not in state["stories"]:
            continue
        key = arhiv_key(state, sid)
        record = theme_record(state, sid)
        _arhiv_write(ARHIV_SITE / "t" / f"{key}.json", {"page": key} if sid in on_page else {**record, "live": True})
        if key != sid:
            _arhiv_write(ARHIV_SITE / "t" / f"{sid}.json", {"see": key})
        live.append(index_entry(record))
    # поиск: живые темы — отдельным файлом, месяцы архива — списком, от новых к старым
    _arhiv_write(ARHIV_SITE / "idx" / "live.json", live)
    months = sorted((p.stem for p in (ARHIV_SITE / "idx").glob("????-??.json")), reverse=True)
    _arhiv_write(ARHIV_SITE / "idx" / "months.json", months)
    days = []
    for path in sorted((ARHIV_DIR / "dni").glob("*.json")) if (ARHIV_DIR / "dni").is_dir() else []:
        try:
            days.append(json.loads(path.read_text("utf-8")))
        except ValueError:
            continue
    today = datetime.fromisoformat(state.get("built") or datetime.now(timezone.utc).isoformat()).astimezone(LOCAL_TZ).date().isoformat()
    if state.get("top", {}).get(today) and not any(d["day"] == today for d in days):
        days.append({"day": today, "themes": day_top(state, today), "going": True})
    return days


def arhiv_pages(state: dict, lang: str, L: dict, head, script: str, shown: list[str], days: list[dict]) -> None:
    """/{lang}/arhiv/ — дни по месяцам, /{lang}/arhiv/<день>/ — темы дня, /{lang}/arhiv/tema/ — архивная тема (ARHIV_VIEW).
    Ссылка темы дня — на её страницу, если тема сейчас в топе, иначе — на архивную."""
    e = html.escape
    root = ROOT / "site" / lang / "arhiv"
    page_slug = {sid: arhiv_key(state, sid) for sid in shown}

    def link(t: dict) -> str:
        sid = t["sid"] if t["sid"] in state["stories"] else ""
        return f'/{lang}/plot/{page_slug[sid]}/' if sid in page_slug else f'/{lang}/arhiv/tema/#{t["slug"]}'

    def long_day(day: str) -> str:
        d = datetime.fromisoformat(day).date()
        return (f"{L['days'][d.weekday()].capitalize()}, {d.day} {L['months'][d.month - 1]} {d.year}" if lang == "ru" else
                f"{L['days'][d.weekday()].capitalize()}, {d.day}. {L['months'][d.month - 1]} {d.year}.")

    def name(t: dict) -> str:
        """Сербского названия в записи дня может не быть (тема ушла из топа до архива) — тогда переведённое позже:
        из paged или из записи темы в архиве"""
        if lang == "ru":
            return t["ru"]
        if sr := t.get("sr") or state.get("paged", {}).get(t["sid"], {}).get("sr"):
            return sr
        try:
            return json.loads((ARHIV_DIR / "t" / f"{t['slug']}.json").read_text("utf-8")).get("sr") or t["ru"]
        except (OSError, ValueError):
            return t["ru"]

    for k, d in enumerate(days):
        items = "".join(
            f'<li><span class="rank">{n}</span><div><a href="{e(link(t))}">{e(name(t))}</a><p class="meta">'
            f'{count(t["news"], *L["news"])} · {count(t["outlets"], *L["outlets"])} {L["that_day"]}</p></div></li>'
            for n, t in enumerate(d["themes"], 1))
        prev = f'<a href="../{days[k - 1]["day"]}/">← {L["prev_day"]}</a>' if k else "<span></span>"
        after = f'<a href="../{days[k + 1]["day"]}/">{L["next_day"]} →</a>' if k + 1 < len(days) else "<span></span>"
        going = f' · {L["day_going"]}' if d.get("going") else ""
        out = root / d["day"]
        out.mkdir(parents=True, exist_ok=True)
        (out / "index.html").write_text(f"""{head(f"{L['title']}: {long_day(d['day'])} — Vestomat", f"{d['day']}/", base="arhiv", index=not d.get("going"))}
<a class="back" href="/{lang}/arhiv/">← {L["arhiv"]}</a>
<h1>{L["title"]}</h1>
<p class="lead">{e(long_day(d["day"]))} · {L["day_lead"]}{going}</p>
<ol class="dtop">{items}</ol>
<nav class="nav">{prev}{after}</nav>
</div>{script}</body></html>""", "utf-8")
    by_month = {}
    for d in reversed(days):
        by_month.setdefault(d["day"][:7], []).append(d)
    months = "".join(
        f'<h3 class="group">{L["months_nom"][int(m[5:]) - 1]} {m[:4]}</h3><ul class="dlist">' + "".join(
            f'<li><a href="{d["day"]}/">{e(long_day(d["day"]).split(", ", 1)[1].rsplit(" ", 1)[0])}, '
            f'{L["days"][datetime.fromisoformat(d["day"]).weekday()]}</a>'
            + (f' <span class="first">— {e(name(d["themes"][0]))}</span>' if d["themes"] else "") + '</li>' for d in ds)
        + '</ul>' for m, ds in by_month.items())
    root.mkdir(parents=True, exist_ok=True)
    search_cfg = {"lang": lang, "news": L["news"], **{k: L[k] for k in ("found_none", "live_now")}}
    (root / "index.html").write_text(f"""{head(f"{L['arhiv']} — Vestomat", "", base="arhiv", index=True)}
<a class="back" href="/{lang}/plot/">← {L["title"]}</a>
<h1>{L["arhiv"]}</h1>
<p class="lead">{L["arhiv_lead"]}</p>
<input class="arh-q" id="arh-q" type="search" autocomplete="off" placeholder="{e(L["find"])}" aria-label="{e(L["find"])}">
<div id="arh-res" hidden></div>
<div id="arh-days">{months or f"<p>{L['none']}</p>"}</div>
</div>{ARHIV_SEARCH.replace("/*CFG*/", json.dumps(search_cfg, ensure_ascii=False).replace("</", "<\\/"))}{script}</body></html>""", "utf-8")
    config = json.loads(SOURCES_FILE.read_text("utf-8"))
    cfg = {"lang": lang, "news": L["news"], "outlets": L["outlets"], "days": L["days"], "months": L["months"],
           "core": [c for c in SR_SPECTRUM if any(s["id"] == c for s in config["sections"])],
           "camps": {s["id"]: s["title"] if lang == "sr" else s.get("title_ru", s["title"]) for s in config["sections"]},
           **{k: L[k] for k in ("arhiv", "to_arhiv", "notfound", "notfound_lead", "live", "in_days", "wrote", "silent", "others")}}
    (root / "tema").mkdir(exist_ok=True)
    (root / "tema" / "index.html").write_text(f"""{head(f"{L['arhiv']} — Vestomat", "tema/", base="arhiv")}
<div id="arh"></div>
</div>{ARHIV_VIEW.replace("/*CFG*/", json.dumps(cfg, ensure_ascii=False).replace("</", "<\\/"))}{script}</body></html>""", "utf-8")


def write_sr_page(state: dict, vectors: dict, archive: dict) -> None:
    """Темы для читателя: /sr/plot/ и /ru/plot/ (те же сюжеты, порядок и новости, что на /plot/, без служебного) и
    site/themes.json — для вида «Teme / Темы» на главной. Ошибка здесь не роняет сюжеты."""
    try:
        _write_reader(state, vectors, archive)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        print("Сюжеты: страницы тем не обновились", file=sys.stderr)


def _write_reader(state: dict, vectors: dict, archive: dict) -> None:
    """Оформление — как у главной (template.html): Nunito, те же цвета и строки новостей «время · издание заголовок».
    Главная /sr/plot/: сюжет — номер, заголовок, какие стороны писали, SR_FIRST свежих новостей и ссылка на страницу
    сюжета sX/: там все новости — по времени (по дням) или по сторонам (разделам). Состав и порядок — как на /plot/."""
    e = html.escape
    config = json.loads(SOURCES_FILE.read_text("utf-8"))
    now = state.get("built") or datetime.now(timezone.utc).isoformat(timespec="seconds")
    # порядок сторон — SR_SPECTRUM, один на все сюжеты и все дни; за ними остальные разделы, как в sources.json
    core = [s["id"] for s in config["sections"] if s["id"] in SR_SPECTRUM]
    core.sort(key=SR_SPECTRUM.index)
    camp_order = core + [s["id"] for s in config["sections"] if s["id"] not in core]
    shown, _, _ = page_stories(state, now)
    shifts = rank_shifts(state, shown, now)
    slugs = state.get("slugs", {})
    slug_of = lambda sid: slugs.get(sid) or sid  # noqa: E731 — адрес темы: слово по смыслу, пока нет — номер
    redirects = {}  # sid → (куда, og-теги) для страниц-перенаправлений со старых адресов sNNN
    sr_heads = state.get("sr_heads", {})

    def local(iso: str, fmt: str) -> str:
        return datetime.fromisoformat(iso).astimezone(LOCAL_TZ).strftime(fmt)

    def orig(u: str) -> str:  # старше архива и без orig — остаётся только перевод
        it = state["items"][u]
        return it.get("orig") or archive.get(u, {}).get("title") or it["title"]

    def when(u: str) -> str:
        return state["items"][u].get("published", state["items"][u]["seen"])

    def dot(section: str) -> str:
        return f'<span class="dot" style="background:var(--c-{e(section)})"></span>'

    stories_data = []
    plate_css, plate_js = plate_parts()
    share_css, share_js = share_parts()
    winter_css, winter_head, winter_script = winter_parts()
    share_script = ("<script>" + share_js + "document.querySelectorAll('.share').forEach(b => b.addEventListener('click', () => "
                    "shareLink(b.dataset.url, b.dataset.title, 'share-theme', b.dataset.lang, b)));</script>")
    try:
        texts = json.loads(ARTICLES_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        texts = {}
    try:
        days = write_arhiv(state, shown)
    except Exception:  # noqa: BLE001 — без архива страницы тем всё равно нужны
        traceback.print_exc()
        days = None
    for lang, L in READER.items():
        camp_names = {s["id"]: s["title"] if lang == "sr" else s.get("title_ru", s["title"]) for s in config["sections"]}

        def news_title(u: str) -> str:
            return orig(u) if lang == "sr" else state["items"][u]["title"]

        # разметка строки — как у главной (li.item > .row): нажатие раскрывает под ней ту же плашку (PLATE_SCRIPT)
        def row(u: str) -> str:
            it = state["items"][u]
            return (f'<li class="item" data-s="{e(it["section"])}"><div class="row"><time class="time" datetime="{e(when(u))}">'
                    f'{local(when(u), "%H:%M")}</time><a class="head" href="{e(u)}" target="_blank" rel="noopener" draggable="false">'
                    f'<span class="src">{dot(it["section"])}{e(it["source"])}</span>{e(news_title(u))}</a></div></li>')

        def plate(page: str) -> str:
            """Скрипт плашки с данными новостей этой страницы: оригинал заголовка и подводки — из архива, перевод (на
            русской), tx — можно ли просить описание от ИИ. Новости старше архива — без подводки: в плашке только кнопки"""
            items = {}
            for u in dict.fromkeys(html.unescape(m) for m in re.findall(r'<a class="head" href="([^"]+)"', page)):
                it, a = state["items"].get(u, {}), archive.get(u, {})
                ru = a.get("ru") or None
                d = {"title": a.get("title") or orig(u), "lang": a.get("lang") or "sr", "src": it.get("source") or a.get("source", "")}
                if a.get("summary"):
                    d["summary"] = a["summary"]
                if tx := texts.get(u, {}).get("tx"):
                    d["tx"] = tx
                if lang == "ru" and ru:
                    d["ru"] = ru
                elif tx and ru:  # по-сербски перевод не показывается, но описание просят только у переведённых
                    d["ru"] = {"title": ru.get("title", "")}
                items[u] = d
            data = json.dumps({"lang": lang, "items": items}, ensure_ascii=False).replace("</", "<\\/")
            return PLATE_SCRIPT.replace("/*CODE*/", plate_js).replace("/*PLATE*/", data)

        def day_name(iso: str) -> str:  # без «danas / juče»: страница статична, а читают её и назавтра
            d = datetime.fromisoformat(iso).astimezone(LOCAL_TZ).date()
            return f"{L['days'][d.weekday()].capitalize()}, {d.day} {L['months'][d.month - 1]}" if lang == "ru" else \
                f"{L['days'][d.weekday()].capitalize()}, {d.day}. {L['months'][d.month - 1]}"

        def head(title: str, here: str, og: str = "", base: str = "plot", index: bool | None = None) -> str:
            """Шапка — как на главной: иконка и название сайта, язык, вид («Темы» выбран). here — путь этой страницы
            внутри /{lang}/{base}/, переключатель языка ведёт на ту же страницу другого языка. index — пускать ли
            поисковики (по умолчанию — только на хаб, here пустой)"""
            home = L["home"]
            views = "".join(f'<a href="{home}#{hash_}"{" aria-current=\"page\"" if hash_ == "teme" else ""}>{e(name)}</a>'
                            for hash_, name in zip(("mediji", "lenta", "teme"), L["views"]))
            langs = "".join(f'<a href="/{code}/{base}/{here}"{" aria-current=\"page\"" if code == lang else ""}>'
                            f'<span class="full">{e(name)}</span><span class="short">{code.upper()}</span></a>'
                            for code, name in zip(("sr", "ru"), L["lang_names"]))
            # алфавит — только по-сербски, как на главной; по-русски он невидим, но держит место — кнопки там же
            hide = ' style="visibility:hidden" aria-hidden="true"' if lang == "ru" else ""
            scripts = (f'<div class="seg" id="script" title="Srpski tekst: kao u originalu, latinicom ili ćirilicom"{hide}>'
                       '<button data-v="orig">Original</button><button data-v="lat">Lat</button>'
                       '<button data-v="cyr">Ћир</button></div>')
            site = (f'{winter_head}<div class="topline" id="info"></div><header class="site"><div class="bar"><div class="brand">'
                    f'<a class="name" href="{home}"><img class="logo" src="/icon.svg" width="28" height="28" alt="Vestomat">'
                    f'{e(L["site"])}</a><span class="updated" id="updated"><b>Vestomat</b> · {L["updated"]} '
                    f'{local(now, "%H:%M")}</span></div><div class="controls">{scripts}<div class="seg" id="lang">{langs}</div>'
                    f'<div class="controls-row"><div class="seg" id="view">{views}</div><span class="search-box">'
                    f'<input class="search" id="q" type="search" autocomplete="off" placeholder="{L["search"]}">'
                    f'<button class="search-clear" id="q-clear" type="button" hidden>×</button></span></div></div></div></header>'
                    f'<button class="to-top" id="to-top" type="button" hidden title="{L["to_top"]}" aria-label="{L["to_top"]}">↑</button>')
            # в поиске — только хабы /sr/plot/ и /ru/plot/: адрес вечный, а страница темы пропадает (404), когда тема уходит
            robots = ("" if (not here if index is None else index) else '<meta name="robots" content="noindex,nofollow">') + og
            return SR_HEAD.format(title=e(title), style=plate_css + share_css + SR_STYLE + ARHIV_STYLE + winter_css, lang=L["html_lang"], site=site, robots=robots)

        script = (SR_SCRIPT.replace("MIN", L["min"]).replace("HOURS", L["h"])
                  + HEADER_SCRIPT.replace("/*CFG*/", json.dumps({"lang": lang, **L["info"]}, ensure_ascii=False))
                  + winter_script)
        cards, pages = [], {}
        for k, sid in enumerate(shown, 1):
            story = state["stories"][sid]
            urls = story["urls"]
            items = [state["items"][u] for u in urls]
            ru_head = headline_of(state, vectors, urls)
            title = ru_head if lang == "ru" else sr_heads.get(ru_head) or orig(headline_url(state, vectors, urls))
            # стороны — только писали или нет, без чисел. Полоса долей всегда «побеждала» сторону, где больше изданий,
            # а дроби (10/11) занижали: еженедельники (Radar) вне новостного цикла, колонки слияние иногда не берёт.
            # Не писавшая основная сторона — приглушённо «nisu pisali». Остальные разделы — списком названий
            per_camp = Counter(c for c, _ in {(it["section"], it["source"]) for it in items})
            camps = sorted(per_camp.items(), key=lambda cn: camp_order.index(cn[0]) if cn[0] in camp_order else 99)

            def side(c: str) -> str:
                name = e(camp_names.get(c, c))
                return (f'<span>{dot(c)}{name}</span>' if per_camp.get(c) else
                        f'<span class="none">{dot(c)}{name}: {L["silent"]}</span>')

            others = [e(camp_names.get(c, c)) for c, _ in camps if c not in core]
            # стороны парами, пара не разрывается: строка переносится 2 + 2, а не одна сторона на новую строку
            sides = [side(c) for c in core]
            pairs = "".join(f'<span class="pair">{"".join(sides[i:i + 2])}</span>' for i in range(0, len(sides), 2))
            balance = (f'<p class="cov"><span class="what">{L["wrote"]}</span><span class="sides">{pairs}</span>'
                       + (f'<span class="rest">{L["others"]} {" · ".join(others)}</span>' if others else "") + '</p>')
            news = sorted(urls, key=lambda u: (when(u), state["items"][u]["n"]), reverse=True)
            eps = episodes(state, vectors, sid)
            outlets = len({it["source"] for it in items})
            meta = (f'{count(len(urls), *L["news"])} · {count(outlets, *L["outlets"])} · '
                    f'{L["since"]} {local(story["created"], "%d.%m.")}')
            more = (f'<a class="all" href="{slug_of(sid)}/" target="_blank">{L["all"]} {count(len(urls), *L["news"])} →</a>'
                    if len(news) > SR_FIRST else f'<a class="all" href="{slug_of(sid)}/" target="_blank">{L["page"]} →</a>')
            preview = diverse_preview(news, lambda u: state["items"][u]["section"], lambda u: state["items"][u]["source"], when,
                                      core)
            cards.append(
                f'<article class="story" id="{sid}"><div class="lhs"><h2><span class="rank">{k}</span><a href="{slug_of(sid)}/" '
                f'target="_blank">{e(title)}</a></h2><div class="indent"><p class="meta">{meta}</p>{balance}</div></div>'
                f'<div class="rhs indent"><ul class="items">{"".join(row(u) for u in preview)}</ul>{more}</div></article>')
            if lang == "sr":  # для главной: обоих языков сразу, новости — те же, что в карточке
                stories_data.append({
                    "id": sid, "slug": slug_of(sid), "news": len(urls), "outlets": outlets, "created": story["created"], "shift": shifts[sid],
                    "title": {"sr": title, "ru": ru_head}, "wrote": [c for c in core if per_camp.get(c)],
                    "others": [c for c, _ in camps if c not in core],
                    "items": [{"url": u, "source": state["items"][u]["source"], "section": state["items"][u]["section"],
                               "date": when(u), "sr": orig(u), "ru": state["items"][u]["title"]} for u in preview]})

            # страница сюжета: по времени (по дням) — первой вкладкой; по сторонам — в порядке camp_order, свежие сверху
            def camp_block(c: str, n: int) -> str:  # SR_CAMP_FIRST свежих, остальные стороны — раскрываются на месте
                mine = [u for u in news if state["items"][u]["section"] == c]
                rest = mine[SR_CAMP_FIRST:]
                more = (f'<details class="more"><summary>{L["more"]} {count(len(rest), *L["news"])}</summary>'
                        f'<ul class="items">{"".join(row(u) for u in rest)}</ul></details>' if rest else "")
                return (f'<section class="col"><h3 class="group">{dot(c)}{e(camp_names.get(c, c))} <span class="n">'
                        f'{count(n, *L["outlets"])} · {count(len(mine), *L["news"])}</span></h3>'
                        f'<ul class="items">{"".join(row(u) for u in mine[:SR_CAMP_FIRST])}</ul>{more}</section>')

            # не писавшая основная сторона — на своём месте приглушённым заголовком «не писали», как кнопка в фильтре
            def silent_block(c: str) -> str:
                return (f'<section class="col"><h3 class="group none">{dot(c)}{e(camp_names.get(c, c))}: '
                        f'{L["silent"]}</h3></section>')

            blocks = [(c, camp_block(c, n)) for c, n in camps] + [(c, silent_block(c)) for c in core if not per_camp.get(c)]
            blocks.sort(key=lambda cb: camp_order.index(cb[0]) if cb[0] in camp_order else 99)
            by_camp = "".join(b for _, b in blocks)
            # фильтр по разделам заменяет на странице «Писали»: разделы, что писали, в порядке сторон, а не писавшая
            # основная сторона — приглушённой некликабельной кнопкой «не писали». Один раздел — фильтровать нечего,
            # тогда остаётся «Писали»
            def chip(c: str) -> str:
                name = e(camp_names.get(c, c))
                if per_camp.get(c):
                    return f'<button class="chip" data-s="{e(c)}" aria-pressed="false">{dot(c)}{name}</button>'
                return f'<span class="chip none">{dot(c)}{name}: {L["silent"]}</span>'
            order = [c for c in camp_order if per_camp.get(c) or c in core] + [c for c, _ in camps if c not in camp_order]
            chips = ("" if len(camps) < 2 else
                     f'<nav class="chips" data-view="{"eps time" if eps else "time"}"><button class="chip" aria-pressed="true">{L["all"]}</button>'
                     + "".join(chip(c) for c in order) + '</nav>')
            def by_days(urls_: list[str]) -> str:  # новости по дням, свежие сверху
                out, current = [], None
                for u in urls_:
                    d = day_name(when(u))
                    if d != current:
                        out.append(("</ul>" if current else "") + f'<h3 class="group">{e(d)}</h3><ul class="items">')
                        current = d
                    out.append(row(u))
                return "".join(out) + "</ul>"

            by_day = [by_days(news)]
            # большая тема — по эпизодам: список свёрнутых эпизодов, внутри — по дням. Этот вид — первым

            theme_days = sorted({local(when(u), "%Y-%m-%d") for u in urls})

            def spark(members: list[str]) -> str:  # полоска по дням темы: высота — сколько новостей сюжета в этот день
                per_day = Counter(local(when(u), "%Y-%m-%d") for u in members)
                top = max(per_day.values())
                title = ", ".join(f"{d[8:]}.{d[5:7]}.: {per_day[d]}" for d in theme_days)
                return (f'<span class="spark" title="{title}">' + "".join(
                    f'<i{"" if per_day[d] else " class=z"} style="height:{max(2, round(16 * per_day[d] / top))}px"></i>'
                    for d in theme_days) + '</span>')

            def episode(ep: dict, members: list[str]) -> str:
                first, last = local(when(members[0]), "%d.%m."), local(when(members[-1]), "%d.%m.")
                span = first if first == last else f"{first}–{last}"
                return (f'<section class="ep" data-open="0"><h3 class="ep-t">{e(ep[lang])}</h3>'
                        f'<div class="ep-line">{spark(members)}<span>{span} · <span class="k">'
                        f'{count(len(members), *L["news"])}</span></span></div>'
                        f'{by_days(sorted(members, key=lambda u: (when(u), state["items"][u]["n"]), reverse=True))}'
                        f'<button class="ep-more" type="button"></button></section>')
            by_ep = "".join(episode(ep, m) for ep, m in eps)
            # карточка для превью ссылки (Telegram, WhatsApp): og:image с версией — мессенджеры кэшируют превью
            sides_card = [(c, camp_names.get(c, c), bool(per_camp.get(c))) for c in core]
            card_stats = f'{count(outlets, *L["outlets"])} · {count(len(urls), *L["news"])}'
            card_ver = hashlib.md5(json.dumps([title, card_stats, sides_card], ensure_ascii=False).encode()).hexdigest()[:8]
            page_url = f"{SITE_URL}/{lang}/plot/{slug_of(sid)}/"
            has_card = theme_card.render(
                L["dir"] / slug_of(sid) / "card.png", title=title, kicker=L["kicker"], stats=card_stats, label=L["wrote"],
                sides=sides_card, silent=L["silent"], footer=L["card_foot"], url=f"vestomat.rs/{lang}")
            og = (f'<meta property="og:type" content="article"><meta property="og:site_name" content="Vestomat">'
                  f'<meta property="og:title" content="{e(title)}"><meta property="og:url" content="{page_url}">'
                  f'<meta property="og:description" content="{e(card_stats)}">'
                  + (f'<meta property="og:image" content="{page_url}card.png?v={card_ver}">'
                     f'<meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">'
                     f'<meta name="twitter:card" content="summary_large_image">' if has_card else ""))
            share = (f'<button class="share" type="button" data-url="{page_url}" data-title="{e(title)}" data-lang="{lang}">'
                     f'{L["share"]}</button>')
            prev = f'<a href="../{slug_of(shown[k - 2])}/">← {L["prev"]}</a>' if k > 1 else "<span></span>"
            after = f'<a href="../{slug_of(shown[k])}/">{L["next"]} →</a>' if k < len(shown) else "<span></span>"
            redirects[sid] = (page_url, title, og)
            pages[sid] = f"""{head(f"{title} — Vestomat", f"{slug_of(sid)}/", og)}
<a class="back" href="{L["home"]}#teme">← {L["title"]}</a>
<h1>{e(title)}</h1>
<p class="meta">{k}. {L["nth"]} · {meta} · {L["last"]} {local(story["updated"], "%d.%m.")} {L["at"]} {local(story["updated"], "%H:%M")} {share}</p>
{"" if chips else balance}
<div class="seg" role="group">{f'<button data-show="eps" aria-pressed="true">{L["by_ep"]}</button>' if eps else ""}<button data-show="time" aria-pressed="{"false" if eps else "true"}">{L["by_time"]}</button><button data-show="camps" aria-pressed="false">{L["by_side"]}</button></div>
{chips}
{f'<div data-view="eps" class="narrow" data-forms="{"|".join(L["news"])}" data-more="{L["more"]}" data-less="{L["less"]}">{by_ep}</div>' if eps else ""}
<div data-view="time" class="narrow"{" hidden" if eps else ""}>{"".join(by_day)}</div>
<div data-view="camps" class="cols" hidden>{by_camp}</div>
<nav class="nav">{prev}{after}</nav>
</div>{script}{share_script}</body></html>"""

        page = f"""{head(f"{L['title']} — Vestomat", "")}
<h1>{L["title"]}</h1>
<p class="lead">{L["lead"]} · {L["updated"]} {local(now, "%d.%m.")} {L["at"]} {local(now, "%H:%M")}</p>
{"".join(cards) or f"<p>{L['none']}</p>"}
<p class="to-arhiv"><a href="/{lang}/arhiv/">{L["to_arhiv"]} →</a></p>
</div>{script}</body></html>"""
        L["dir"].mkdir(parents=True, exist_ok=True)
        with_plate = lambda text: text.replace("</body>", plate(text) + "</body>")  # noqa: E731
        (L["dir"] / "index.html").write_text(with_plate(page), "utf-8")
        for sid, text in pages.items():
            (L["dir"] / slug_of(sid)).mkdir(exist_ok=True)
            (L["dir"] / slug_of(sid) / "index.html").write_text(with_plate(text), "utf-8")
            if slug_of(sid) != sid:  # старый адрес sNNN ведёт на новый; og — чтобы превью ссылки не пропало
                target, title, og = redirects[sid]
                (L["dir"] / sid).mkdir(exist_ok=True)
                (L["dir"] / sid / "index.html").write_text(
                    f'<!doctype html><html lang="{L["html_lang"]}"><head><meta charset="utf-8">'
                    f'<meta name="robots" content="noindex,nofollow"><title>{e(title)} — Vestomat</title>{og}'
                    f'<link rel="canonical" href="{target}"><meta http-equiv="refresh" content="0;url={target}"></head>'
                    f'<body><a href="{target}">{e(title)}</a>'
                    f'<script>location.replace({json.dumps(target)} + location.search + location.hash)</script></body></html>', "utf-8")
        if days is not None:
            try:
                arhiv_pages(state, lang, L, head, script, shown, days)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                print("Сюжеты: страницы архива не обновились", file=sys.stderr)
    THEMES_FILE.write_text(json.dumps({"built": now, "stories": stories_data}, ensure_ascii=False), "utf-8")


def safe_run(archive: dict, sections: dict) -> None:
    """Для build.py: ошибка в сюжетах не роняет сборку — пишем в лог, а на странице — прошлое состояние и ошибку."""
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        print("Сюжеты пропущены: не задан ANTHROPIC_API_KEY", file=sys.stderr)
        return
    try:
        run(archive, sections)
    except Exception as exc:  # noqa: BLE001 — сайт важнее сюжетов
        traceback.print_exc()
        print(f"Сюжеты: ошибка, состояние не сохранено — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
        try:
            write_page(*load_state(), sections, f"{type(exc).__name__}: {exc}"[:300])
            write_sr_page(*load_state(), archive)
        except Exception:  # noqa: BLE001
            traceback.print_exc()


if __name__ == "__main__":
    config = json.loads((ROOT / "sources.json").read_text("utf-8"))
    archive_file = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "cache" / "archive.json"
    safe_run(json.loads(archive_file.read_text("utf-8")), {s["id"]: s["title_ru"] for s in config["sections"]})
