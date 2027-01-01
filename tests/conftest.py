"""Тесты не ходят в сеть, не спрашивают модель и не трогают cache/ и site/."""
import socket

import pytest

from vestomat import budget


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    def refuse(*args, **kwargs):
        raise AssertionError("тест пошёл в сеть")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "REPORTS_URL", "REPORTS_TOKEN", "NEWS_HOOK_URL", "NEWS_HOOK_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(budget, "FILE", tmp_path / "cache" / "budget.json")
    monkeypatch.setattr(budget, "STORIES", tmp_path / "cache" / "stories.json")
