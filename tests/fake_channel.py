"""Модель и worker понарошку — для Live и сводки: что спросили у модели и что ушло бы в Telegram."""
import json
import sys
from types import SimpleNamespace

from vestomat import stories, translate

SIDES = ["independent", "mainstream", "state", "progov"]


class Channel:
    """answers — схема ответа → ответы модели по очереди (последний повторяется; исключение — модель упала);
    ok — принимает ли worker; sent — что он получил: [(путь, данные)]."""

    def __init__(self, monkeypatch):
        self.answers, self.asked, self.sent, self.spent = [], [], [], []
        self.ok, self.allowed, self.get = True, True, {}
        client = SimpleNamespace(messages=SimpleNamespace(create=self._create))
        monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=lambda **kw: client))
        monkeypatch.setattr(translate, "reports_api", self._api)

    def answer(self, schema: dict, *answers) -> None:
        self.answers = [(s, a) for s, a in self.answers if s is not schema] + [(schema, list(answers))]

    def questions(self, schema: dict) -> list[dict]:
        """Что спросили у модели с этой схемой: вход каждого запроса."""
        return [content for s, content in self.asked if s is schema]

    def _create(self, **request):
        schema = request["output_config"]["format"]["schema"]
        self.asked.append((schema, json.loads(request["messages"][0]["content"])))
        queue = next((a for s, a in self.answers if s is schema), None)
        assert queue, "модель спросили о том, чего тест не ждал"
        out = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(out, Exception):
            raise out
        return SimpleNamespace(
            stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(out))],
            usage=SimpleNamespace(input_tokens=1000, output_tokens=100, cache_creation_input_tokens=0, cache_read_input_tokens=0))

    def _api(self, data=None, path="reports"):
        if data is None:
            return self.get
        self.sent.append((path, json.loads(json.dumps(data))))
        return {"ok": True, "to": "канал", "fixed": True} if self.ok else None

    @property
    def spender(self):
        """Счётчик расходов, как themes.model.spender: вызывается и отвечает, можно ли ещё тратить."""
        def spend(step, usage):
            self.spent.append(step)
        spend.allowed = lambda step: self.allowed
        return spend


def theme(state: dict, name: str, seen: str, outlets: int = 8, sides: int = 4, **item) -> str:
    """Тема: по одной новости от outlets изданий, стороны по кругу; все увидены в seen."""
    sid = stories._start(state, seen)
    state.setdefault("names", {})[sid] = name
    for k in range(outlets):
        add(state, sid, seen, f"Издание{k}", SIDES[k % sides], f"{name}, заголовок {k}", **item)
    return sid


def add(state: dict, sid: str, seen: str, source: str, side: str, title: str, **item) -> str:
    url = f"https://news.rs/{sid}/{len(state['items'])}"
    stories._add(state, sid, url, {"title": title, "what": "", "source": source, "section": side}, "join", seen)
    state["items"][url].update(item)  # published и прочее сборка дописывает после раскладки
    return url
