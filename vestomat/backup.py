"""Копия состояния раз в день и восстановление из неё (с 01.01.2027).

Состояние сборки — темы, переводы, архив новостей — живёт в кэше GitHub Actions. Кэш может пропасть или один раз не
прочитаться, и до 01.01 сборка в ответ молча начинала с пустого места и сохраняла пустое как самое свежее. Поэтому раз в
день она выкладывает копию артефактом «state» (build.yml, хранится 14 дней), а перед сборкой проверяет, всё ли на месте:

- кэш есть, но не прочитался — сборка останавливается: сайт остаётся прежним, следующая через 15 минут прочитает его снова;
- не читается уже час (STUCK) или кэша нет совсем — берём последнюю копию;
- копия есть, но не скачалась — сборка останавливается; копий нет (новый репозиторий) — начинаем с пустого.

    python -m vestomat.backup restore   — шаг build.yml перед сборкой. STATE_FROM (поле «Состояние» ручного запуска):
                                          ГГГГ-ММ-ДД — вернуть темы на копию этого дня; new — не проверять и не восстанавливать
    python -m vestomat.backup due       — шаг после сборки: пора ли делать копию (due=true в GITHUB_OUTPUT)

Расходов дня (budget.json) в копии нет: вчерашний файл сегодняшних трат не знает, а без файла budget.py берёт их из тем.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent.parent
NAME = "state"
# кэш (начало ключа в build.yml) → его файлы. Пропал один — берём из копии все: они сохранены вместе
THEMES, DATA, ARTICLES = "stories-", "data-", "articles-"
FILES = {
    THEMES: ["cache/stories.json", "cache/story-vectors.npz"],
    DATA: ["site/data.json", "cache/translations.json", "cache/archive.json"],
    ARTICLES: ["cache/articles.json"],
}
TITLES = {THEMES: "темы", DATA: "переводы и архив новостей", ARTICLES: "список статей"}
STUCK = timedelta(hours=1)
TRIES, PAUSE = 3, 10  # попыток обратиться к GitHub и секунд между ними
# из копии темы возвращаются без последних часов, и Live не знает, о чём уже писал: эту вспышку он повторил бы в канале.
# Молчит столько, сколько она обычно длится (live.AGAIN)
LIVE_QUIET = timedelta(hours=3)
# номера тем и новостей, выданные после копии, уже есть в сообщениях бота — второй раз их не выдаём. В день уходит
# около 650 номеров тем и 2600 новостей
IDS_PER_DAY, NUMBERS_PER_DAY = 2000, 8000


class Stop(Exception):
    """Сборку продолжать нельзя: она сохранила бы пустое состояние поверх настоящего."""


def gh(*args: str) -> str:
    for attempt in range(1, TRIES + 1):
        try:
            done = subprocess.run(["gh", *args], cwd=ROOT, capture_output=True, text=True, timeout=300)
            if done.returncode == 0:
                return done.stdout
            error = done.stderr.strip()
        except subprocess.TimeoutExpired:
            error = "нет ответа"
        if attempt < TRIES:
            time.sleep(PAUSE)
    raise Stop(f"gh {' '.join(args[:3])}: {error[:300]}")


def when(created: str) -> datetime:
    return datetime.fromisoformat(created.replace("Z", "+00:00"))


def copies() -> list[dict]:
    """Копии, которые ещё хранятся: [{"run", "created"}], новые сначала."""
    found = json.loads(gh("api", "-X", "GET", "repos/{owner}/{repo}/actions/artifacts", "-f", f"name={NAME}", "-f", "per_page=100"))
    return sorted(({"run": a["workflow_run"]["id"], "created": a["created_at"]} for a in found["artifacts"] if not a["expired"]),
                  key=lambda c: c["created"], reverse=True)


def cached_at(prefix: str) -> datetime | None:
    """Когда сохранён последний кэш с этим началом ключа; None — кэша нет."""
    found = json.loads(gh("api", "-X", "GET", "repos/{owner}/{repo}/actions/caches", "-f", f"key={prefix}",
                          "-f", "ref=refs/heads/main", "-f", "sort=created_at", "-f", "direction=desc", "-f", "per_page=1"))
    return when(found["actions_caches"][0]["created_at"]) if found["actions_caches"] else None


def readable(file: Path) -> bool:
    try:
        if file.suffix == ".json":
            return bool(json.loads(file.read_text("utf-8")))
        with zipfile.ZipFile(file) as z:  # .npz — это zip
            return z.testzip() is None
    except (OSError, ValueError, zipfile.BadZipFile):
        return False


def whole(prefix: str, root: Path) -> bool:
    return all(readable(root / name) for name in FILES[prefix])


def take(prefixes: list[str], found: list[dict]) -> dict:
    """Кладёт на место файлы из первой целой копии списка и возвращает её. Не скачалась или целых нет — Stop."""
    for copy in found:
        with tempfile.TemporaryDirectory() as tmp:
            # попытка — в свою папку: в папку с файлами прошлой, оборванной, gh скачивать не станет
            for attempt in range(1, TRIES + 1):
                folder = Path(tmp) / str(attempt)
                try:
                    done = subprocess.run(["gh", "run", "download", str(copy["run"]), "--name", NAME, "--dir", str(folder)],
                                          cwd=ROOT, capture_output=True, text=True, timeout=600)
                    error = done.stderr.strip() if done.returncode else ""
                except subprocess.TimeoutExpired:
                    error = "нет ответа"
                if not error:
                    break
                if attempt < TRIES:
                    time.sleep(PAUSE)
            else:
                raise Stop(f"копия от {copy['created']} есть, но не скачалась: {error[:300]}")
            # список статей мог в копию не попасть — тогда он просто начнётся заново
            if not all(whole(p, folder) for p in prefixes if p != ARTICLES):
                print(f"Копия от {copy['created']} не читается — беру предыдущую", file=sys.stderr)
                continue
            for name in (n for p in prefixes for n in FILES[p] if (folder / n).exists()):
                (ROOT / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(folder / name, ROOT / name)
            return copy
    raise Stop("ни одна копия не читается")


def mark(prefixes: list[str], copy: dict, now: datetime) -> None:
    """Отметки в состоянии тем: рассказать о восстановлении в Telegram, придержать Live, не выдать старые номера второй раз."""
    file = ROOT / FILES[THEMES][0]
    if not readable(file):
        return
    state = json.loads(file.read_text("utf-8"))
    state["restored"] = (f"♻️ Состояние восстановлено из копии от {when(copy['created']):%d.%m %H:%M} UTC: "
                         f"{', '.join(TITLES[p] for p in prefixes)}.")
    if THEMES in prefixes:
        days = (now - when(copy["created"])).days + 1
        state["next_id"] = state.get("next_id", 0) + days * IDS_PER_DAY
        state["next_n"] = state.get("next_n", 1) + days * NUMBERS_PER_DAY
        state["live_after"] = (now + LIVE_QUIET).isoformat(timespec="seconds")
        state["restored"] += " Новости после неё разложатся заново, Live молчит три часа, чтобы не повторить уже отправленное."
    file.write_text(json.dumps(state, ensure_ascii=False), "utf-8")


def restore(now: datetime, day: str = "") -> None:
    if day == "new":
        print("Состояние: проверка отключена вручную", file=sys.stderr)
        return
    if day:  # вручную: только темы — переводы и архив новостей свежие, за переводы уже заплачено
        datetime.strptime(day, "%Y-%m-%d")
        found = copies()
        same = [c for c in found if c["created"][:10] == day]
        if not same:
            raise Stop(f"копии за {day} нет; есть: {', '.join(c['created'][:10] for c in found) or 'ни одной'}")
        mark([THEMES], take([THEMES], same), now)
        print(f"Состояние: темы — из копии за {day}", file=sys.stderr)
        return
    lost = [p for p in FILES if not whole(p, ROOT)]
    if not lost:
        print("Состояние на месте", file=sys.stderr)
        return
    print(f"Состояние: не прочиталось — {', '.join(TITLES[p] for p in lost)}", file=sys.stderr)
    for prefix in lost:
        saved = cached_at(prefix)
        if prefix != ARTICLES and saved and now - saved < STUCK:
            raise Stop(f"{TITLES[prefix]}: кэш от {saved:%H:%M} UTC есть, но не прочитался — следующая сборка попробует ещё раз")
    found = copies()
    if not found:
        print("Состояние: копий нет — начинаю с пустого", file=sys.stderr)
        return
    copy = take(lost, found)
    mark(lost, copy, now)
    print(f"Состояние: восстановлено из копии от {copy['created']}", file=sys.stderr)


def due(now: datetime) -> bool:
    """Копии за сегодня (UTC) ещё нет. GitHub не ответил — лучше лишняя копия, чем ни одной."""
    try:
        return all(when(c["created"]).date() != now.date() for c in copies())
    except (Stop, ValueError, KeyError) as exc:
        print(f"Копия: список не получен — {exc}", file=sys.stderr)
        return True


def main() -> int:
    now = datetime.now(timezone.utc)
    if sys.argv[1:] == ["due"]:
        line = f"due={'true' if due(now) else 'false'}"
        print(line)
        if out := os.environ.get("GITHUB_OUTPUT"):
            with open(out, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        return 0
    if sys.argv[1:] != ["restore"]:
        sys.exit("python -m vestomat.backup restore | due")
    try:
        restore(now, os.environ.get("STATE_FROM", "").strip())
    except (Stop, ValueError) as exc:
        print(f"::error::Состояние: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
