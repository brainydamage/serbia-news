"""Страницы архива тем: /ru/arhiv/ и /sr/arhiv/."""
import html
import json
from datetime import datetime

from vestomat.themes.archive import arhiv_key
from vestomat.themes.state import ARHIV_DIR, ROOT, SOURCES_FILE, SR_SPECTRUM, asset, count, script

ARHIV_STYLE = asset("archive.css")
# поиск по архиву тем (index_entry): всё — латиницей без диакритики, так «Чупич», «Čupić» и «Чупић» — одно слово;
# каждое слово запроса должно найтись в названиях или итоге, совпадения в названии — выше, дальше — свежие
ARHIV_SEARCH = script("archive-search.js")
# архивная страница темы — одна на все темы: данные — /arhiv/t/<адрес>.json (archive_gone, write_arhiv), разметка —
# как у страницы темы (строки «время · издание заголовок», по дням)
ARHIV_VIEW = script("archive-view.js")


def arhiv_pages(state: dict, lang: str, L: dict, head, script: str, shown: list[str], days: list[dict]) -> None:
    """/{lang}/arhiv/ — дни по месяцам, /{lang}/arhiv/<день>/ — темы дня, /{lang}/arhiv/tema/ — архивная тема (ARHIV_VIEW).
    Ссылка темы дня — на её страницу, если тема сейчас в топе, иначе — на архивную."""
    e = html.escape
    root = ROOT / "site" / lang / "arhiv"
    page_slug = {sid: arhiv_key(state, sid) for sid in shown}

    def link(t: dict) -> str:
        sid = t["sid"] if t["sid"] in state["stories"] else ""
        return f'/{lang}/plot/{page_slug[sid]}/' if sid in page_slug else f'/{lang}/arhiv/tema/#{t["slug"]}'

    def long_day(day: str) -> str:
        d = datetime.fromisoformat(day).date()
        return (f"{L['days'][d.weekday()].capitalize()}, {d.day} {L['months'][d.month - 1]} {d.year}" if lang == "ru" else
                f"{L['days'][d.weekday()].capitalize()}, {d.day}. {L['months'][d.month - 1]} {d.year}.")

    def name(t: dict) -> str:
        """Сербского названия в записи дня может не быть (тема ушла из топа до архива) — тогда переведённое позже:
        из paged или из записи темы в архиве"""
        if lang == "ru":
            return t["ru"]
        if sr := t.get("sr") or state.get("paged", {}).get(t["sid"], {}).get("sr"):
            return sr
        try:
            return json.loads((ARHIV_DIR / "t" / f"{t['slug']}.json").read_text("utf-8")).get("sr") or t["ru"]
        except (OSError, ValueError):
            return t["ru"]

    for k, d in enumerate(days):
        items = "".join(
            f'<li><span class="rank">{n}</span><div><a href="{e(link(t))}">{e(name(t))}</a><p class="meta">'
            f'{count(t["news"], *L["news"])} · {count(t["outlets"], *L["outlets"])} {L["that_day"]}</p></div></li>'
            for n, t in enumerate(d["themes"], 1))
        prev = f'<a href="../{days[k - 1]["day"]}/">← {L["prev_day"]}</a>' if k else "<span></span>"
        after = f'<a href="../{days[k + 1]["day"]}/">{L["next_day"]} →</a>' if k + 1 < len(days) else "<span></span>"
        going = f' · {L["day_going"]}' if d.get("going") else ""
        out = root / d["day"]
        out.mkdir(parents=True, exist_ok=True)
        (out / "index.html").write_text(f"""{head(f"{L['title']}: {long_day(d['day'])} — Vestomat", f"{d['day']}/", base="arhiv", index=not d.get("going"))}
<a class="back" href="/{lang}/arhiv/">← {L["arhiv"]}</a>
<h1>{L["title"]}</h1>
<p class="lead">{e(long_day(d["day"]))} · {L["day_lead"]}{going}</p>
<ol class="dtop">{items}</ol>
<nav class="nav">{prev}{after}</nav>
</div>{script}</body></html>""", "utf-8")
    by_month = {}
    for d in reversed(days):
        by_month.setdefault(d["day"][:7], []).append(d)
    months = "".join(
        f'<h3 class="group">{L["months_nom"][int(m[5:]) - 1]} {m[:4]}</h3><ul class="dlist">' + "".join(
            f'<li><a href="{d["day"]}/">{e(long_day(d["day"]).split(", ", 1)[1].rsplit(" ", 1)[0])}, '
            f'{L["days"][datetime.fromisoformat(d["day"]).weekday()]}</a>'
            + (f' <span class="first">— {e(name(d["themes"][0]))}</span>' if d["themes"] else "") + '</li>' for d in ds)
        + '</ul>' for m, ds in by_month.items())
    root.mkdir(parents=True, exist_ok=True)
    search_cfg = {"lang": lang, "news": L["news"], **{k: L[k] for k in ("found_none", "live_now")}}
    (root / "index.html").write_text(f"""{head(f"{L['arhiv']} — Vestomat", "", base="arhiv", index=True)}
<a class="back" href="/{lang}/plot/">← {L["title"]}</a>
<h1>{L["arhiv"]}</h1>
<p class="lead">{L["arhiv_lead"]}</p>
<input class="arh-q" id="arh-q" type="search" autocomplete="off" placeholder="{e(L["find"])}" aria-label="{e(L["find"])}">
<div id="arh-res" hidden></div>
<div id="arh-days">{months or f"<p>{L['none']}</p>"}</div>
</div>{ARHIV_SEARCH.replace("/*CFG*/", json.dumps(search_cfg, ensure_ascii=False).replace("</", "<\\/"))}{script}</body></html>""", "utf-8")
    config = json.loads(SOURCES_FILE.read_text("utf-8"))
    cfg = {"lang": lang, "news": L["news"], "outlets": L["outlets"], "days": L["days"], "months": L["months"],
           "core": [c for c in SR_SPECTRUM if any(s["id"] == c for s in config["sections"])],
           "camps": {s["id"]: s["title"] if lang == "sr" else s.get("title_ru", s["title"]) for s in config["sections"]},
           **{k: L[k] for k in ("arhiv", "to_arhiv", "notfound", "notfound_lead", "live", "in_days", "wrote", "silent", "others")}}
    (root / "tema").mkdir(exist_ok=True)
    (root / "tema" / "index.html").write_text(f"""{head(f"{L['arhiv']} — Vestomat", "tema/", base="arhiv")}
<div id="arh"></div>
</div>{ARHIV_VIEW.replace("/*CFG*/", json.dumps(cfg, ensure_ascii=False).replace("</", "<\\/"))}{script}</body></html>""", "utf-8")
