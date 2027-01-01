"""Перевод (translate.py): что считать непереведённым, капс, имена, глоссарий."""
import json
from types import SimpleNamespace

import pytest

from vestomat import budget
from vestomat import translate as T


def rejected(title, ru, summary="", ru_summary="", **kw):
    return T.rejection({"title": title, "summary": summary}, {"title": ru, "summary": ru_summary}, **kw)


def test_good_translation():
    assert rejected("Vlada usvojila predlog budžeta za 2027. godinu", "Правительство приняло проект бюджета на 2027 год",
                    "Ministar finansija obrazložio predlog.", "Министр финансов представил проект.") is None


@pytest.mark.parametrize("title, ru, reason", [
    ("Vlada usvojila predlog budžeta", "", "пустой"),
    ("Vlada usvojila predlog budžeta", "Vlada usvojila predlog budžeta", "как в оригинале"),
    ("Almost sve o Vidi Petrović Škero", "Almost Vida Petrović", "пропала"),
    ("O pritiscima na Novu i Radar danas", "О притисцима на Нову и Радар данас још", "сербские слова"),
    ("Smenjen glavni urednik redakcije", "Уволен following редактора", "латиницей"),
    ("Zarić podneo ostavku na mesto", "Зарićем подано заявление", "двух алфавитов"),
    ("Dastin Hofman stiže u Beograd", "Даスティн едет в Белград", "посторонние буквы"),
    ("Protest zbog pada nadstrešnice u gradu", "Протест због пада надстрешнице у граду", ""),
])
def test_bad_translation(title, ru, reason):
    got = rejected(title, ru)
    assert got and reason in got


def test_lost_summary():
    assert "пропала" in rejected("Vest", "Новость", "Ovde je bila podvodka.", "")


def test_last_attempt_accepts_similar_words():
    title, ru = "Srednji kurs dinara prema evru", "Средний курс динара к евро"
    assert rejected(title, ru, strict=False) is None


@pytest.mark.parametrize("text, expected", [
    ("Бојана Лазић", "Бояна Лазич"), ("Љубиша Његош", "Любиша Негош"), ("Ђорђе", "Джордже"), ("Јован", "Йован"), ("Матељ", "Матель")])
def test_russify(text, expected):
    assert T.russify(text) == expected


def test_homoglyphs():
    assert T.fix_homoglyphs("Цацилендe") == "Цациленде"
    assert T.fix_homoglyphs("Зарićем и NATO") == "Зарićем и NATO"


def test_caps():
    assert T.fix_caps("ПРИЗНАНИЕ КОСОВА БУДЕТ УСЛОВИЕМ ЕС", {"косова"}) == "Признание Косова будет условием ЕС"
    assert T.fix_caps("СНС и РИК ответили") == "СНС и РИК ответили"


def test_caps_surname_hint():
    assert T.caps_surnames({"title": "MILATOVIĆ UPRAVO OTKRIO, ŽMIRIĆEVA ĆUTI"}) == {"Milatović": "Милатович", "Žmirić": "Жмирич"}


@pytest.mark.parametrize("title, prefix, rest", [
    ("(UŽIVO) ČLANOVI REM", "(ОНЛАЙН) ", "ČLANOVI REM"), ("УЖИВО Протест", "ОНЛАЙН ", "Протест"),
    ("Uživo prenos sednice", "", "Uživo prenos sednice"), ("UŽIVO", "", "UŽIVO")])
def test_live_tag(title, prefix, rest):
    assert T.split_live(title) == (prefix, rest)


def test_glossary(monkeypatch):
    names = [{"sr": "Poštanska štedionica", "ru": "Поштанска штедионица"}, {"sr": "NIS", "ru": "NIS"}, {"sr": "Novi Beograd", "ru": "Новый Белград"}]
    monkeypatch.setattr(T, "GLOSSARY", [(e, None if T.is_abbreviation(e["sr"]) else T.glossary_pattern(e["sr"])) for e in names])
    found = lambda title: [e["sr"] for e in T.glossary_for({"title": title})]
    assert found("Štrajk u Poštanskoj štedionici") == ["Poštanska štedionica"]
    assert found("Сједнице у Поштанској штедионици") == ["Poštanska štedionica"]
    assert found("НИС снизио цене") == ["NIS"] and found("Niš nisu osvojili") == []
    assert found("U novembru u Beogradu") == []


def test_glossary_file():
    """glossary.json пишет и бот: битый файл молча выключил бы весь глоссарий (load_glossary вернёт пусто)."""
    names = json.loads(T.GLOSSARY_FILE.read_text("utf-8"))["names"]
    assert names and all(e["sr"].strip() and e["ru"].strip() for e in names)
    assert len(T.GLOSSARY) == len(names)


def test_key_changes_with_text_and_glossary(monkeypatch):
    item = {"title": "Novi most na Savi", "summary": ""}
    key = T.text_key(item)
    assert key != T.text_key({**item, "title": "Novi most na Dunavu"})
    entry = {"sr": "Sava", "ru": "Сава"}
    monkeypatch.setattr(T, "GLOSSARY", [(entry, T.glossary_pattern("Sava"))])
    assert T.text_key({"title": "Most Sava", "summary": ""}) != key


USAGE = SimpleNamespace(input_tokens=1000, output_tokens=100, cache_creation_input_tokens=0, cache_read_input_tokens=0)


class Model:
    """Модель, отвечающая по списку: каждый ответ — {номер: перевод заголовка}."""

    def __init__(self, *answers):
        self.answers, self.asked, self.messages = list(answers), [], self

    def create(self, **request):
        self.asked.append(request)
        items = [{"id": n, "title": t, "summary": "", "lead_ok": True, "kind": "event", "what": t, "entities": ["Јован Лазић"],
                  "place": "", "topic": "politics"} for n, t in self.answers.pop(0).items()]
        return SimpleNamespace(usage=USAGE, stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps({"items": items}))])


@pytest.fixture
def site(monkeypatch, tmp_path):
    monkeypatch.setattr(T, "CACHE_FILE", tmp_path / "cache" / "translations.json")
    monkeypatch.setattr(T, "USAGE", {})

    def run(model, *titles):
        sources = [{"name": "A", "lang": "sr", "items": [{"title": t, "summary": "", "url": f"https://a.rs/{n}"} for n, t in enumerate(titles)]}]
        errors = SimpleNamespace(AuthenticationError=type("AuthenticationError", (Exception,), {}))
        monkeypatch.setattr(T, "connect", lambda: (errors, model))
        T.attach_translations(sources)
        return sources[0]["items"]
    return run


def test_retry_with_reason_then_cache(site):
    model = Model({"0": "Правительство приняло бюджет", "1": "Ministar podneo ostavku danas"}, {"0": "Министр подал в отставку"})
    titles = "Vlada usvojila budžet za narednu godinu", "Ministar podneo ostavku danas"
    items = site(model, *titles)
    assert [i["ru"]["title"] for i in items] == ["Правительство приняло бюджет", "Министр подал в отставку"]
    assert items[0]["entities"] == ["Йован Лазич"] and items[0]["lead"] == "title"
    assert "заголовок остался как в оригинале" in model.asked[1]["messages"][0]["content"]
    assert budget.spent("перевод") > 0
    again = Model()  # второй раз — из кэша, модель не спрашиваем
    assert [i["ru"]["title"] for i in site(again, *titles)] == [i["ru"]["title"] for i in items] and not again.asked


def test_untranslated_stays_original(site):
    title = "Ministar podneo ostavku danas"
    item, = site(Model(*[{"0": title}] * (1 + T.RETRIES)), title)
    assert "ru" not in item


def test_no_budget_no_requests(site):
    budget.add("перевод", budget.LIMITS["перевод"])
    model = Model()
    item, = site(model, "Ministar podneo ostavku danas")
    assert "ru" not in item and not model.asked
