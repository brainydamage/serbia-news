"""Ведение тем в живой сборке: команды редактора, пакеты запросов к модели, предохранитель расходов."""
import json
from types import SimpleNamespace

import numpy as np
import pytest

from vestomat import budget, stories
from vestomat.themes import commands, model, names
from vestomat.themes import state as theme_state

from test_themes import NOW, consistent, two_themes  # noqa: F401 — two_themes — fixture

LATER = "2026-12-30T13:00:00+00:00"


@pytest.fixture
def run(two_themes, monkeypatch, tmp_path):  # noqa: F811
    """run(команда, …) → (состояние, итоги)."""
    state, vectors = two_themes
    monkeypatch.setattr(commands, "COMMANDS_FILE", tmp_path / "commands.json")

    def apply(*todo):
        first = state.get("commands_done", 0) + 1
        commands.COMMANDS_FILE.write_text(json.dumps({"commands": [{"id": first + k, **c} for k, c in enumerate(todo)]}))
        done = commands.apply_commands(state, vectors, LATER)
        consistent(state)
        return state, [c["result"] for c in done]
    return apply


def test_move_to_new_and_back(run):
    state, (result,) = run({"do": "move", "news": [1, 2], "to": "new"})
    assert result.startswith("✓") and state["items"]["a1"]["story"] == state["items"]["a2"]["story"] not in ("s0", "s1")
    state, (result,) = run({"do": "move", "news": ["a1", 2], "to": "s0"})
    assert result.startswith("✓") and len(state["stories"]["s0"]["urls"]) == 3


def test_merge_unmerge_split(run):
    state, results = run({"do": "merge", "story": "s1", "to": "s0"})
    assert list(state["stories"]) == ["s0"] and results[0].startswith("✓")
    state, results = run({"do": "unmerge", "story": "s1"}, {"do": "merge", "story": "s1", "to": "s0"}, {"do": "split", "parts": ["s1"]})
    assert all(r.startswith("✓") for r in results), results
    assert sorted(len(s["urls"]) for s in state["stories"].values()) == [2, 3]


def test_rename_is_pinned_until_returned(run):
    state, _ = run({"do": "rename", "story": "s0", "name": "Пожар в Белграде"})
    assert state["names"]["s0"] == state["pinned"]["s0"] == "Пожар в Белграде"
    state, _ = run({"do": "rename", "story": "s0"})
    assert "s0" not in state["pinned"]


def test_theme_by_address(run, two_themes):  # noqa: F811
    two_themes[0]["slugs"] = {"s1": "pozar-u-beogradu"}
    state, _ = run({"do": "rename", "story": "pozar-u-beogradu", "name": "Пожар"})
    assert state["names"] == {"s1": "Пожар"}


def test_bad_commands_explain_and_do_not_repeat(run):
    state, results = run({"do": "merge", "story": "s1", "to": "s99"}, {"do": "move", "news": 77, "to": "s0"},
                         {"do": "rename", "story": "net-takoj"}, {"do": "чушь"})
    assert all(r.startswith("✗ ") and len(r) > 5 for r in results), results
    assert len(state["stories"]) == 2 and state["commands_done"] == 4
    assert commands.apply_commands(state, {}, LATER) == []


CALL = (stories.MERGE_PROMPT, "{}", stories.MERGE_SCHEMA, "low", stories.MODEL, None)


class Batches:
    """Пакеты модели: ready — ответила ли она; broken — сервис недоступен."""
    messages = property(lambda self: SimpleNamespace(batches=self))

    def __init__(self, ready=True, broken=False):
        self.ready, self.broken, self.sent = ready, broken, []

    def create(self, requests):
        if self.broken:
            raise RuntimeError("недоступно")
        self.sent = requests
        return SimpleNamespace(id="b1")

    def retrieve(self, _):
        if self.broken:
            raise RuntimeError("недоступно")
        return SimpleNamespace(processing_status="ended" if self.ready else "in_progress")

    def results(self, _):
        usage = SimpleNamespace(input_tokens=1_000_000, output_tokens=0, cache_creation_input_tokens=0, cache_read_input_tokens=0)
        message = lambda text: SimpleNamespace(usage=usage, stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])
        yield SimpleNamespace(custom_id="1", result=SimpleNamespace(type="succeeded", message=message('{"pairs": []}')))
        yield SimpleNamespace(custom_id="0", result=SimpleNamespace(type="errored"))
        yield SimpleNamespace(custom_id="2", result=SimpleNamespace(type="succeeded", message=message("{обрыв")))


def send(client, state, ask=lambda *a: ({"pairs": []}, {"usd": 0.5})):
    return model.send(client, state, "merge", [CALL] * 3, {"todo": []}, NOW, ask)


def test_batch_goes_and_comes_back():
    state, client, spent = {}, Batches(ready=False), []
    assert send(client, state) is None and len(client.sent) == 3
    assert budget.total() > 0  # ещё не оплачен, но место под него занято
    spend = lambda step, usage: spent.append((step, usage["usd"]))
    assert model.collect(client, state, LATER, spend) == {} and "merge" in state["batches"]
    client.ready = True
    sent, answers, usd = model.collect(client, state, LATER, spend)["merge"]
    assert sent["todo"] == [] and answers == {1: {"pairs": []}} and state["batches"] == {}
    assert spent == [("склейка", pytest.approx(stories.PRICES[stories.MODEL][0] / 2))]  # за пакет — половина цены
    assert budget.total() == 0


def test_batch_refused_asks_at_once():
    state = {}
    answers, usd = send(Batches(broken=True), state)
    assert sorted(answers) == [0, 1, 2] and usd == 1.5 and not state.get("batches")


def test_lost_batch_is_forgotten_after_two_days():
    state = {}
    send(Batches(), state)
    for now, kept in ((LATER, True), ("2027-01-02T13:00:00+00:00", False)):
        model.collect(Batches(broken=True), state, now, None)
        assert ("merge" in state["batches"]) == kept


def test_spend_guard(monkeypatch):
    monkeypatch.setattr(model, "SPEND_ALERTS", [])
    state = {}
    spend = model.spender(state, "2026-12-30")
    usage = {"in": 1, "out": 1, "read": 0, "usd": budget.LIMITS.get("имена", budget.LIMIT)}
    spend("имена", usage)
    spend("имена", usage)
    assert not spend.allowed("имена") and spend.allowed("раскладка")
    assert len([a for a in model.SPEND_ALERTS if "«имена»" in a]) == 1  # одно сообщение за день
    assert state["spent"]["2026-12-30"]["steps"]["имена"]["calls"] == 2
    with pytest.raises(model.SpendStop):
        model.ask_with_spending(None, spend)(names.NAME_PROMPT, "{}", {})


def test_late_and_gone_outlets(two_themes):  # noqa: F811
    state, vectors = two_themes
    assert theme_state.late("2026-12-01T10:00:00+00:00", NOW) and not theme_state.late("2026-12-30T09:00:00+00:00", NOW)
    assert theme_state.drop_gone_sources(state, vectors, {"B", "C"}) == 2
    assert "a1" not in state["items"] or not state["items"]["a1"].get("story")
    assert isinstance(vectors["a2"], np.ndarray)
