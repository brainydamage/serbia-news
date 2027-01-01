"""Темы (stories.py): раскладка, склейка, ручные правки. Векторы — игрушечные, вместо модели — функция."""
import json

import numpy as np
import pytest

from vestomat import stories, stories_audit, stories_live
from vestomat.themes import state as theme_state

NOW, LATER = "2026-12-30T10:00:00+00:00", "2026-12-30T13:00:00+00:00"


def vector(angle: float) -> np.ndarray:
    """Сходство двух новостей — косинус разницы углов: 0.1 → 0.995 (копия), 0.3 → 0.955, 1.5 → 0.07."""
    return np.array([np.cos(angle), np.sin(angle)], dtype=np.float32)


def news(url: str, source: str, what: str = "", **kw) -> tuple[str, dict]:
    return url, {"title": what or url, "what": what or url, "source": source, "section": "state", "kind": "event",
                 "entities": ["Деян Шошкич"], "ru": {"title": what or url}, **kw}


def ask_with(**decisions):
    """Модель: decisions — {номер новости: (verdict, target)}; карточки — по названию темы, остальное — пусто."""
    def ask(system, content, schema, *args, **kw):
        ask.asked.append(system)
        if system == stories.SYSTEM_PROMPT:
            out = {"decisions": [{"id": k, "verdict": v, "target": t} for k, (v, t) in decisions.items()]}
        else:
            out = {k: [] for k in schema["properties"]}
        return out, {"in": 1, "out": 1, "usd": 0.0}
    ask.asked = []
    return ask


def consistent(state):
    """Каждая новость — ровно в одной теме, и тема про неё знает."""
    listed = [u for s in state["stories"].values() for u in s["urls"]]
    assert sorted(listed) == sorted(u for u, it in state["items"].items() if it["story"])
    assert all(u in state["stories"][it["story"]]["urls"] for u, it in state["items"].items() if it["story"])
    assert all(s["urls"] for s in state["stories"].values())


@pytest.fixture
def two_themes():
    """s0 — три новости трёх изданий, s1 — две новости двух изданий, темы похожи (0.955)."""
    state, vectors = stories.new_state(), {}
    for url, source, sid, angle in [("a1", "A", "s0", 0), ("a2", "B", "s0", 0), ("a3", "C", "s0", 0), ("b1", "A", "s1", 0.3), ("b2", "B", "s1", 0.3)]:
        if sid not in state["stories"]:
            assert stories._start(state, NOW) == sid
        stories._add(state, sid, *news(url, source), "join", NOW)
        vectors[url] = vector(angle)
    return state, vectors


def test_same_event_one_theme():
    state = stories.new_state()
    vectors = {"a": vector(0), "b": vector(0.3), "c": vector(1.5)}
    ask = ask_with(N0=("new", ""), N1=("same", "N0"))
    stories.update(state, [news("a", "A"), news("b", "B"), news("c", "C")], NOW, vectors, ask)
    consistent(state)
    where = {u: it["story"] for u, it in state["items"].items()}
    assert where["a"] == where["b"] != where["c"]
    assert state["items"]["c"]["verdict"] == "alone"  # ни на кого не похожа — модель не спрашиваем
    assert stories.visible(state, where["a"]) and not stories.visible(state, where["c"])


def test_copy_follows_original_without_model(two_themes):
    state, vectors = two_themes
    vectors["copy"], ask = vector(0.05), ask_with()
    stories.update(state, [news("copy", "D")], LATER, vectors, ask)
    assert state["items"]["copy"]["story"] == "s0" and stories.SYSTEM_PROMPT not in ask.asked
    consistent(state)


def test_join_and_bad_answers(two_themes):
    state, vectors = two_themes
    vectors |= {"n0": vector(-0.3), "n1": vector(0.8), "n2": vector(-0.52)}
    # S0 — первый кандидат первой новости; N1 — тема, которой нет; про N2 модель промолчала
    stories.update(state, [news("n0", "D"), news("n1", "D"), news("n2", "E")], LATER, vectors, ask_with(N0=("join", "S0"), N1=("join", "S99")))
    assert state["items"]["n0"]["story"] == "s0"
    assert state["items"]["n1"]["story"] not in ("s0", "s1") and state["items"]["n2"]["story"] not in ("s0", "s1", "")
    consistent(state)


def test_skips_opinions_and_known(two_themes):
    state, vectors = two_themes
    ask = ask_with()
    stories.update(state, [news("a1", "A"), news("o", "A", kind="opinion"), news("t", "A", section="trends")], LATER, vectors, ask)
    assert "o" not in state["items"] and "t" not in state["items"] and stories.SYSTEM_PROMPT not in ask.asked


def merge_answer(link):
    return {0: {"pairs": [{"id": "P0", "event_a": "повод", "event_b": "повод", "link": link}]}}


def test_merge_keeps_bigger_and_unmerges(two_themes):
    state, vectors = two_themes
    todo = stories.merge_todo(state, LATER, vectors)
    assert todo == [("s0", "s1")]
    same = stories.merge_answer(state, todo, merge_answer("same")[0], 0)
    assert stories.merge_apply(state, LATER, todo, same, {0}) == 1
    assert list(state["stories"]) == ["s0"] and state["merged"] == {"s1": "s0"}
    consistent(state)

    assert stories.unmerge(state, "s1", LATER) == "s1"
    assert set(state["stories"]["s1"]["urls"]) == {"b1", "b2"} and len(state["stories"]["s0"]["urls"]) == 3
    consistent(state)
    assert stories.merge_todo(state, LATER, vectors) == []  # разделили руками — склейка больше не предлагает


def test_merge_smaller_older_into_bigger(two_themes):
    state, vectors = two_themes
    for n in range(4):
        stories._add(state, "s1", *news(f"c{n}", "C"), "join", NOW)
    stories.merge_apply(state, LATER, [("s0", "s1")], {0: ("повод", "same")}, {0})
    assert list(state["stories"]) == ["s1"]  # адрес и название остаются у большой темы


def test_topic_is_not_merged_or_asked_again(two_themes):
    state, vectors = two_themes
    todo = stories.merge_todo(state, LATER, vectors)
    same = stories.merge_answer(state, todo, merge_answer("topic")[0], 0)
    assert same == {} and stories.merge_apply(state, LATER, todo, same, {0}) == 0
    assert stories.merge_todo(state, LATER, vectors) == []


def test_late_merge_answer_for_gone_theme(two_themes):
    state, _ = two_themes
    assert stories.merge_apply(state, LATER, [("s0", "s77")], {0: ("повод", "same")}, {0}) == 0
    consistent(state)


def test_big_cause_does_not_swallow_old_theme(two_themes):
    state, _ = two_themes
    for n in range(stories.BIG + 10):
        stories._add(state, "s1", *news(f"c{n}", "C"), "join", NOW)
    assert stories._cause_into_echo(state, "s0", "s1", "consequence") and not stories._cause_into_echo(state, "s0", "s1", "same")


def test_move_and_split(two_themes):
    state, _ = two_themes
    sid = stories.move(state, "a3", None, LATER)
    assert state["stories"][sid]["urls"] == ["a3"]
    assert stories.move(state, "a3", "s0", LATER) == "s0" and sid not in state["stories"]  # пустая тема исчезла
    consistent(state)


def test_forgets_only_old(two_themes):
    state, vectors = two_themes
    for u in ("b1", "b2"):
        state["items"][u]["seen"] = "2026-12-01T10:00:00+00:00"
    state["stories"]["s1"]["updated"] = "2026-12-01T10:00:00+00:00"
    theme_state.forget_old(state, vectors, NOW)
    assert list(state["stories"]) == ["s0"] and set(vectors) == {"a1", "a2", "a3"}


def test_state_survives_disk(two_themes, monkeypatch, tmp_path):
    state, vectors = two_themes
    monkeypatch.setattr(theme_state, "STATE_FILE", tmp_path / "cache" / "stories.json")
    monkeypatch.setattr(theme_state, "VECTORS_FILE", tmp_path / "cache" / "v.npz")
    theme_state.save_state(state, vectors)
    loaded, loaded_vectors = theme_state.load_state()
    assert loaded == state and set(loaded_vectors) == set(vectors)
    assert np.allclose(loaded_vectors["b1"], vectors["b1"], atol=1e-3)


def test_fingerprint():
    """Сменились правила раскладки (промпты, модели, пороги stories.py): темы попросят раскладку заново, это ≈$6.
    Раскладка прежняя годится — впишите прежний отпечаток в stories_live.SAME_RULES, новый — сюда,
    а что изменилось — в docs/rules-history.md."""
    assert stories_live.fingerprint() == "f2003f7926"


def test_recheck_sees_lead(two_themes):
    """31.12: о каком деле речь, было сказано только в подводке — перепроверка должна её видеть."""
    state, vectors = two_themes
    url, item = news("z1", "D", ru={"title": "z1", "summary": "в гараже правительства"})
    vectors[url] = vector(-0.6)  # 0.825 к s0 — слабый join
    seen = []

    def ask(system, content, schema, *args, **kw):
        if system == stories.SYSTEM_PROMPT:
            return {"decisions": [{"id": "N0", "verdict": "join", "target": "S0"}]}, {"in": 1, "out": 1, "usd": 0.0}
        seen.extend(json.loads(content)["news"])
        return {"news": [{"id": "N0", "event": "другое дело", "link": "repeat"}]}, {"in": 1, "out": 1, "usd": 0.0}

    stories.CANDIDATE_SIM, old = 0.8, stories.CANDIDATE_SIM
    try:
        stories._decide(state, [(url, item)], LATER, vectors, ask)
    finally:
        stories.CANDIDATE_SIM = old
    assert seen[0]["lead"] == "в гараже правительства"
    assert state["items"][url]["story"] not in ("s0", "s1")
    consistent(state)


def test_audit_moves_foreign_case_with_followers(two_themes):
    """Чужое дело началось со слабого join, следующие легли к нему уже с высоким сходством: проверка выносит все."""
    state, vectors = two_themes
    for k, (url, angle, sim) in enumerate([("z1", 0.6, 0.85), ("z2", 0.62, 0.97), ("z3", 0.64, 0.97), ("z4", 0.66, 0.98), ("a4", 0.02, 0.99)]):
        stories._add(state, "s0", *news(url, "DEFGH"[k], ru={"title": url, "summary": "гараж"}), "join",
                     f"2026-12-30T1{k + 1}:00:00+00:00", "s0", sim)
        vectors[url] = vector(angle)
    n = {u: it["n"] for u, it in state["items"].items()}
    state["top"] = {"2026-12-30": {"s0": 1.0}}
    state["audit_seen"] = {"s0": NOW}
    asked = {}

    def ask(system, content, schema, *args, **kw):
        data, out = json.loads(content), {k: [] for k in schema["properties"]}
        asked[system] = data
        if system == stories_audit.AUDIT_PROMPT:
            out = {"stories": [{"id": "S0", "findings": [{"kind": "foreign", "news": [n["z1"]], "why": "другое дело", "sure": True}]}]}
        elif system == stories_audit.VERIFY_PROMPT:
            out = {"groups": [{"id": g["id"], "name": "", "news": [{"id": x["id"], "event": "", "link": "repeat"} for x in g["news"]]}
                              for g in data["groups"]]}
        elif system == stories_audit.PLACE_PROMPT:
            out = {"groups": [{"id": "G0", "event": "", "target": ""}]}
        return out, {"in": 1, "out": 1, "usd": 0.0}

    stories_audit.run(state, "2026-12-30T17", ask, "2026-12-30T17:00:00+00:00", vectors)
    sent = asked[stories_audit.AUDIT_PROMPT]["stories"][0]
    assert [x["n"] for x in sent["news"]] == [n["z1"]] and sent["news"][0]["lead"] == "гараж"  # сильные join не читаем
    assert sent["known"] == ["a1", "a2", "a3"]  # не z2–z4
    theme = state["items"]["z1"]["story"]
    assert theme != "s0" and set(state["stories"][theme]["urls"]) == {"z1", "z2", "z3", "z4"}
    assert set(state["stories"]["s0"]["urls"]) == {"a1", "a2", "a3", "a4"}
    consistent(state)
