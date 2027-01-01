"""Служебная страница /plot/ (не индексируется): как разложились новости и сколько это стоило."""
import html
from collections import Counter
from datetime import datetime, timezone

import numpy as np

from vestomat import stories
from vestomat.themes.state import LOCAL_TZ, NEWS, OUTLETS, PAGE_WINDOW, ROOT, START, by_steps, count, headline_of, page_stories
from vestomat.themes.model import BATCH_KINDS

PAGE_DIR = ROOT / "site" / "plot"
LINK_NAMES = {"same": "то же событие", "development": "развитие", "consequence": "последствие", "reaction": "реакция"}


def write_page(state: dict, vectors: dict, sections: dict, error: str = "") -> None:
    """site/plot/index.html — статичная страница: видимые сюжеты за PAGE_WINDOW, крупные сверху; у каждого видимого
    сюжета — своя страница site/plot/sX/."""
    e = html.escape
    names = state.get("names", {})
    now = state.get("built") or datetime.now(timezone.utc).isoformat(timespec="seconds")
    cutoff = (datetime.fromisoformat(now) - PAGE_WINDOW).isoformat()
    shown, heats, visible_count = page_stories(state, now)

    def sources(sid):
        return {state["items"][u]["source"] for u in state["stories"][sid]["urls"]}

    def local_time(iso: str) -> str:
        return datetime.fromisoformat(iso).astimezone(LOCAL_TZ).strftime("%d.%m %H:%M")

    def headline(urls: list[str]) -> str:
        return headline_of(state, vectors, urls)

    def closest(urls: list[str], among: list[str]) -> dict[str, tuple[float, int]]:
        """Для каждой новости urls — лучшее сходство с новостями among (кроме неё самой) и номер той новости."""
        have = [u for u in urls if u in vectors]
        other = [u for u in among if u in vectors]
        if not have or not other:
            return {}
        sims = np.stack([vectors[u] for u in have]).astype(np.float32) @ np.stack([vectors[u] for u in other]).astype(np.float32).T
        sims[np.array(have)[:, None] == np.array(other)[None, :]] = -1
        return {u: (float(sims[n].max()), int(sims[n].argmax())) for n, u in enumerate(have)}

    def sim_mark(sim: float | None) -> str:
        """Сходство цифрой: ниже RECHECK_SIM — жёлтым, ниже CANDIDATE_SIM — красным."""
        if sim is None or sim < -0.5:
            return ""
        level = "low" if sim < stories.CANDIDATE_SIM else "mid" if sim < stories.RECHECK_SIM else "ok"
        return f' · <span class="sim {level}">{sim:.3f}</span>'

    opened = {}  # (сюжет, время) → номера новостей, открывших его одной сборкой
    for it in state["items"].values():
        if it["history"][0]["story"] and it["history"][0]["why"] not in ("join", "copy"):
            opened.setdefault((it["history"][0]["story"], it["history"][0]["t"]), []).append(it["n"])

    def how(u: str, here: str = "", link=None, sim: bool = False) -> str:
        """Что случилось с новостью — словами: как попала в сюжет и куда её потом переносили. here — сюжет, в котором
        её показываем («этот сюжет»); link — как писать другой сюжет (ссылкой или текстом)."""
        it = state["items"][u]

        def where(sid: str) -> str:
            if sid == here:
                return "этот сюжет"
            return link(sid) if link else e(sid + (f' «{names[sid]}»' if sid in names else ""))

        first, *later = it["history"]
        if not first["story"]:
            text = "без сюжета: модель не поняла, о чём новость"
        elif first["why"] == "join":
            text = f'модель добавила в {where(first["story"])}' + (
                f' (сходство {first["sim"]:.3f})' if sim and first.get("sim") else "")
        elif first["why"] == "copy":
            text = f'копия №{first.get("of", "?")} — легла за ней в {where(first["story"])}' + (
                f' (сходство {first["sim"]:.3f})' if sim and first.get("sim") else "")
        else:
            others = sorted(m for m in opened.get((first["story"], first["t"]), []) if m != it["n"])
            text = (f'открыла {where(first["story"])}' + (" вместе с " + ", ".join(f"№{m}" for m in others) if others else "")
                    + {"alone": ": похожих сюжетов не было", "new": ": модель сочла событие новым",
                       "unclear": ": модель не поняла, о чём новость"}.get(first["why"], ""))
        steps = {"recheck": "перепроверка не согласилась{event} — новость ушла в {}", "merge": "её сюжет {from_} влит в {}{event}",
                 "line": "выделена отдельным событием в {}", "move": "перенесена командой /move в {}", "split": "отделена командой /split в {}",
                 "unmerge": "склейка отменена командой /unmerge — вернулась в {}"}
        for h in later:
            text += "; " + steps.get(h["why"], h["why"] + " → {}").format(
                where(h["story"]) if h["story"] else "без сюжета", from_=e(h.get("from") or "—"),
                event=(f" ({e(h['link'])}: {e(h['event'])})" if h.get("link") else f" (общее: {e(h['event'])})")
                if h.get("event") else "")
        return text

    def item_row(u: str, it: dict, extra: str) -> str:
        what = it.get("what", "")
        anchor = f' id="n{it["n"]}"' if it.get("n") is not None else ""  # ссылки из отчёта проверки тем ведут сюда
        return (f'<li{anchor}><span class="meta">№{it.get("n", "")} ·{local_time(it.get("published", it["seen"]))} · {e(it["source"])} · '
                f'{e(sections.get(it["section"], it["section"]))}{extra}</span><br>'
                f'<a href="{e(u)}" rel="noopener" target="_blank">{e(it["title"])}</a>'
                f'{f"<br><span class=what>{e(what)}</span>" if what and what != it["title"] else ""}</li>')

    children = {}  # сюжет → выделенные из него
    for child, parent in state.get("spun", {}).items():
        children.setdefault(parent, []).append(child)

    def page_link(sid: str) -> str:  # абсолютная ссылка: работает и на главной, и на странице сюжета
        text = sid + (f' «{names[sid]}»' if sid in names else "")
        return (f'<a href="/plot/{sid}/" target="_blank">{e(text)}</a>' if stories.visible(state, sid)
                else e(text)) if sid in state["stories"] else e(sid)

    def lines_note(sid: str) -> str:
        """Отдельные события, выделенные из сюжета в свои (stories.find_lines), — или что их не нашлось."""
        check = state.get("lines", {}).get(sid)
        why = {line.get("to"): line["why"] for c in state.get("lines", {}).values() for line in c["found"]}
        out = [c for c in children.get(sid, []) if c in state["stories"]]
        checked = (f'проверено {e(local_time(check["t"]))}, когда в сюжете стало {count(check["size"], *NEWS)}'
                   if check else "")
        if out:
            return ('<div class="lines">Из этого сюжета ушли в свои сюжеты (новости перенесены туда):<ul>'
                    + "".join(f'<li>→ {page_link(c)} — {count(len(state["stories"][c]["urls"]), *NEWS)}'
                              f'{" · " + e(why[c]) if c in why else ""}</li>' for c in out)
                    + f'</ul><span class="meta">{checked}</span></div>')
        if check and not check["found"]:
            return f'<p class="meta">Отдельных событий внутри не нашлось: {checked}.</p>'
        return ""

    came = {}  # часть → склейка, которой она пришла: своя склейка сюжета-части важнее той, что принесла её в составе другого
    for m in state.get("merges", []):
        for p in m["parts"]:
            if p == m["gone"] or p not in came:
                came[p] = m

    def chain(sid: str) -> list[dict]:
        """Сюжет как цепочка событий — проба двух уровней (заметка «Событие и цепочка»): событие — часть сюжета
        (stories.py: сюжет, в котором новость появилась), связь — та, что назвала склейка (журнал state["merges"]).
        Часть, пришедшая как same, — то же событие, что и то, в которое её влили. По времени первой новости;
        у события: urls, link, event (общее по словам склейки), parent — к какому событию связь, t — когда влито."""
        by_part = {}
        for u in state["stories"][sid]["urls"]:
            by_part.setdefault(state["items"][u]["part"], []).append(u)

        def first(urls: list[str]) -> str:
            return min(state["items"][u].get("published", state["items"][u]["seen"]) for u in urls)

        root = sid if sid in by_part else min(by_part, key=lambda p: first(by_part[p]))

        def parent(p: str) -> str:
            keep = came[p]["keep"] if p in came else root
            return keep if keep in by_part and keep != p else root

        def event_of(p: str) -> str:  # same — в то же событие; круг (склеили, отменили, склеили иначе) обрываем
            seen = set()
            while p != root and p not in seen and came.get(p, {}).get("link") == "same":
                seen.add(p)
                p = parent(p)
            return p

        events = {}
        for p, urls in by_part.items():
            events.setdefault(event_of(p), []).extend(urls)
        out = [{"part": p, "urls": urls, "first": first(urls), "main": p == root,
                **({"link": came[p].get("link"), "event": came[p].get("event"), "t": came[p]["t"],
                    "parent": event_of(parent(p))} if p in came and p != root else {})}
               for p, urls in events.items()]
        return sorted(out, key=lambda ev: ev["first"])

    chains = {}

    def chain_note(sid: str) -> str:
        """Цепочка событий сюжета, если их больше одного: строка на событие. Новости ниже — по-прежнему общим списком."""
        chains[sid] = events = chain(sid)
        if len(events) < 2:
            return ""
        titles = {ev["part"]: headline(ev["urls"]) for ev in events}
        root = next(ev["part"] for ev in events if ev["main"])

        def short(text: str) -> str:
            return text if len(text) <= 60 else text[:60].rsplit(" ", 1)[0] + "…"

        def row(ev: dict) -> str:
            numbers = sorted(state["items"][u]["n"] for u in ev["urls"])
            if ev["main"]:
                link = "основное событие"
            elif "t" not in ev:
                link = "новости перенесены из другого сюжета (перепроверка или команда), связь не названа"
            else:
                link = (f'{LINK_NAMES.get(ev["link"], ev["link"]) if ev["link"] else "связь не записана (склейка до 16.11)"}'
                        + (f' к «{e(short(titles[ev["parent"]]))}»' if ev["parent"] != root and ev["parent"] in titles else "")
                        + (f': {e(ev["event"])}' if ev.get("event") else "") + f' · влито {e(local_time(ev["t"]))}')
            return (f'<li>{e(local_time(ev["first"]))} · <b>{e(titles[ev["part"]])}</b><br><span class="meta">{link} · '
                    f'{count(len(ev["urls"]), *NEWS)} · {count(len({state["items"][u]["source"] for u in ev["urls"]}), *OUTLETS)}'
                    f' · {", ".join(f"№{n}" for n in numbers[:10])}{" …" if len(numbers) > 10 else ""}</span></li>')

        return ('<div class="lines">Цепочка событий — проба: события — части сюжета, связи назвала склейка. '
                f'Новости ниже — общим списком.<ul>{"".join(row(ev) for ev in events)}</ul></div>')

    def story_parts(sid: str) -> tuple[str, str, str, str]:
        """Сюжет: (заголовок, строка о нём, что можно выделить, список новостей)."""
        story = state["stories"][sid]
        urls = story["urls"]
        items = [state["items"][u] for u in urls]
        camps = Counter(sections.get(it["section"], it["section"]) for it in items)
        near = closest(urls, urls)

        def nearby(u: str) -> str:  # самая похожая новость этого же сюжета
            if u not in near:
                return ""
            sim, k = near[u]
            return f' · ближе всего к №{state["items"][urls[k]]["n"]}{sim_mark(sim)}'

        def rows(part_urls: list[str]) -> str:  # свежие сверху, по времени публикации
            return "".join(item_row(u, state["items"][u], f' · {how(u, sid)}{nearby(u)}')
                           for u in sorted(part_urls, key=lambda u: (state["items"][u].get("published", state["items"][u]["seen"]),
                                                                     state["items"][u]["n"]), reverse=True))

        # новости по частям (stories.py) не делим: 12.11 части делили сюжеты случайно, по тому, где новость оказалась
        # первой. Части со связями склейки — отдельной строкой над списком (chain_note), список общий
        body = rows(urls)
        about = (f'{f"горячесть {heats[sid]:.1f} · " if sid in heats else ""}'
                 f'{count(len(urls), *NEWS)} · {count(len(sources(sid)), *OUTLETS)} · '
                 f'{e(", ".join(f"{c} {n}" for c, n in camps.most_common()))} · '
                 f'{local_time(story["created"])} — {local_time(story["updated"])} · {sid}'
                 f'{f" «{e(names[sid])}»" if sid in names else ""}'
                 f'{" · выделен из " + page_link(state["spun"][sid]) if sid in state.get("spun", {}) else ""}')
        mark = {"serbia": "в Сербии", "affects": "за рубежом, касается Сербии",
                "foreign": f"за рубежом, без связи с Сербией — горячесть ×{stories.FOREIGN_HEAT}"}.get(state.get("serbia", {}).get(sid))
        if state.get("routine", {}).get(sid):
            mark = (f"{mark} · " if mark else "") + f"регулярная сводка — горячесть ×{stories.ROUTINE_HEAT}"
        card = (f'<p class="meta">Событие сюжета: {e(state["cards"][sid])}{f" · {e(mark)}" if mark else ""}</p>'
                if sid in state.get("cards", {}) else "")
        return headline(urls), about, card + chain_note(sid) + lines_note(sid), body

    # у каждого видимого сюжета — своя страница /plot/sX/; у сюжетов, которые уже не на главной странице (старше
    # PAGE_WINDOW), тоже: на них ведут ссылки, отправленные раньше
    pages = {sid: story_parts(sid) for sid in state["stories"] if stories.visible(state, sid)}

    def story_link(sid: str, text: str = "") -> str:
        """Ссылка на страницу сюжета — в новом окне, с кодовым именем; у сюжета из одного издания страницы нет."""
        text = text or sid + (f' «{names[sid]}»' if sid in names else "")
        return f'<a href="{sid}/" target="_blank">{e(text)}</a>' if sid in pages else e(text)

    def label(sid: str) -> str:  # короткая подпись сюжета для оглавления и переходов
        title = names.get(sid) or pages[sid][0]
        return title if len(title) <= 60 else title[:60].rsplit(" ", 1)[0] + "…"

    def neighbours(sid: str, href: str) -> str:
        """Переходы к соседним сюжетам в порядке главной страницы; href — как ссылаться на сюжет."""
        if sid not in shown:
            return ""
        n = shown.index(sid)
        prev = f'<a href="{href.format(shown[n - 1])}" title="{e(label(shown[n - 1]))}">← пред.</a>' if n else ""
        after = (f'<a href="{href.format(shown[n + 1])}" title="{e(label(shown[n + 1]))}">след. →</a>'
                 if n + 1 < len(shown) else "")
        return " · ".join(x for x in (prev, after) if x)

    cards = [f'<details class="story" id="{sid}" open><summary><b>{e(pages[sid][0])}</b><br><span class="meta">'
             f'{pages[sid][1]} · {story_link(sid, "страница сюжета")} · '
             f'{neighbours(sid, "#{}") + " · " if len(shown) > 1 else ""}<a href="#top">↑</a>'
             f'</span></summary>{pages[sid][2]}<ul>{pages[sid][3]}</ul></details>'
             for sid in shown]
    toc = ('<nav class="toc"><details id="toc"><summary>Оглавление</summary><ol>'
           + "".join(f'<li><a href="#{sid}">{e(label(sid))}</a> <span class="meta">{len(state["stories"][sid]["urls"])}</span></li>'
                     for sid in shown)
           + '</ol><p><a href="#lonely">Не попали в видимые</a><br><a href="#commands">Правки через бота</a><br>'
             '<a href="#spent">Расход</a><br><a href="#top">↑ Наверх</a></p></details></nav>')

    # новости, которых на странице не видно: сюжет из одного издания. Сверху — самые похожие на видимый сюжет:
    # среди них и те, что должны были в него попасть
    hidden = [u for sid, s in state["stories"].items() if s["updated"] >= cutoff and not stories.visible(state, sid)
              for u in s["urls"]]
    visible_urls = [u for sid in shown for u in state["stories"][sid]["urls"]]
    near = closest(hidden, visible_urls)
    hidden.sort(key=lambda u: near.get(u, (-1,))[0], reverse=True)

    def nearest(u: str) -> str:
        if u not in near:
            return ""
        sim, k = near[u]
        target = state["items"][visible_urls[k]]["story"]
        return f' · из видимых ближе всего {story_link(target)}{sim_mark(sim)}'

    def company(u: str) -> str:  # другие новости того же сюжета из одного издания
        sid = state["items"][u]["story"]
        others = [state["items"][x]["n"] for x in state["stories"][sid]["urls"] if x != u] if sid else []
        return f' · там же {", ".join(f"№{m}" for m in others)}' if others else ""

    lonely = "".join(item_row(u, state["items"][u], f' · {how(u)}{company(u)}{nearest(u)}') for u in hidden)

    def command(c: dict) -> str:
        args = {"move": lambda: f"{' '.join(map(str, c['news'])) if isinstance(c['news'], list) else c['news']} {c['to']}",
                "split": lambda: " ".join(c["parts"]), "unmerge": lambda: c["story"],
                "merge": lambda: f"{c['story']} {c['to']}",
                "rename": lambda: f"{c['story']} {c.get('name', '')}".strip(),
                "fix": lambda: f"{c['day']} {c['which']} (кнопка отчёта)"}.get(c["do"], lambda: "")()
        return f"<li>{e(local_time(c['applied']))} · /{e(c['do'])} {e(args)} — {e(c['result'])}</li>"

    commands = "".join(command(c) for c in reversed(state.get("commands", [])))

    spent = "".join(f"<tr><td>{d}</td><td>{s['calls']}</td><td>${s['usd']:.3f}</td><td>{e(by_steps(s))}</td></tr>"
                    for d, s in sorted(state.get("spent", {}).items(), reverse=True))
    total = len(state["stories"])
    style = """<style>body{font:15px/1.45 system-ui,sans-serif;max-width:900px;margin:24px auto;padding:0 16px;color:#222;background:#fff}
summary{cursor:pointer;padding:6px 0}details{border-bottom:1px solid #eee}ul{margin:4px 0 12px;padding-left:20px}
li{margin:6px 0}li:target{background:#fff3b0}.meta{color:#888;font-size:13px}a{color:#1a5fb4}table{border-collapse:collapse;font-size:13px}
td{padding:2px 14px 2px 0}.what{color:#777;font-size:13px}
.toc ol{padding-left:3em;font-size:13px}.toc li{margin:3px 0}
@media (min-width:1400px){.toc{position:fixed;left:16px;top:16px;width:calc(50vw - 490px);max-height:calc(100vh - 32px);overflow:auto}}
.lines{background:#f2f2f2;border-radius:6px;padding:8px 12px;margin:8px 0}.lines ul{margin:4px 0}
.sim.mid{color:#b7791f}.sim.low{color:#c0392b;font-weight:600}.err{background:#fde8d8;color:#a33;padding:8px 12px}
@media (prefers-color-scheme:dark){body{background:#161616;color:#ddd}details{border-color:#333}a{color:#78aeed}.lines{background:#262626}}</style>"""
    head = '<!doctype html><html lang="ru"><head><meta charset="utf-8">\n<meta name="viewport" ' \
           'content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow">'
    toggle = "document.querySelectorAll('details.story').forEach(d => d.open = %s)"
    last = state.get("last") or {}
    merges = last.get("merges", [])

    # что сделала каждая новость этой сборки — словами (how): открыла сюжет, добавлена в сюжет, без сюжета; и куда её
    # перенесли потом (перепроверка, склейка)
    fresh = [u for u in last.get("news", []) if u in state["items"]] if isinstance(last.get("news"), list) else []
    kinds, notes = Counter(), {}
    for u in fresh:
        h = state["items"][u]["history"][0]
        kinds["без сюжета" if not h["story"] else "добавлены в сюжет" if h["why"] == "join"
              else "копии" if h["why"] == "copy" else "открыли сюжет"] += 1
        notes[u] = how(u, link=story_link, sim=True)
    arrived = "".join(item_row(u, state["items"][u], f" · {notes[u]}")
                      for u in sorted(fresh, key=lambda u: (state["items"][u]["seen"], state["items"][u]["n"])))
    done = [f"<b>раскладка заново ({e(last['rebuilt'])})</b>: все новости с {e(local_time(START))} по нынешним правилам"
            if last.get("rebuilt") else "",
            f"новых новостей {len(fresh)}" + (": " + ", ".join(f"{e(k)} — {n}" for k, n in kinds.most_common()) if fresh else ""),
            f"склеено {len(merges)}" + (": " + ", ".join(f'{story_link(k)} ← {e(g)}' for k, g in merges[:20])
                                       + (" …" if len(merges) > 20 else "") if merges and not last.get("rebuilt") else ""),
            "команды: " + "; ".join(e(r) for r in last["commands"]) if last.get("commands") else "",
            (f"большие сюжеты проверены на отдельные события: {last['lines'][0]}, выделено событий {last['lines'][1]}"
             if last.get("lines", [0])[0] else ""),
            f"запросы к модели ≈ ${last.get('usd', 0):.3f}",
            "ждут ответа модели: " + ", ".join(f"{BATCH_KINDS[k]} (с {e(local_time(b['t']))})"
                                               for k, b in state.get("batches", {}).items()) if state.get("batches") else ""]
    summary = " · ".join(x for x in done if x)
    rebuilt_note = (f'<p class="meta">Раскладка заново: здесь все новости с {e(local_time(START))} по порядку, как они '
                    f'приходили; «открыла сюжет» — была в нём первой, остальные добавлялись позже.</p>'
                    if last.get("rebuilt") else "")
    page = f"""{head}
<title>Сюжеты — служебная страница</title>
{style}
</head><body>
<h1 id="top">Сюжеты — служебная страница</h1>
{toc}
<p class="meta">Сборка {e(local_time(now))} · видимых сюжетов (от двух изданий) за сутки: {visible_count}, на странице {stories.SHOW_TOP} самых горячих · всего в памяти: {total}.
Новости с {e(local_time(START))}; правила {e(state.get("fingerprint", ""))}, по ним разложено с {e(local_time(state.get("rebuilt", now)))}:
поменялись правила — страница раскладывается заново целиком.
Страница не индексируется и на сайте нигде не упомянута.
Цепочки событий (проба): из {len(shown)} сюжетов страницы больше одного события в {sum(len(chains[sid]) > 1 for sid in shown)}.</p>
{f'<p>В этой сборке: {summary}.</p>' if summary else ""}
{f'<details><summary>Новости этой сборки — что сделала каждая</summary>{rebuilt_note}<ul>{arrived}</ul></details>' if arrived else ""}
{f'<p class="err">Сюжеты в этой сборке не обновились: {e(error)}</p>' if error else ""}
<p class="meta">Сюжеты — по горячести: каждое издание даёт очко за свою последнюю новость в сюжете, очко вдвое тает
за {int(stories.HEAT_HALF_LIFE.total_seconds() // 3600)} ч (час назад — почти 1, {int(stories.HEAT_HALF_LIFE.total_seconds() // 3600)} ч назад — 0.5, сутки назад — {0.5 ** (24 / (stories.HEAT_HALF_LIFE.total_seconds() / 3600)):.2f}).
Сюжет о событии за рубежом без прямой связи с Сербией (так решает карточка) горяч в {1 / stories.FOREIGN_HEAT:.0f} раза меньше.
Цифра у новости — сходство с самой похожей другой новостью сюжета (у одиночных — с новостью видимого сюжета).
Модель видит новость с сюжетом, только если сходство не ниже {stories.CANDIDATE_SIM}; <span class="sim mid">жёлтые</span> — ниже
{stories.RECHECK_SIM}, такое добавление (и любое в тему этой страницы) перепроверяет Haiku (пакетом: снятая новость уходит через сборку); копии (сходство от {stories.COPY_SIM}) идут за оригиналом без модели; <span class="sim low">красные</span> — ниже {stories.CANDIDATE_SIM}.
Серым под заголовком — «что произошло» (what): по нему считается сходство.</p>
<p><button onclick="{toggle % 'true'}">Раскрыть все</button> <button onclick="{toggle % 'false'}">Свернуть все</button>
<span class="meta">· клавиши j / k — следующий / предыдущий сюжет</span></p>
{"".join(cards) or "<p>Пока пусто.</p>"}
<h2 id="lonely">Не попали в видимые сюжеты</h2>
<details><summary>{len(hidden)} новостей за сутки в сюжетах из одного издания — самые похожие на видимый сюжет сверху</summary>
<ul>{lonely}</ul></details>
<h2 id="commands">Правки через бота</h2>
<p class="meta">Боту в Telegram: /move 1234 s471 — новость №1234 в сюжет s471 (new — в новый), /split s191 — часть
в отдельный сюжет, /unmerge s102 — отменить склейку.</p>
{f"<ul>{commands}</ul>" if commands else "<p class=meta>Пока не было.</p>"}
<h2 id="spent">Расход</h2><table><tr><td>день</td><td>запросов</td><td>≈ $</td><td>по шагам</td></tr>{spent}</table>
<script>
// оглавление сбоку на широком экране открыто, на узком — свёрнуто наверху
if (matchMedia('(min-width:1400px)').matches) document.getElementById('toc').open = true;
// j / k — к следующему / предыдущему сюжету: к первому, чей верх ниже (выше) верха окна
document.addEventListener('keydown', ev => {{
  if (ev.target.closest('input,textarea') || ev.metaKey || ev.ctrlKey || ev.altKey || !'jk'.includes(ev.key)) return;
  const cards = [...document.querySelectorAll('details.story')];
  const next = ev.key === 'j' ? cards.find(c => c.getBoundingClientRect().top > 5)
                              : cards.reverse().find(c => c.getBoundingClientRect().top < -5);
  if (next) next.scrollIntoView();
}});
</script>
</body></html>"""
    PAGE_DIR.mkdir(parents=True, exist_ok=True)
    (PAGE_DIR / "index.html").write_text(page, "utf-8")
    for sid, (title, about, lines, body) in pages.items():
        (PAGE_DIR / sid).mkdir(exist_ok=True)
        (PAGE_DIR / sid / "index.html").write_text(f"""{head}
<title>{e(title)}</title>
{style}
</head><body>
<p class="meta"><a href="../#{sid}">← все сюжеты</a>{" · " + neighbours(sid, "../{}/") if sid in shown else ""} · сборка {e(local_time(now))}</p>
<h1>{e(title)}</h1>
<p class="meta">{about}</p>
{lines}
<ul>{body}</ul>
</body></html>""", "utf-8")
