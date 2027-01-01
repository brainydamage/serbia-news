"""Темы (сюжеты) в живой сборке: build.py зовёт safe_run, новости архива раскладываются по сюжетам (stories.py).

Что получается: страницы тем для читателей — site/sr/plot/ и site/ru/plot/, site/themes.json — вид «Темы» на главной,
архив ушедших тем (папка arhiv/, ветка arhiv) и служебная страница site/plot/ (vestomat.rs/plot/, не индексируется) —
как разложились новости и сколько это стоило. Отсюда же зовутся сводка дня (daily.py) и срочное (live.py).

Состояние — cache/stories.json, векторы новостей живых сюжетов — cache/story-vectors.npz; оба в кэше GitHub Actions
вместе с архивом. Расход по дням копится в состоянии и виден на странице.

Страница — только новости с START, и вся она — по одним правилам: правила раскладки и склейки (константы stories.py)
изменились — сборка выбрасывает раскладку и раскладывает заново все новости с START (последние stories.LIVE часов),
по сборкам, в которых они появились, как будто новые правила были с самого начала. Так же — если пропал кэш.

Править раскладку руками — командами Telegram-боту (worker/): он дописывает их в ветку commands и
запускает сборку, сборка применяет новые команды (apply_commands) и отвечает в Telegram, что вышло. Без бота —
tools/command.py:
    /move 1234 s471   — новость №1234 в сюжет s471 (new — в новый сюжет); несколько номеров — вместе:
                        /move 1234 1240 1302 new
    /split s191 s298  — части s191 и s298 в отдельный сюжет
    /unmerge s102     — отменить склейку: части, которые принёс s102, снова сюжет s102

    .venv/bin/python -m vestomat.stories_live [архив.json]   — локально: сборка сюжетов на архиве (по умолчанию
                                                      cache/archive.json) и страница site/plot/
"""
import hashlib
import json
import os
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

from vestomat import daily, live, stories, stories_audit, translate
from vestomat.themes.state import (
    LATE, LOCAL_TZ, PAGE_WINDOW, ROOT, START, by_steps, drop_gone_sources, drop_late, forget_old, heat, known_sources,
    late, load_state, page_stories, save_state,
)
from vestomat.themes.model import SPEND_ALERTS, SpendStop, ask_with_spending, cancel, collect, make_client, send, spender
from vestomat.themes.commands import apply_commands
from vestomat.themes.names import name_slugs, name_spun, name_stories, sr_headlines, sr_paged
from vestomat.themes.episodes import name_episodes
from vestomat.themes.archive import archive_gone, freeze_days, remember_paged
from vestomat.themes.admin_page import write_page
from vestomat.themes.pages import write_sr_page

ORIG_FILE = ROOT / "stories-orig.json"  # оригинальные заголовки старых новостей, разовый перенос
# новость без перевода ждёт одну сборку (перевод мог опоздать), потом идёт по оригинальному заголовку
WAIT_TRANSLATION = timedelta(minutes=20)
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
SPENT_DAYS = 14
FIRST_HOURS = timedelta(hours=12)  # состояние пропало: без разрешения на раскладку заново темы — с новостей за столько
PROGRESS_FROM = 200  # с стольких новостей за сборку (раскладка заново) — прогресс в лог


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
    if note := state.pop("restored", ""):  # backup.py: кэш пропал, взята копия
        spend.tell(f"копия {now}", note)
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
    # оригиналы новостей старше архива, разложенных до 18.11, — из снимков архива (tools/snapshot.py), один раз: файл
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
