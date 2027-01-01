"""Команды темам без бота: записывает их в ветку commands, как worker/src/commands.js, и запускает сборку.

    .venv/bin/python -m tools.command "почему" '{"do": "rename", "story": "s123", "name": "Новое название"}' […]

Первое — сообщение коммита, дальше команды (какие бывают — vestomat/themes/commands.py), все одним коммитом.
Итог сборка напишет в Telegram. Нужен gh с правом записи в репозиторий.
"""
import base64
import json
import subprocess
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

BRANCH, PATH = "commands", "stories-commands.json"
KEEP = 200  # последних команд в файле, как у бота
TRIES = 3  # бот мог записать своё между чтением и записью
# что должно быть у команды, кроме do; у rename без name название даст модель
FIELDS = {"rename": {"story"}, "merge": {"story", "to"}, "unmerge": {"story"}, "split": {"parts"}, "move": {"news", "to"}, "fix": {"day", "which"}}


def gh(*args: str, body: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", "api", *args, *(["--input", "-"] if body else [])], capture_output=True, text=True,
                          input=json.dumps(body) if body else None)


def parse(texts: list[str]) -> list[dict]:
    commands = [json.loads(t) for t in texts]
    for c in commands:
        if c.get("do") not in FIELDS or not FIELDS[c["do"]] <= c.keys():
            raise ValueError(f"непонятная команда: {json.dumps(c, ensure_ascii=False)}")
    return commands


def added(text: str, commands: list[dict], t: str) -> str:
    """Файл с новыми командами в конце: id — дальше последнего, по команде на строку."""
    old = json.loads(text)["commands"]
    last = max((c["id"] for c in old), default=0)
    new = [{"id": last + k, "t": t, "message": None, **c} for k, c in enumerate(commands, 1)]
    lines = ",\n".join("    " + json.dumps(c, ensure_ascii=False, separators=(",", ":")) for c in (old + new)[-KEEP:])
    return f'{{\n  "commands": [\n{lines}\n  ]\n}}\n'


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    try:
        commands = parse(sys.argv[2:])
    except ValueError as exc:
        sys.exit(str(exc))
    api = f"repos/{{owner}}/{{repo}}/contents/{PATH}"
    for _ in range(TRIES):
        got = gh(f"{api}?ref={BRANCH}")
        if got.returncode:
            sys.exit(f"файл команд не прочитался: {got.stderr.strip()}")
        file = json.loads(got.stdout)
        text = added(base64.b64decode(file["content"]).decode("utf-8"), commands,
                     datetime.now(ZoneInfo("Europe/Belgrade")).strftime("%Y-%m-%d %H:%M:%S"))
        saved = gh("-X", "PUT", api, body={"message": sys.argv[1], "branch": BRANCH, "sha": file["sha"],
                                           "content": base64.b64encode(text.encode()).decode()})
        if not saved.returncode:
            break
        if "409" not in saved.stderr:
            sys.exit(f"не записалось: {saved.stderr.strip()}")
    else:
        sys.exit("файл всё время меняется, попробуйте ещё раз")
    started = gh("-X", "POST", "repos/{owner}/{repo}/dispatches", body={"event_type": "commands"})
    print("Записано;", f"сборка не запустилась, применит плановая: {started.stderr.strip()}" if started.returncode else "сборка запущена")


if __name__ == "__main__":
    main()
