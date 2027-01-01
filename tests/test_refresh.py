"""Глоссарий исправили (since): новости архива, ушедшие из лент, переводятся заново один раз."""
from vestomat import translate

SINCE = "2027-01-01T00:00:00+00:00"


def entry(title, last_seen, **kw):
    return {"title": title, "summary": "", "ru": {"title": "старый", "summary": ""}, "lang": "sr",
            "seen": "2026-12-31T10:00:00+00:00", "last_seen": last_seen, **kw}


def test_refresh_archive(monkeypatch):
    word = {"sr": "Žmirić", "ru": "Жмирич", "since": SINCE}
    monkeypatch.setattr(translate, "GLOSSARY", [(word, translate.glossary_pattern("Žmirić"))])
    monkeypatch.setattr(translate, "connect", lambda: (None, object()))
    monkeypatch.setattr(translate.budget, "allowed", lambda step: True)
    asked = []

    def batch(client, items, *args, **kw):
        asked.append([url for url, _ in items])
        return {url: {"title": "новый", "summary": "подводка"} for url, _ in items if url != "fails"}

    monkeypatch.setattr(translate, "translate_batch", batch)
    old, new = "2026-12-31T12:00:00+00:00", "2027-01-01T01:00:00+00:00"
    archive = {"gone": entry("UŽIVO: Žmiriću produžen pritvor", old), "fails": entry("Žmirić u sudu", old),
               "in-feed": entry("Žmirić u sudu", new), "other": entry("Vučić u Nišu", old),
               "russian": entry("Žmirić", old, lang="ru")}
    assert translate.refresh_archive(archive) == 2
    assert asked == [["gone", "fails"], ["fails"]]  # отбракованный — ещё раз
    assert archive["gone"]["ru"]["title"].endswith("новый") and archive["gone"]["again"] == SINCE
    assert archive["fails"]["ru"]["title"] == archive["in-feed"]["ru"]["title"] == "старый"
    assert translate.refresh_archive(archive) == 0 and len(asked) == 2
