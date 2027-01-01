"""Текст статьи для описаний от ИИ (article_text.py): своя статья, целиком и без хвостов. Тексты выдуманы."""
import json

import pytest

from vestomat import article_text
from vestomat.article_text import CAP, extract, fold, matches, restore_head, tidy, words

TITLE = "Zatvoren most na Savi zbog radova"
LEAD = "Most će biti zatvoren za saobraćaj tri nedelje, a vozila će ići obilaznicom preko Obrenovca."
TEXT = [
    "Most na Savi kod Obrenovca biće zatvoren od ponedeljka zbog hitnih radova na kolovozu, saopštila je gradska uprava.",
    "Radovi će trajati tri nedelje, a vozila će ići obilaznicom preko Obrenovca, gde će saobraćaj regulisati policija.",
    "Autobusi na četiri linije menjaju trasu, a nova stajališta biće postavljena na obe strane reke do subote uveče.",
    "Direktor preduzeća rekao je da je oštećenje otkriveno prošlog meseca, tokom redovnog pregleda nosača mosta.",
    "Poslednji put most je obnavljan pre dvanaest godina, kada su radovi trajali dva meseca duže nego što je planirano.",
]
OTHER = [
    "Košarkaši su u dvorani pobedili goste iz Atine posle dva produžetka i plasirali se u sledeći krug takmičenja.",
    "Trener je posle utakmice pohvalio publiku i najavio da će tim u narednom kolu igrati bez povređenog kapitena.",
    "Ulaznice za revanš u prodaji su od srede, a navijači mogu da ih kupe na blagajnama dvorane i preko interneta.",
]


def ps(lines) -> str:
    return "".join(f"<p>{l}</p>" for l in lines)


def page(body: str, head: str = "", title: str = TITLE) -> bytes:
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>{head}</head><body>'
            f'<nav><a href="/">Naslovna</a><a href="/sport">Sport</a></nav>{body}'
            "<footer><p>Sva prava zadržana</p></footer></body></html>").encode()


def article(lines=TEXT, title: str = TITLE) -> str:
    return f'<div class="content"><h1>{title}</h1><div class="text">{ps(lines)}</div></div>'


def whole(rec: dict) -> bool:
    return rec["ok"] and all(l in rec["text"] for l in TEXT)


def test_plain_article():
    rec = extract(page(article()), TITLE, LEAD)
    assert whole(rec) and rec["text"].split("\n") == TEXT


def test_cyrillic_page_latin_title():
    assert words("Ђаци и учитељи у Чачку") == words("Đaci i učitelji u Čačku") and fold("Љиљана Џајић") == "ljiljana dzajic"
    cyrillic = ["Мост на Сави код Обреновца биће затворен од понедељка због хитних радова на коловозу, саопштила је градска управа.",
                "Радови ће трајати три недеље, а возила ће ићи обилазницом преко Обреновца, где ће саобраћај регулисати полиција.",
                "Аутобуси на четири линије мењају трасу, а нова стајалишта биће постављена на обе стране реке до суботе увече."]
    rec = extract(page(article(cyrillic, "Затворен мост на Сави због радова")), TITLE, LEAD)
    assert rec["ok"] and rec["text"].split("\n") == cyrillic


def test_next_article_of_endless_feed_stays_out():
    """Nova: под статьёй сразу следующая, целиком."""
    second = f'<div class="content"><h1>Košarkaši u sledećem krugu</h1><div class="text">{ps(OTHER * 6)}</div></div>'
    rec = extract(page(article() + second), TITLE, LEAD)
    assert whole(rec) and "Košarkaši" not in rec["text"]


@pytest.mark.parametrize("block", [
    f'<div class="related-news">{ps(OTHER[:1])}</div>', f'<div id="komentari">{ps(OTHER[:1])}</div>',
    f"<aside>{ps(OTHER[:1])}</aside>", f"<article>{ps(OTHER[:1])}</article>",
], ids=["по теме", "комментарии", "боковая колонка", "карточка"])
def test_foreign_blocks_inside_the_article(block):
    body = f'<div class="content"><h1>{TITLE}</h1><div class="text">{ps(TEXT[:3])}{block}{ps(TEXT[3:])}</div></div>'
    rec = extract(page(body), TITLE, LEAD)
    assert whole(rec) and "Košarkaši" not in rec["text"]


@pytest.mark.parametrize("body", [
    f"<nav>{article()}</nav>",
    f'<h1>{TITLE}</h1><div class="single-post comments-open">{ps(TEXT)}</div>',
    f'<h1>{TITLE}</h1><div class="single-post comments-open">{ps(TEXT)}</div><div class="meni">{'<a href="/">Naslovna</a> ' * 200}</div>',
    f'<h1>{TITLE}</h1><div class="single-post comments-open">{"<br><br>".join(TEXT)}</div>',
], ids=["nav", "класс комментариев", "и длинное меню", "и текст без абзацев"])
def test_wrapper_around_the_whole_article_is_kept(body):
    assert whole(extract(page(body), TITLE, LEAD))


def jsonld(body: str) -> str:
    data = {"@graph": [{"@type": "WebPage"}, {"@type": "NewsArticle", "articleBody": body}]}
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def test_json_ld():
    empty = f"<div><h1>{TITLE}</h1><div id='app'></div></div>"  # текст рисует скрипт, в разметке его нет
    rec = extract(page(empty, "<script type='application/ld+json'>{битый</script>" + jsonld("\n\n".join(TEXT))), TITLE, LEAD)
    assert whole(rec) and rec["how"] == "jsonld"
    rec = extract(page(empty, jsonld("&lt;p&gt;".join(["", *TEXT]).replace("&lt;p&gt;", "<p>").replace("Savi", "Savi&amp;nbsp;"))), TITLE, LEAD)
    assert rec["ok"] and "<p>" not in rec["text"] and "&" not in rec["text"]


def test_longer_of_page_and_json_ld():
    """Newsmax: в JSON-LD — пересказ; B92: наоборот, в разметке не всё."""
    rec = extract(page(article(), jsonld("\n".join(TEXT[:3]))), TITLE, LEAD)
    assert whole(rec) and rec["how"] == "dom"
    rec = extract(page(article(TEXT[:3]), jsonld("\n".join(TEXT))), TITLE, LEAD)
    assert whole(rec) and rec["how"] == "jsonld"


def test_page_without_the_article_is_refused():
    sport = f"<div>{ps(OTHER * 2)}</div>"
    for raw in (page(sport), page(f"<h1>{TITLE}</h1><p>Sadržaj je dostupan samo pretplatnicima.</p>"), b"", b"<html></html>"):
        assert not extract(raw, TITLE, LEAD)["ok"]


def test_other_article_at_the_same_address_is_refused():
    assert not extract(page(article(OTHER * 2, "Košarkaši u sledećem krugu")), TITLE, LEAD)["ok"]


def test_site_renamed_the_article():
    """Заголовок страницы уже другой, но текст — про то, что в ленте."""
    new = "Autobusi menjaju trasu, policija na obilaznici"
    assert whole(extract(page(article(TEXT, new), title=new), TITLE, LEAD))


def test_title_that_the_text_hardly_repeats():
    """Заголовок-образ и подводка не из текста: статью выдаёт тот же заголовок на странице."""
    title, lead = "Savski most: saobraćaj, terapija, čekaonica", "Naša redakcija pripremila obiman dosije: svedočenja, dokumenta, fotografije, mišljenja stručnjaka"
    assert not matches("\n".join(TEXT), title, lead)[0]
    assert whole(extract(page(article(TEXT, title + " - Novine")), title, lead))
    assert not extract(page(article(TEXT, "Savski most zatvoren")), title, lead)["ok"]
    assert not extract(page(article(OTHER * 2, title)), title, lead)["ok"]  # заголовок тот же, а вырезали не то


def test_extract_restores_the_first_paragraph(monkeypatch):
    lines = [TEXT[1], TEXT[0], *TEXT[2:]]

    def reader(html, favor_recall=False, **kw):
        return "\n".join(lines if favor_recall else lines[1:])

    monkeypatch.setattr(article_text.trafilatura, "extract", reader)
    rec = extract(page(article()), TITLE, LEAD)
    assert rec["how"] == "dom" and rec["text"].split("\n") == lines


def test_matches():
    text = "\n".join(TEXT)
    assert matches(text, TITLE, LEAD)[0]
    assert not matches(text[:200], TITLE, LEAD)[0]  # слишком коротко
    assert not matches("\n".join(OTHER), TITLE, LEAD)[0]
    menu = "\n".join(["Most na Savi", "Zatvoren zbog radova"] * 30)
    assert not matches(menu, TITLE, "")[0]  # слова те, но это меню


def test_tidy_drops_service_lines():
    lines = [TITLE, "Vesti", "Pročitajte još: vremenska prognoza", "© Sputnik / Ana Anić", "Beograd, 31.12.2026. u 10:30", "Foto: Tanjug", *TEXT[:2], "Preuzmite našu aplikaciju", "Gradilište, foto: Ana Anić", *TEXT[2:],
             "Komentari (12)", OTHER[0], OTHER[1]]
    assert tidy("\n".join(lines), TITLE).split("\n") == TEXT


@pytest.mark.parametrize("tail", ["Pratite nas na Fejsbuku i Instagramu", "(Tanjug, 30. decembar)", "Izvor: Beta", "Pretplatite se na naš newsletter",
                                  "Zabranjeno je preuzimanje sadržaja bez dozvole"])
def test_tidy_cuts_the_tail(tail):
    assert tidy("\n".join([*TEXT, tail]), TITLE).split("\n") == TEXT


def test_tidy_keeps_what_looks_like_service_but_is_news():
    lines = ["BEOGRAD", *TEXT[:2], "Ministar nije hteo da da komentar, a donacija za obnovu mosta stigla je iz Novog Sada prošle nedelje.",
             "Video snimak oštećenog nosača, koji je objavljen na društvenim mrežama, snimio je vozač autobusa dok je čekao u koloni na ulazu u grad.",
             *TEXT[2:]]
    assert tidy("\n".join(lines), TITLE).split("\n") == lines


def test_lost_first_paragraph_is_restored():
    """Nova: точный режим теряет первый абзац, широкий — видит; соседнюю строку не про то вместе с ним не берём."""
    rec = {"how": "dom", "text": "\n".join(TEXT[2:])}
    assert restore_head(rec, [("dom_recall", "\n".join([OTHER[0], *TEXT[1:]]))], TITLE, LEAD)["text"].split("\n") == TEXT[1:]
    assert restore_head(rec, [("dom_recall", "\n".join(TEXT[2:]))], TITLE, LEAD) == rec
    assert restore_head({**rec, "how": "jsonld"}, [("dom_recall", "\n".join(TEXT))], TITLE, LEAD)["text"] == rec["text"]


def test_tidy_drops_card_of_other_news():
    lines = [*TEXT[:3], "Košarkaši pobedili goste iz Atine posle dva produžetka", "Sport", *TEXT[3:]]
    assert tidy("\n".join(lines), TITLE).split("\n") == TEXT


def test_long_article_is_cut_between_paragraphs():
    long = [f"{n}. {TEXT[n % 5]}" for n in range(200)]
    got = tidy("\n".join(long), TITLE)
    assert CAP * 0.9 < len(got) <= CAP and got.split("\n") == long[:len(got.split("\n"))]
