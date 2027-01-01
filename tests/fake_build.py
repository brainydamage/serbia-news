"""Сборка сайта целиком на выдуманных лентах: запускается в копии репозитория (test_build.py), часы стоят на AT.

Настоящее здесь всё, кроме сети, модели и векторов: их место занимают fetch, Model и embed."""
import hashlib
import json
import os
import socket
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import anthropic
import numpy as np
from freezegun import freeze_time

AT, MODE = sys.argv[1], sys.argv[2]
BROKEN = MODE == "broken"  # не открылась ни одна лента, кроме одной
# rules — сменились правила раскладки; rebuild — то же, и раскладка заново разрешена; crash — модель не отвечает темам
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["ANTHROPIC_API_KEY"] = "test"

FIRE = "Veliki požar u Beogradu, vatrogasci na terenu"
RU = {FIRE: "Большой пожар в Белграде, пожарные на месте", "Vlada usvojila predlog zakona broj": "Правительство приняло проект закона номер"}


def translate_title(title: str) -> str:
    text, _, n = title.rpartition(" ")
    return f"{RU[text]} {n}"


def blank(schema: dict):
    """Пустой ответ по схеме: модель «ничего не нашла»."""
    kind = schema.get("type")
    if "enum" in schema:
        return schema["enum"][0]
    if kind == "object":
        return {k: blank(schema["properties"][k]) for k in schema.get("required", [])}
    return {"array": [], "string": "", "boolean": False}.get(kind, 0)


class Model:
    messages = property(lambda self: self)

    def create(self, **request):
        from vestomat import stories
        content = request["messages"][-1]["content"]
        content = content if isinstance(content, str) else "".join(b["text"] for b in content)
        system = request["system"] if isinstance(request["system"], str) else request["system"][0]["text"]
        schema = request["output_config"]["format"]["schema"]
        fields = schema["properties"]
        if "items" in fields and "lead_ok" in fields["items"]["items"]["properties"]:  # перевод
            batch = json.loads(content)
            answer = {"items": [{"id": i["id"], "title": translate_title(i["title"]), "summary": "", "lead_ok": True, "kind": "event",
                                 "what": translate_title(i["title"]), "entities": [], "place": "", "topic": "society"} for i in batch]}
        elif system == stories.SYSTEM_PROMPT:  # раскладка: похожие — о том же, что первая из них
            ids = [k["id"] for k in json.loads(content)["news"]]
            answer = {"decisions": [{"id": k, "verdict": "same" if n else "new", "target": ids[0] if n else ""} for n, k in enumerate(ids)]}
        else:
            answer = blank(schema)
        usage = SimpleNamespace(input_tokens=100, output_tokens=10, cache_creation_input_tokens=0, cache_read_input_tokens=0)
        return SimpleNamespace(usage=usage, stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(answer))])


class CrashedModel(Model):
    def create(self, **request):
        raise RuntimeError("модель не отвечает")


def embed(texts):
    """Новости о пожаре похожи (≈0.93), остальные — нет."""
    out = []
    for t in texts:
        noise = np.random.default_rng(int(hashlib.sha1(t.encode()).hexdigest()[:8], 16)).normal(size=512)
        v = noise / np.linalg.norm(noise)
        if "пожар" in t.lower():
            v = 0.27 * v
            v[0] += 0.96
        out.append((v / np.linalg.norm(v)).astype(np.float32))
    return out


def refuse(*args, **kwargs):
    raise OSError("сети в тестах нет")


def main() -> int:
    from vestomat import build, stories, translate

    feeds = [s["feed"] for sec in json.loads(build.SOURCES.read_text("utf-8"))["sections"] if sec["id"] != "trends" for s in sec["sources"]]

    def fetch(url, *args, **kwargs):
        if url not in feeds or BROKEN and url != feeds[-1]:
            raise OSError("HTTP Error 415")
        n = feeds.index(url)
        title = f"{FIRE} {n}" if n < 4 else f"Vlada usvojila predlog zakona broj {n}"
        when = (datetime.now(timezone.utc) - timedelta(minutes=30 + n)).strftime("%a, %d %b %Y %H:%M:%S GMT")
        return (f"<rss><channel><item><title>{title}</title><link>https://example.rs/{n}</link>"
                f"<pubDate>{when}</pubDate></item></channel></rss>").encode()

    socket.socket.connect = refuse
    build.fetch = fetch
    stories.embed = embed
    client = CrashedModel if MODE == "crash" else Model
    anthropic.Anthropic = lambda **_: client()
    if MODE in ("rules", "rebuild"):
        stories.LAYOUT_VERSION += 1
    translate.connect = lambda: (SimpleNamespace(AuthenticationError=type("AuthenticationError", (Exception,), {})), Model())
    return build.main()


with freeze_time(AT, tick=True):
    sys.exit(main())
