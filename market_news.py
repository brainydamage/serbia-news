"""Новости для личного монитора Polymarket «Следующий премьер Сербии» (worker/src/market.js, к сайту не относится).

Каждая сборка берёт из архива новости, впервые увиденные в этой сборке, отбирает те, что о выборе премьера (мандатара)
или упоминают кандидатов с рынка, и шлёт их в worker (POST /market) с пометками: какие кандидаты (mentions) и о выборе ли
премьера (selection), а также темой сайта (story), если сюжеты её уже дали: build.py зовёт send после разбора тем. Worker
сразу присылает новую тему о выборе премьера (одной строкой, пересказы её же — нет), остальное — в сводку раз в 3 часа.
Ошибка здесь сборку не роняет.
"""

import json
import re
import sys
import traceback
from pathlib import Path

from translate import reports_api

# выбор премьера как таковой: мандатар, кандидат в премьеры, выбор премьера, «ветирование» кандидатов
SELECTION = re.compile(
    r"mandatar|мандатар"
    r"|kandidat\w*\s+za\s+(premijer|predsednika\s+vlade|mandatar)"
    r"|кандидат\w*\s+за\s+(премијер|председника\s+владе|мандатар)|кандидат\w*\s+в\s+премьер"
    r"|izbor\w*\s+(premijer|mandatar)|избор\w*\s+(премијер|мандатар)|выбор\w*\s+премьер"
    r"|vetir|ветир",
    re.IGNORECASE,
)
# кандидаты с рынка (на 03.12.2026; новый появится — дописать): имя как на Polymarket → как найти его в тексте: латиницей,
# сербской кириллицей и как в русском переводе. Распространённые фамилии — только с именем: Bratislav Gašić из СНС — не наш
# Jugoslav Gašić
NAMES = {
    "Dejan Šoškić": r"šoški|soskic|шошки",
    "Jugoslav Gašić": r"jugoslav\w*\s+gaši|југослав\w*\s+гаши|югослав\w*\s+гашич",
    "Sanja Fric": r"sanj\w*\s+fric|сањ\w*\s+фриц|сан\w*\s+фриц",
    "Branko Milutinović": r"brank\w*\s+milutinovi|бранк\w*\s+милутинови",
    "Ilija Srdanović": r"ilij\w*\s+srdanovi|илиј\w*\s+срданови|или\w*\s+срданович",
    "Ivanka Popović": r"ivank\w*\s+popovi|иванк\w*\s+попови",
    "Vesna Spasojević Brkić": r"spasojevi\w*\s+brki|спасојеви\w*\s+брки|спасоевич\w*\s+бркич",
    "Aleksandar Baucal": r"baucal|бауцал",
    "Miloš Pavlović (former dean of FDU)": r"miloš\w*\s+pavlovi|милош\w*\s+павлови",
    "Milica Vasiljević Blagojević": r"vasiljevi\w*\s+blagojevi|васиљеви\w*\s+благојеви|василевич\w*\s+благоевич",
    "Sarah El Sarag": r"el\s+sarag|ел\s+сараг|эль\s+сараг",
    "Jovo Bakić": r"jov\w*\s+baki|јов\w*\s+баки|йов\w*\s+бакич",
    "Aleksandra Štimac": r"aleksandr\w*\s+štimac|александр\w*\s+штимац",
}
# фамилия без имени — тоже он, если в тексте нет известного тёзки и речь о выборе премьера (CONTEXT): в статье имя часто
# только в первом упоминании, а в заголовке его нет вовсе («Gašić o lobiranju»). Без CONTEXT 07.12 за Югослава сошёл
# Марко Гашич, председатель общины Инджия, арестованный и ушедший в отставку
SURNAMES = {
    "Jugoslav Gašić": (r"\bgaši[ćc]|\bгашић|\bгашич", r"bratislav|братислав|marko\s+gaši|марко\s+гаши|inđij|indjij|инђиј|инджи"),
    "Ilija Srdanović": (r"\bsrdanovi|\bсрданови", r"(?!)"),
}
CONTEXT = re.compile(r"premijer|mandatar|predsedni\w*\s+vlade|plenum|премијер|мандатар|пленум|премьер|студент|student",
                     re.IGNORECASE)
NAME_RES = {name: re.compile(rx, re.IGNORECASE) for name, rx in NAMES.items()}
SURNAME_RES = {name: (re.compile(rx, re.IGNORECASE), re.compile(ex, re.IGNORECASE)) for name, (rx, ex) in SURNAMES.items()}
# кандидат — вместе с премьерством: премьер, мандатар, председатель правительства. Не «влада» и не «министр»: так 05.12
# в «выбор премьера» попали Бакич о кресле министра полиции и Бауцал о гололёде
PREMIER = re.compile(r"premijer|mandatar|predsedni\w*\s+vlade|премијер|мандатар|председни\w*\s+владе|премьер"
                     r"|глав\w*\s+правительств|председател\w*\s+правительств", re.IGNORECASE)
# мандатар и премьер бывают и не сербские: Республика Сербская (Додик), Черногория, Испания, Израиль… — такое без кандидата
# с рынка не шлём
ELSEWHERE = re.compile(
    r"republik\w*\s+srpsk|република\s+српск|республик\w*\s+сербск|dodik|додик|crn\w*\s+gor|црн\w*\s+гор|черногор"
    r"|španij|шпаниј|испани|hrvatsk|хрватск|хорвати|bih\b|бих\b|izrael|израел|израил|likud|ликуд|ajzenkot|ајзенкот",
    re.IGNORECASE)
LIMIT = 20  # за сборку — не больше стольких: остальное уже видно по ним
STORIES = Path(__file__).parent / "cache" / "stories.json"  # состояние сюжетов (stories_live.STATE_FILE)


def story_of() -> dict:
    """url → тема сайта (sNNN). Нет файла или он битый — пусто: тогда worker склеит пересказы по похожим заголовкам."""
    try:
        items = json.loads(STORIES.read_text("utf-8")).get("items", {})
    except (OSError, ValueError):
        return {}
    return {url: it["story"] for url, it in items.items() if isinstance(it, dict) and it.get("story")}


def text_of(entry: dict) -> str:
    ru = entry.get("ru") or {}
    return " ".join([entry.get("title", ""), entry.get("summary", ""), ru.get("title", ""), ru.get("summary", "")])


def mentions(text: str) -> list[str]:
    """Кандидаты с рынка, о которых новость (имена как на Polymarket)."""
    found = [name for name, rx in NAME_RES.items() if rx.search(text)]
    if CONTEXT.search(text):
        found += [name for name, (rx, ex) in SURNAME_RES.items()
                  if name not in found and rx.search(text) and not ex.search(text)]
    return found


def selection(text: str, names: list[str]) -> bool:
    """Новость о выборе премьера — её шлём всегда; остальные упоминания кандидатов worker шлёт, только если кандидат
    отмечен (/focus)."""
    if ELSEWHERE.search(text):
        return False
    return bool(SELECTION.search(text) or (names and PREMIER.search(text)))


def send(archive: dict, since: str) -> None:
    """since — время начала сборки (UTC, ISO): новыми считаем новости, у которых seen не раньше."""
    try:
        fresh = []
        for url, a in archive.items():
            if a.get("seen", "") < since:
                continue
            text = text_of(a)
            names = mentions(text)
            if names or selection(text, names):
                fresh.append((url, a, names, selection(text, names)))
        if not fresh:
            return
        fresh.sort(key=lambda x: x[1].get("date") or x[1]["seen"])
        story = story_of()
        items = [{
            "url": url, "source": a.get("source", ""), "title": a.get("title", ""),
            "ru": (a.get("ru") or {}).get("title", ""), "date": a.get("date"), "mentions": names, "selection": sel,
            "story": story.get(url),
        } for url, a, names, sel in fresh[-LIMIT:]]
        print(f"Монитор Polymarket: {len(items)} новостей о выборе премьера и кандидатах", file=sys.stderr)
        reports_api({"items": items}, "market")
    except Exception:  # noqa: BLE001 — личный монитор, сайт важнее
        traceback.print_exc()
