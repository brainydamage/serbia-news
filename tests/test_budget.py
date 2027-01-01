"""Дневной бюджет (budget.py): главное — не потратить больше $2 и не остановить основное раньше второстепенного."""
import json

import pytest

from vestomat import budget, translate


@pytest.fixture(autouse=True)
def plain_day(monkeypatch):
    monkeypatch.setattr(budget, "today", lambda: "2026-12-30")


def test_hard_limit_is_below_two_dollars():
    assert budget.HARD < 2


def test_step_stops_alone():
    budget.add("срочное", budget.LIMITS["срочное"])
    assert not budget.allowed("срочное") and budget.allowed("перевод")


def test_extras_wait_first():
    budget.add("перевод", 0.8)
    budget.add("раскладка", budget.EXTRAS_MAX - 0.8)
    assert not any(budget.allowed(step) for step in budget.EXTRAS)
    assert budget.allowed("перевод") and budget.allowed("срочное")


def test_digest_money_is_held():
    budget.add("перевод", 1.0)
    budget.add("раскладка", budget.HARD - budget.DIGEST_HOLD - 1.0)
    assert not budget.allowed("перевод") and budget.allowed(budget.DIGEST)


def test_nothing_after_hard_limit():
    for n in range(4):
        budget.add(f"шаг {n}", budget.HARD / 4)
    assert not any(budget.allowed(step) for step in [*budget.LIMITS, "другое"])


def test_batch_in_flight_counts():
    budget.reserve("merge", 1.0)
    assert budget.total() == 1.0
    budget.reserve("merge", 0)
    assert budget.total() == 0


def test_rebuild_is_outside_the_day():
    budget.add("раскладка", 6.0, rebuild=True)
    assert budget.total() == 0 and budget.allowed("раскладка")


def test_new_day(monkeypatch):
    budget.add("перевод", 1.8)
    monkeypatch.setattr(budget, "today", lambda: "2026-12-31")
    assert budget.total() == 0 and budget.allowed("перевод")


def test_lost_file_takes_spending_from_themes():
    budget.STORIES.parent.mkdir(parents=True)
    budget.STORIES.write_text(json.dumps({"spent": {"2026-12-30": {"usd": 7.5, "rebuild": 6.0}}}))
    assert budget.total() == pytest.approx(1.5)


def test_price_with_cache():
    used = {"in": 1_000_000, "out": 100_000, "write": 200_000, "read": 500_000}
    # 300 тыс. обычных + 200 тыс. × 2 + 500 тыс. × 0.1 = 750 тыс. входа
    assert translate.usd(used, (1.0, 5.0)) == pytest.approx(0.75 + 0.5)
