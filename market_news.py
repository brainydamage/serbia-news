"""Новости для личного монитора Polymarket «Следующий премьер Сербии» (worker/src/market.js, к сайту не относится).

Каждая сборка берёт из архива новости, впервые увиденные в этой сборке, отбирает те, что о выборе премьера (мандатара)
или о кандидатах с рынка в связи с правительством, и шлёт их в worker (POST /market): тот присылает их в Telegram вместе
с ценами лидеров. Ошибка здесь сборку не роняет.
"""

import re
import sys
import traceback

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
# кандидаты с рынка (на 03.12.2026; новый появится — дописать): латиницей, сербской кириллицей и как в русском переводе.
# Распространённые фамилии — только с именем: Bratislav Gašić из СНС — не наш Jugoslav Gašić
CANDIDATES = re.compile(
    r"šoški|soskic|шошки"
    r"|jugoslav\w*\s+gaši|југослав\w*\s+гаши|югослав\w*\s+гашич"
    r"|sanj\w*\s+fric|сањ\w*\s+фриц|сан\w*\s+фриц"
    r"|brank\w*\s+milutinovi|бранк\w*\s+милутинови"
    r"|ilij\w*\s+srdanovi|илиј\w*\s+срданови|или\w*\s+срданович"
    r"|ivank\w*\s+popovi|иванк\w*\s+попови"
    r"|spasojevi\w*\s+brki|спасојеви\w*\s+брки|спасоевич\w*\s+бркич"
    r"|baucal|бауцал"
    r"|miloš\w*\s+pavlovi|милош\w*\s+павлови"
    r"|vasiljevi\w*\s+blagojevi|васиљеви\w*\s+благојеви|василевич\w*\s+благоевич"
    r"|el\s+sarag|ел\s+сараг|эль\s+сараг"
    r"|jov\w*\s+baki|јов\w*\s+баки|йов\w*\s+бакич"
    r"|aleksandr\w*\s+štimac|александр\w*\s+штимац",
    re.IGNORECASE,
)
# кандидат — в связи с правительством: премьер, мандатар, правительство, министр. «Кандидат» сюда не входит: Фриц и Бакич
# каждый день говорят о кандидате в президенты. Шошкич — фаворит рынка, о нём — всё
GOVERNMENT = re.compile(r"premijer|mandatar|\bvlad[aeiu]\b|ministar|премијер|премьер|мандатар|\bвлад[аеиу]\b|правительств|министр",
                        re.IGNORECASE)
SOSKIC = re.compile(r"šoški|soskic|шошки", re.IGNORECASE)
# мандатар и премьер бывают и не сербские: Республика Сербская (Додик), Черногория, Испания, Израиль… — такое без кандидата
# с рынка не шлём
ELSEWHERE = re.compile(
    r"republik\w*\s+srpsk|република\s+српск|республик\w*\s+сербск|dodik|додик|crn\w*\s+gor|црн\w*\s+гор|черногор"
    r"|španij|шпаниј|испани|hrvatsk|хрватск|хорвати|bih\b|бих\b|izrael|израел|израил|likud|ликуд|ajzenkot|ајзенкот",
    re.IGNORECASE)
LIMIT = 10  # за сборку — не больше стольких: остальное уже видно по ним


def matches(entry: dict) -> bool:
    ru = entry.get("ru") or {}
    text = " ".join([entry.get("title", ""), entry.get("summary", ""), ru.get("title", ""), ru.get("summary", "")])
    if SOSKIC.search(text) or (CANDIDATES.search(text) and GOVERNMENT.search(text)):
        return True
    return bool(SELECTION.search(text)) and not ELSEWHERE.search(text)


def send(archive: dict, since: str) -> None:
    """since — время начала сборки (UTC, ISO): новыми считаем новости, у которых seen не раньше."""
    try:
        fresh = [(url, a) for url, a in archive.items() if a.get("seen", "") >= since and matches(a)]
        if not fresh:
            return
        fresh.sort(key=lambda x: x[1].get("date") or x[1]["seen"])
        items = [{
            "url": url, "source": a.get("source", ""), "title": a.get("title", ""),
            "ru": (a.get("ru") or {}).get("title", ""), "date": a.get("date"),
        } for url, a in fresh[-LIMIT:]]
        print(f"Монитор Polymarket: {len(items)} новостей о выборе премьера", file=sys.stderr)
        reports_api({"items": items}, "market")
    except Exception:  # noqa: BLE001 — личный монитор, сайт важнее
        traceback.print_exc()
