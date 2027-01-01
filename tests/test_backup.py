"""Копия состояния: когда сборка останавливается, когда берёт копию и какую (backup.py). GitHub — выдуманный."""
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from vestomat import backup, live

NOW = datetime(2027, 1, 10, 12, 0, tzinfo=timezone.utc)
ALL = [name for names in backup.FILES.values() for name in names]


def fill(root: Path, label: str) -> None:
    for name in ALL:
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        if file.suffix == ".npz":
            np.savez(file, urls=np.array(json.dumps([label])))
        else:
            file.write_text(json.dumps({"label": label, "next_id": 100, "next_n": 1000}))


class GitHub:
    """Отвечает на вызовы gh: списки кэшей и артефактов, скачивание копии."""
    def __init__(self, folder: Path):
        self.folder, self.caches, self.copies, self.broken, self.calls = folder, {}, {}, set(), []

    def add(self, run: int, created: str, expired: bool = False) -> Path:
        self.copies[run] = {"workflow_run": {"id": run}, "created_at": created, "expired": expired}
        fill(self.folder / str(run), f"copy {run}")
        return self.folder / str(run)

    def run(self, args, **_):
        self.calls.append(args)
        line = " ".join(args)
        kind = "caches" if "/caches" in line else "artifacts" if "/artifacts" in line else "download"
        if kind in self.broken:
            return subprocess.CompletedProcess(args, 1, "", "HTTP 502")
        if kind == "caches":
            prefix = next(a[4:] for a in args if a.startswith("key="))
            return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(
                {"actions_caches": [{"created_at": self.caches[prefix]}] if prefix in self.caches else []}))
        if kind == "artifacts":
            return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({"artifacts": list(self.copies.values())}))
        shutil.copytree(self.folder / args[3], args[args.index("--dir") + 1])
        return SimpleNamespace(returncode=0, stderr="", stdout="")


@pytest.fixture
def github(monkeypatch, tmp_path):
    fake = GitHub(tmp_path / "github")
    monkeypatch.setattr(backup, "ROOT", tmp_path / "repo")
    monkeypatch.setattr(backup, "PAUSE", 0)
    monkeypatch.setattr(backup.subprocess, "run", fake.run)
    fill(backup.ROOT, "cache")
    return fake


def label(name: str) -> str:
    return json.loads((backup.ROOT / name).read_text())["label"]


def lose(*prefixes: str) -> None:
    for name in (n for p in prefixes for n in backup.FILES[p]):
        (backup.ROOT / name).unlink()


def test_everything_in_place_asks_github_nothing(github):
    backup.restore(NOW)
    assert github.calls == [] and label("cache/stories.json") == "cache"


def test_lost_cache_comes_back_from_the_newest_copy(github):
    github.add(1, "2027-01-08T00:10:00Z")
    github.add(3, "2027-01-10T00:10:00Z", expired=True)
    github.add(2, "2027-01-09T00:10:00Z")
    lose(*backup.FILES)
    backup.restore(NOW)
    assert {label(n) for n in ALL if n.endswith(".json")} == {"copy 2"}
    state = json.loads((backup.ROOT / "cache/stories.json").read_text())
    assert "09.01 00:10" in state["restored"] and "темы" in state["restored"]
    assert state["next_id"] > 100 + 650 and state["next_n"] > 1000 + 2600  # номера, выданные после копии, не повторятся
    assert state["live_after"] == "2027-01-10T15:00:00+00:00"


def test_only_the_lost_part_is_replaced(github):
    github.add(1, "2027-01-10T00:10:00Z")
    lose(backup.DATA)
    backup.restore(NOW)
    state = json.loads((backup.ROOT / "cache/stories.json").read_text())
    assert label("cache/translations.json") == "copy 1" and state["label"] == "cache"
    assert "restored" in state and "live_after" not in state and state["next_id"] == 100


@pytest.mark.parametrize("name, content", [("cache/stories.json", b'{"items": {'), ("cache/story-vectors.npz", b"PK\x03\x04 half"),
                                           ("cache/translations.json", b"")])
def test_half_written_file_counts_as_lost(github, name, content):
    github.add(1, "2027-01-10T00:10:00Z")
    (backup.ROOT / name).write_bytes(content)
    backup.restore(NOW)
    assert all(backup.whole(p, backup.ROOT) for p in backup.FILES)


def test_unread_cache_stops_the_build_for_an_hour(github):
    github.add(1, "2027-01-10T00:10:00Z")
    lose(backup.THEMES)
    github.caches["stories-"] = (NOW - timedelta(minutes=45)).isoformat()
    with pytest.raises(backup.Stop, match="не прочитался"):
        backup.restore(NOW)
    assert not (backup.ROOT / "cache/stories.json").exists()
    backup.restore(NOW + timedelta(minutes=30))
    assert label("cache/stories.json") == "copy 1"


@pytest.mark.parametrize("broken", ["caches", "artifacts", "download"])
def test_silent_github_stops_the_build(github, broken):
    github.add(1, "2027-01-10T00:10:00Z")
    github.broken.add(broken)
    lose(backup.THEMES)
    with pytest.raises(backup.Stop):
        backup.restore(NOW)
    assert not (backup.ROOT / "cache/stories.json").exists()


def test_broken_copy_gives_way_to_the_previous(github):
    github.add(1, "2027-01-08T00:10:00Z")
    (github.add(2, "2027-01-09T00:10:00Z") / "cache/stories.json").write_text("{")
    lose(backup.THEMES)
    backup.restore(NOW)
    assert label("cache/stories.json") == "copy 1"


def test_new_repository_starts_empty(github):
    lose(*backup.FILES)
    backup.restore(NOW)
    assert not (backup.ROOT / "cache/stories.json").exists()


def test_themes_by_hand_from_a_day(github):
    github.add(1, "2027-01-08T00:10:00Z")
    github.add(2, "2027-01-09T00:10:00Z")
    backup.restore(NOW, "2027-01-08")
    assert label("cache/stories.json") == "copy 1" and label("cache/translations.json") == "cache"
    with pytest.raises(backup.Stop, match="2027-01-09, 2027-01-08"):
        backup.restore(NOW, "2027-01-05")
    lose(backup.THEMES)
    backup.restore(NOW, "new")
    assert not (backup.ROOT / "cache/stories.json").exists()


def test_one_copy_a_day(github):
    assert backup.due(NOW)
    github.add(1, "2027-01-09T23:50:00Z")
    assert backup.due(NOW)
    github.add(2, "2027-01-10T00:10:00Z")
    assert not backup.due(NOW)
    github.broken.add("artifacts")
    assert backup.due(NOW)


def test_live_is_silent_after_a_restore(monkeypatch):
    asked = []
    monkeypatch.setattr(live, "signals", lambda *a: asked.append(1) or [])
    state = {"stories": {}, "items": {}, "live_after": "2027-01-10T15:00:00+00:00"}
    live._post(state, {}, "2027-01-10T14:45:00+00:00", timezone.utc, None)
    assert not asked
    live._post(state, {}, "2027-01-10T15:00:00+00:00", timezone.utc, None)
    assert asked


def test_build_keeps_and_restores_the_same_files():
    """Пути копии в build.yml — те же, что у кэшей и у backup.FILES: забытый файл из копии не вернётся."""
    yml = (Path(__file__).parent.parent / ".github/workflows/build.yml").read_text("utf-8")
    block = yml.split("name: state\n")[1].split("retention-days")[0]
    assert sorted(line.strip() for line in block.splitlines()[1:] if line.strip()) == sorted(ALL)
