# Vestomat — Serbian news on one page

**[vestomat.rs](https://vestomat.rs)** · in Russian: **[vestomat.rs/ru](https://vestomat.rs/ru/)** · [по-русски ниже](#по-русски)

[![Vestomat](static/og.png)](https://vestomat.rs)

A Serbian news aggregator in the spirit of [infomate.club](https://infomate.club). One page brings together outlets
critical of SNS (the Serbian Progressive Party) and close to it, state, regional and foreign media, and what people in
Serbia search for on Google.

- full headlines; tapping one opens a plate with the lead and a link to the article;
- headlines and leads translated into Russian by Claude at build time;
- a one-sentence AI description of the article, written from its full text when a reader opens the news;
- three views: by outlet, a single feed filtered by section, and themes — news from different outlets about the same
  story, handy for comparing how each one covers it;
- an archive of past themes and of the top themes of each day;
- Latin / Cyrillic for Serbian texts; search ignores the alphabet and diacritics;
- dinar exchange rate, weather and air quality in Belgrade.

Two Telegram channels in Russian come from the same data: [@vestomat_daily](https://t.me/vestomat_daily), an evening
digest, and [@vestomat_live](https://t.me/vestomat_live), urgent news only.

## Architecture

The site is static: there is no server and no database behind it. A Python script rebuilds it every 15 minutes in GitHub
Actions and publishes it to GitHub Pages. A small Cloudflare Worker does what a static site cannot.

![Architecture: feeds go into the build, which publishes the site and talks to the worker; the worker serves readers and Telegram](docs/architecture.svg)

Dotted arrows start a build, solid ones carry data. The diagram's source is
[`docs/architecture.mmd`](docs/architecture.mmd).
How the rules for grouping news into themes changed, and why: [`docs/rules-history.md`](docs/rules-history.md) (in Russian).

One build, step by step:

1. `build.py` downloads the feeds in parallel. If a feed is down, its news from the previous build is used.
2. `translate.py` translates what is not in the cache yet, so each news item is paid for once.
3. `essences.py` extracts the text of new articles and stores it privately in the worker; it is never published.
4. `build.py` writes the `/` and `/ru/` pages, `data.json` and `sitemap.xml`.
5. `stories_live.py` groups news into themes: local embeddings find similar news, Claude decides whether they are one
   story. It also writes the theme pages and the archive and calls `daily.py` and `live.py`.

`budget.py` caps the daily spend on the Claude API for the whole build. The Claude steps are optional: without a key,
or if one of them fails, the site is still built.

### Files

| Path | What it is |
|---|---|
| `vestomat/` | the build, in Python: |
| &emsp;`build.py`, `template.html` | feeds and pages; the template is the whole front end in plain HTML, CSS and JS |
| &emsp;`translate.py` | translation; `glossary.json` has the names that must be transliterated rather than translated by meaning |
| &emsp;`essences.py`, `article_text.py` | article texts for the AI descriptions |
| &emsp;`stories.py`, `stories_live.py`, `stories_audit.py` | themes: the rules, the order of steps in a build, the self-check |
| &emsp;`themes/` | the parts of the live build: state, requests to Claude and their cost, editor's commands, names, episodes, archive, pages |
| &emsp;`theme_card.py` | preview images of theme pages |
| &emsp;`daily.py` | the digest: up to five themes of the day, with a table of how each side covered them |
| &emsp;`live.py` | urgent news: a theme picked up by 8+ outlets from 3+ sides within an hour, if Claude finds it urgent; later refutations are posted as corrections |
| &emsp;`budget.py` | daily spending limits, in total and per step |
| &emsp;`indexnow.py` | tells Bing and Yandex about new theme pages after each deploy |
| &emsp;`backup.py` | the build's state (themes, translations) lives in the Actions cache; a daily copy is kept for 14 days and restored if the cache is lost |
| &emsp;`news_hook.py` | optional: posts each build's new items as JSON to an outside address |
| `tools/` | scripts run by hand, not part of the build: images and maps (`icons`, `og`, `regions`), spending (`costs`), theme corrections without the bot (`command`), translation checks (`audit_names`, `audit_terms`), measuring how well themes are grouped (`snapshot`, `stories_*`) |
| `worker/` | Cloudflare Worker: reports, descriptions on demand, Telegram posting and bot, feed watchdog, cost stats |
| `tests/` | tests of the build; the worker has its own in `worker/test/` |
| `sources.json`, `regions.json` | sections and feeds; mini-maps for the regional cards |
| `glossary.json` | names for translation; edited by hand or through the bot |
| `static/`, `fonts/` | icons, service worker, 404 page; the font for preview images |
| `.github/workflows/build.yml` | build and publish |
| `.github/workflows/worker.yml` | test and deploy the worker |

Two branches hold data rather than code: `arhiv` has past themes, `commands` has the editor's corrections to themes,
written by the bot. The build checks out both.

Run a tool from the repository root: `.venv/bin/python -m tools.icons`.

Code comments and commit messages are mostly in Russian.

### Adding an outlet

Add `{"name", "site", "feed"}` to its section in `sources.json`. Optional fields:

| Field | Meaning |
|---|---|
| `lang` | language of a non-Serbian feed |
| `exclude` | URL parts to drop (showbiz, reality TV) |
| `exclude_category` | feed categories (`<category>`) to drop when the category is not in the URL |
| `more_feeds` | more feeds of the same outlet |
| `nocache` | `true` — the site serves its feed from a stale cache |
| `ranked` | `true` — do not sort by date |

World news, sport and lifestyle are left out: general feeds filter them with `exclude` and `exclude_category`. Sites
without RSS are read through a Google News search by site.

## Running locally

The basic build needs only Python 3.10+; themes and tests need 3.12:

```bash
python3 -m vestomat.build
python3 -m http.server 8765 -d site
```

Then open http://localhost:8765. After editing `template.html` there is no need to download the feeds again:
`python3 -m vestomat.build --render-only` rebuilds the pages from the already downloaded `site/data.json`.

Translation needs the `anthropic` library and an API key. It costs money: the first run translates the whole feed.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
export ANTHROPIC_API_KEY="sk-ant-..."
.venv/bin/python -m vestomat.build
```

Article texts need `requirements-articles.txt` and themes need `requirements-stories.txt` (plus a ~2 GB embedding model,
downloaded on first use). Without them the build runs without those features. GitHub Actions installs the exact versions
from `requirements-lock.txt`; to get the same ones, add `-c requirements-lock.txt` (Python 3.12).

On GitHub the build uses the secrets `ANTHROPIC_API_KEY` and `REPORTS_TOKEN` and the variable `REPORTS_URL` (the worker's
address). The worker's own secrets are listed in `worker/wrangler.toml`; changes in `worker/` are
tested and deployed by `.github/workflows/worker.yml` (secrets `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID`).

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt -c requirements-lock.txt
.venv/bin/ruff check
.venv/bin/python -m pytest
npm test --prefix worker
```

The tests use no network, no API key and no embedding model: feeds are made up, Claude and the vectors are stubbed. Among them
are two full builds in a row, the second with almost all feeds down. GitHub Actions runs the style check (`ruff.toml`) and the
tests once per commit before building; if they fail, the site stays as it was. The worker tests need Node 22.15+ and no `npm install`.

## Credits

The idea and the concept come from [infomate.club](https://infomate.club), a project of [Vas3k.Club](https://vas3k.club)
(source code: [github.com/vas3k/infomate.club](https://github.com/vas3k/infomate.club), Apache 2.0).
The code here is written from scratch, but this site would not exist without them.

Map outlines: [geoBoundaries](https://www.geoboundaries.org), based on OpenStreetMap data (ODbL). Font:
[Nunito](https://fonts.google.com/specimen/Nunito) (SIL Open Font License). Outlet icons belong to the outlets.

## License

The code is under the [MIT License](LICENSE). It does not cover the outlets' headlines, texts and icons, the font or the
map data: those stay under their own terms.

---

## По-русски

Агрегатор новостей о Сербии в духе [infomate.club](https://infomate.club): на одной странице — критичные к SNS и
близкие к нему, государственные, региональные и иностранные СМИ и то, что сербы ищут в Google.

- заголовки целиком; нажатие на заголовок раскрывает плашку с подводкой и ссылкой на статью;
- перевод заголовков и подводок на русский (Claude, при сборке);
- описание статьи одной фразой от ИИ — по полному тексту, когда новость раскрыли (Claude Haiku; описание,
  на которое пожаловались, переписывает модель посильнее);
- три вида: по изданиям, общая лента с фильтром по разделам и темы — новости разных изданий об одном сюжете,
  удобно сравнивать, кто как подаёт одну новость;
- архив прошедших тем и главных тем каждого дня;
- латиница / кириллица для сербских текстов, поиск без разницы в алфавите и диакритике;
- курс динара, погода и воздух в Белграде.

Из тех же данных выходят два Telegram-канала: [@vestomat_daily](https://t.me/vestomat_daily) — сводка вечером,
[@vestomat_live](https://t.me/vestomat_live) — только срочное.

Как устроено и как запустить — в английской части выше, со схемой. Код — под лицензией [MIT](LICENSE).
