"""Срочное (live.py): что уходит в канал молний, а что нет."""
import html
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fake_channel import Channel, add, theme

from vestomat import live, stories

TZ = ZoneInfo("Europe/Belgrade")
NOON = "2026-12-30T11:00:00+00:00"  # 12:00 в Белграде
NIGHT = "2026-12-30T23:30:00+00:00"  # 0:30


def at(now: str, **shift) -> str:
    return (datetime.fromisoformat(now) + timedelta(**shift)).isoformat()


@pytest.fixture
def channel(monkeypatch):
    """Haiku пропускает всё к редактору, редактор считает тему срочной."""
    ch = Channel(monkeypatch)
    ch.answer(live.GATE_SCHEMA, {"candidates": [{"id": "C0", "maybe": True, "reason": ""}]})
    ch.answer(live.NEW_SCHEMA, {"themes": [{"id": "T0", "new": True, "reason": "новое"}]})
    ch.answer(live.SCHEMA, verdict("urgent"))
    return ch


def verdict(level: str, text: str = "В Белграде закрыли мост", **kw) -> dict:
    return {"candidates": [{"id": "C0", "level": level, "reason": "причина", "text": text, **kw}]}


def build(ch: Channel, state: dict, now: str) -> list[dict]:
    """Одна сборка: что за неё получил worker."""
    before = len(ch.sent)
    live.post(state, {}, now, TZ, ch.spender)
    assert all(path == "live" for path, _ in ch.sent)
    return [data for _, data in ch.sent[before:]]


def flash(now: str = NOON, **kw) -> tuple[dict, str]:
    state = stories.new_state()
    return state, theme(state, "Мост", at(now, minutes=-10), **kw)


def old_post(state: dict, t: str, sid: str = "s99", **kw) -> dict:
    p = {"id": f"{sid}-old", "t": t, "day": live.local_day(t, TZ), "sid": sid, "name": "Мост", "level": "urgent",
         "text": "В Земуне горит склад", "reason": "", "urls": [], "html": "⚡ старое", "sent": "канал", **kw}
    state.setdefault("live", {"posts": [], "asked": {}, "rejected": []})["posts"].append(p)
    return p


# --- молния ---

def test_post_goes_to_channel(channel):
    state, sid = flash()
    channel.answer(live.SCHEMA, verdict("urgent", " Мост <Газела> & съезд закрыли ",
                                        picks=[{"side": "state", "pick": 1}, {"side": "progov", "pick": 0}]))
    [sent] = build(channel, state, NOON)
    urls = state["stories"][sid]["urls"]
    assert sent == {
        "id": f"{sid}-12301100", "theme": "Мост", "fact": "Мост <Газела> & съезд закрыли",
        "text": "⚡ <b>Мост &lt;Газела&gt; &amp; съезд закрыли</b>\n\n"
                f'<a href="{urls[6]}">Издание6</a>, <a href="{urls[3]}">Издание3</a>\n\n{live.FOOTER}'}
    assert state["live"]["posts"][0]["sent"] == "канал"


def test_one_post_per_event(channel):
    """Следующая сборка видит те же новости: второй раз ни модель, ни канал."""
    state, _ = flash()
    assert len(build(channel, state, NOON)) == 1
    asked = len(channel.asked)
    assert build(channel, state, at(NOON, minutes=15)) == [] and len(channel.asked) == asked


@pytest.mark.parametrize("picks", [
    [],  # модель ссылок не выбрала
    [{"side": "state", "pick": 50}, {"side": "нет такой", "pick": 0}, {"side": "state"}],  # выбрала несуществующие
    [{"side": s, "pick": 0} for s in live.SIDES],  # выбрала больше трёх
    [{"side": "state", "pick": 0}] * 3,  # трижды одну
])
def test_links_two_or_three_outlets(channel, picks):
    state, _ = flash()
    channel.answer(live.SCHEMA, verdict("urgent", picks=picks))
    [sent] = build(channel, state, NOON)
    sources = re.findall(r'<a href="https://news[^"]+">([^<]+)</a>', sent["text"])
    assert 2 <= len(sources) <= 3 and len(set(sources)) == len(sources)


@pytest.mark.parametrize("why, kw", [
    ("мало изданий", {"outlets": live.MIN_OUTLETS - 1}),
    ("мало сторон", {"sides": live.MIN_SIDES - 1}),
    ("вышли давно, а увидели сейчас", {"published": at(NOON, hours=-5)}),
])
def test_no_flash_no_question(channel, why, kw):
    state, _ = flash(**kw)
    assert build(channel, state, NOON) == [] and channel.asked == [], why


@pytest.mark.parametrize("mark", [{"serbia": "foreign"}, {"routine": True}])
def test_foreign_and_routine_are_silent(channel, mark):
    state, sid = flash()
    for key, value in mark.items():
        state.setdefault(key, {})[sid] = value
    assert build(channel, state, NOON) == [] and channel.asked == []


def test_not_urgent_is_not_posted(channel):
    state, sid = flash()
    channel.answer(live.SCHEMA, verdict("no"))
    assert build(channel, state, NOON) == []
    assert [(r["sid"], r["reason"]) for r in state["live"]["rejected"]] == [(sid, "причина")]


@pytest.mark.parametrize("answer", [
    {"candidates": []}, verdict("urgent", "  "), {"candidates": [{"id": "C7", "level": "exceptional", "reason": "", "text": "x"}]},
    {"candidates": [{"id": "", "level": "exceptional", "reason": "", "text": "x"}]}, RuntimeError("модель упала")])
def test_bad_answer_posts_nothing(channel, answer):
    state, _ = flash()
    channel.answer(live.SCHEMA, answer)
    assert build(channel, state, NOON) == []


# --- когда молчать ---

@pytest.mark.parametrize("utc, night", [("21:59", False), ("22:00", True), ("05:59", True), ("06:00", False)])
def test_night_hours_are_belgrade(utc, night):
    assert live.is_night(f"2026-12-30T{utc}:00+00:00", TZ) is night


@pytest.mark.parametrize("level, posts", [("urgent", 0), ("exceptional", 1)])
def test_night_only_exceptional(channel, level, posts):
    state, _ = flash(NIGHT)
    channel.answer(live.SCHEMA, verdict(level))
    assert len(build(channel, state, NIGHT)) == posts


@pytest.mark.parametrize("level, posts", [("urgent", 0), ("exceptional", 1)])
def test_day_limit(channel, level, posts):
    state, _ = flash()
    for k in range(live.PER_DAY):
        old_post(state, at(NOON, hours=-k - 1), f"s9{k}")
    channel.answer(live.SCHEMA, verdict(level))
    assert len(build(channel, state, NOON)) == posts


def test_yesterdays_posts_do_not_count(channel):
    state, _ = flash()
    for k in range(live.PER_DAY):
        old_post(state, at(NOON, hours=-20 - k), f"s9{k}")
    assert len(build(channel, state, NOON)) == 1


@pytest.mark.parametrize("level, hours, posts", [("urgent", 5, 0), ("exceptional", 5, 1), ("urgent", 25, 1)])
def test_second_post_about_theme(channel, level, hours, posts):
    state, sid = flash()
    old_post(state, at(NOON, hours=-hours), sid, checked=NOON)
    channel.answer(live.SCHEMA, verdict(level))
    assert len(build(channel, state, NOON)) == posts


def test_silent_after_restore(channel):
    """Темы восстановлены из вчерашней копии: о чём уже писали, неизвестно."""
    state, _ = flash()
    state["live_after"] = at(NOON, hours=1)
    assert build(channel, state, NOON) == [] and channel.asked == []
    state["live_after"] = NOON
    assert len(build(channel, state, NOON)) == 1


def test_no_money_no_question(channel):
    state, _ = flash()
    channel.allowed = False
    assert build(channel, state, NOON) == [] and channel.asked == []


# --- отсев Haiku ---

@pytest.mark.parametrize("votes, posts", [((False, False), 0), ((False, True), 1), ((True,), 1)])
def test_gate_needs_two_refusals(channel, votes, posts):
    state, sid = flash()
    channel.answer(live.GATE_SCHEMA, *({"candidates": [{"id": "C0", "maybe": v, "reason": "мелочь"}]} for v in votes))
    assert len(build(channel, state, NOON)) == posts
    assert len(channel.questions(live.SCHEMA)) == posts
    assert state["live"]["asked"][sid] == NOON


@pytest.mark.parametrize("votes, posts", [((False,), 0), ((True, False), 0), ((True, True), 1)])
def test_repeat_needs_two_votes_for_new(channel, votes, posts):
    """О теме недавно спрашивали: к редактору она идёт, только если Haiku дважды нашёл новое событие."""
    state, sid = flash()
    state["live"] = {"posts": [], "asked": {sid: at(NOON, hours=-1)}, "rejected": []}
    channel.answer(live.NEW_SCHEMA, *({"themes": [{"id": "T0", "new": v, "reason": ""}]} for v in votes))
    assert len(build(channel, state, NOON)) == posts
    assert len(channel.questions(live.SCHEMA)) == posts


def test_broken_filters_leave_it_to_editor(channel):
    state, sid = flash()
    state["live"] = {"posts": [], "asked": {sid: at(NOON, hours=-1)}, "rejected": []}
    channel.answer(live.NEW_SCHEMA, RuntimeError("Haiku упал"))
    channel.answer(live.GATE_SCHEMA, RuntimeError("Haiku упал"))
    assert len(build(channel, state, NOON)) == 1


# --- worker не принял ---

def test_resend_without_new_question(channel):
    state, _ = flash()
    channel.ok = False
    [first] = build(channel, state, NOON)
    asked, channel.ok = len(channel.asked), True
    assert build(channel, state, at(NOON, minutes=15)) == [first] and len(channel.asked) == asked
    assert build(channel, state, at(NOON, minutes=30)) == []


def test_late_flash_is_not_sent(channel):
    state, _ = flash()
    channel.ok = False
    build(channel, state, NOON)
    channel.ok = True
    assert build(channel, state, at(NOON, minutes=46)) == []


# --- опровержения ---

REFUTED = {"posts": [{"id": "P0", "refuted": True, "level": "false", "claim": "Склад не горел", "strike": "горит склад",
                      "note": "Пожара не было", "notice": "Склад в Земуне <не> горел", "picks": [0]}]}
CALM = {"posts": [{"id": "P0", "refuted": False}]}


@pytest.fixture
def posted(channel):
    """Три часа назад ушла молния, с тех пор в теме одна новость — с опровержением."""
    state = stories.new_state()
    sid = theme(state, "Склад", at(NOON, hours=-3, minutes=-5), outlets=2)
    old_post(state, at(NOON, hours=-3), sid, urls=state["stories"][sid]["urls"][:1])
    url = add(state, sid, at(NOON, minutes=-5), "Танюг", "state", "МВД demantuje пожар")
    channel.answer(live.REFUTE_SCHEMA, REFUTED)
    return state, url


def test_correction_edits_post_and_replies(channel, posted):
    state, url = posted
    [sent] = build(channel, state, NOON)
    r = sent["refute"]
    assert r["id"] == state["live"]["posts"][0]["id"] and r["quiet"] is False
    assert r["edit"].startswith("⚡ <b>В Земуне <s>горит склад</s></b>")
    assert "Уточнение 12:00: Пожара не было" in r["edit"] and r["edit"].endswith(live.FOOTER)
    assert r["notice"] == f'⚠️ <b>Поправка: Склад в Земуне &lt;не&gt; горел</b>\n\n<a href="{url}">Танюг</a>'
    add(state, "s0", at(NOON, minutes=10), "Бета", "mainstream", "И пожарные demantuju")
    assert build(channel, state, at(NOON, minutes=15)) == []  # одна поправка на пост


@pytest.mark.parametrize("why, answers", [
    ("первая модель не нашла", [CALM]),
    ("вторая не согласна", [REFUTED, CALM]),
    ("нет новости, которая это показывает", [{"posts": [{**REFUTED["posts"][0], "picks": [9]}]}]),
    ("модель упала", [RuntimeError("упала")]),
])
def test_no_correction(channel, posted, why, answers):
    channel.answer(live.REFUTE_SCHEMA, *answers)
    assert build(channel, posted[0], NOON) == [], why


def test_correction_resent_until_accepted(channel, posted):
    state, _ = posted
    channel.ok = False
    [first] = build(channel, state, NOON)
    asked, channel.ok = len(channel.asked), True
    assert build(channel, state, at(NOON, minutes=15)) == [first] and len(channel.asked) == asked


def test_correction_at_night_is_quiet(channel):
    state = stories.new_state()
    sid = theme(state, "Склад", at(NIGHT, hours=-3), outlets=2)
    old_post(state, at(NIGHT, hours=-3), sid)
    add(state, sid, at(NIGHT, minutes=-5), "Танюг", "state", "МВД опровергло пожар")
    channel.answer(live.REFUTE_SCHEMA, REFUTED)
    [sent] = build(channel, state, NIGHT)
    assert sent["refute"]["quiet"] is True


def test_denial_is_checked_at_once(channel):
    """Слово опровержения — сразу; обычная новость ждёт CHECK_AT; через двое суток не проверяем."""
    for title, minutes, todo in [("МВД опровергло пожар", 20, 1), ("Пожар тушат", 20, 0), ("Пожар тушат", 125, 1),
                                 ("МВД опровергло пожар", 49 * 60, 0)]:
        state = stories.new_state()
        sid = theme(state, "Склад", at(NOON, minutes=-minutes - 5), outlets=1)
        old_post(state, at(NOON, minutes=-minutes), sid)
        add(state, sid, at(NOON, minutes=-1), "Танюг", "state", title)
        assert len(live.watched(state, state["live"], NOON)) == todo, (title, minutes)


def test_strike_survives_escaping():
    state = stories.new_state()
    p = {"text": "Фирма «A&B» закрыта", "urls": []}
    edit, _ = live.fixed(state, p, {"strike": "«A&B»", "note": "нет"}, [], NOON, TZ)
    assert "Фирма <s>«A&amp;B»</s> закрыта" in edit and html.unescape(edit).count("<s>") == 1
