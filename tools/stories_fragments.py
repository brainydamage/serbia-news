"""Замер дробления тем — без вызовов модели, векторы считаются локально (e5, как в сборке).

    .venv/bin/python -m tools.stories_fragments <stories.json>

stories.json — состояние сюжетов из сборки: gh run download <id> -n stories.
Обрывок — тема, которую потом влили в другую (склейка или команда merge): значит, её первую новость раскладка
положила не туда. Для каждого обрывка смотрим, что было в момент его первой новости:
- нужной темы ещё не было или она не обновлялась LIVE — ошибки раскладки нет;
- была, но сходство ниже CANDIDATE_SIM — её не нашёл поиск кандидатов;
- была среди похожих — модель её видела (если влезла в CANDIDATES лучших) и открыла новую тему, или новость
  положили верно, а перепроверка вынесла (verdict recheck).
Счёт — по дням первой новости обрывка. Свежие дни дозревают: склейка находит обрывки через часы и дни.
"""
import collections
import json
import sys
from datetime import datetime

import numpy as np

from vestomat import stories


def fragments(state: dict) -> list[dict]:
    items, by_part, found = state["items"], collections.defaultdict(list), []
    for url, item in items.items():
        if item.get("story"):
            by_part[item["part"]].append(url)
    done = set()
    for m in state.get("merges", []):
        for gone in m.get("parts", [m["gone"]]):
            if gone in done or gone not in by_part:
                continue
            done.add(gone)
            first = min(by_part[gone], key=lambda u: items[u].get("seen") or "")
            target = items[first]["story"]
            t = items[first].get("seen") or ""
            before = sorted((items[u].get("seen") or "", u) for u in state["stories"][target]["urls"]
                            if u in items and items[u].get("part") != gone and (items[u].get("seen") or "") < t)
            found.append({"gone": gone, "first": first, "t": t, "verdict": items[first].get("verdict"),
                          "before": [u for _, u in before[-stories.STORY_ITEMS:]],
                          "live": bool(before) and before[-1][0] >= (datetime.fromisoformat(t) - stories.LIVE).isoformat()})
    return found


def main(path: str) -> None:
    state = json.load(open(path))
    found = fragments(state)
    urls = list(dict.fromkeys(u for f in found for u in [f["first"], *f["before"]]))
    print(f"обрывков {len(found)}, векторов считать {len(urls)}…", file=sys.stderr, flush=True)
    vectors = dict(zip(urls, stories.embed([stories.text_of(state["items"][u]) for u in urls])))
    days = collections.defaultdict(collections.Counter)
    for f in found:
        if not f["live"]:
            kind = "не было"
        elif max(float(vectors[u] @ vectors[f["first"]]) for u in f["before"]) < stories.CANDIDATE_SIM:
            kind = "не нашёл поиск"
        elif f["verdict"] == "recheck":
            kind = "вынесла перепроверка"
        else:
            kind = "модель видела"
        days[f["t"][:10]][kind] += 1
    kinds = ["модель видела", "вынесла перепроверка", "не нашёл поиск", "не было"]
    print("день        всего  " + "  ".join(kinds))
    for day in sorted(days):
        c = days[day]
        print(f"{day}  {sum(c.values()):5}  " + "  ".join(f"{c[k]:{len(k)}}" for k in kinds))


if __name__ == "__main__":
    main(sys.argv[1])
