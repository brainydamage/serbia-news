"""tools/command.py пишет команды так же, как бот: их читает одна и та же сборка."""
import base64
import json
import sys
from types import SimpleNamespace

import pytest

from tools import command

FILE = '{"commands": [{"id": 7, "do": "unmerge", "story": "s1"}]}'


def test_ids_go_on_and_old_commands_leave():
    text = command.added(FILE, [{"do": "rename", "story": "s2", "name": "Дело «Гараж»"}, {"do": "unmerge", "story": "s3"}], "t")
    assert [c["id"] for c in json.loads(text)["commands"]] == [7, 8, 9]
    assert '    {"id":8,"t":"t","message":null,"do":"rename","story":"s2","name":"Дело «Гараж»"},\n' in text  # как пишет бот
    many = command.added(text, [{"do": "unmerge", "story": "s3"}] * 250, "t")
    assert [c["id"] for c in json.loads(many)["commands"]] == list(range(60, 260))


@pytest.mark.parametrize("bad", ['{"do": "delete", "story": "s1"}', '{"do": "merge", "story": "s1"}', "rename s1"])
def test_bad_command_is_refused(bad):
    with pytest.raises(ValueError):
        command.parse([bad])


def test_conflict_reads_the_file_again(monkeypatch, capsys):
    calls = []

    def gh(*args, body=None):
        calls.append((args, body))
        conflict = "PUT" in args and sum("PUT" in a for a, _ in calls) == 1
        return SimpleNamespace(returncode=int(conflict), stderr="HTTP 409" if conflict else "",
                               stdout=json.dumps({"sha": "s", "content": base64.b64encode(FILE.encode()).decode()}))

    monkeypatch.setattr(command, "gh", gh)
    monkeypatch.setattr(sys, "argv", ["command", "почему", '{"do": "unmerge", "story": "s3"}'])
    command.main()
    assert [next((m for m in ("PUT", "POST") if m in a), "GET") for a, _ in calls] == ["GET", "PUT", "GET", "PUT", "POST"]
    assert calls[3][1]["branch"] == "commands" and calls[4][1] == {"event_type": "commands"}
    assert "сборка запущена" in capsys.readouterr().out
