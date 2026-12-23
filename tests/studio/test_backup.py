"""Scheduled backups (studio/server/backup.py), without a database."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "studio" / "server"))

import backup  # noqa: E402


@pytest.fixture()
def site(tmp_path, monkeypatch):
    projects = tmp_path / "projects"
    (projects / "film" / "media").mkdir(parents=True)
    (projects / "film" / "media" / "a.mp4").write_bytes(b"video")
    (projects / ".usage.jsonl").write_text("{}\n")
    monkeypatch.setenv("PROJECTS_ROOT", str(projects))
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setattr(backup, "_database_url", lambda: "")
    settings = {"enabled": True, "intervalHours": 24, "keep": 2, "includeFiles": True}
    monkeypatch.setattr(backup, "config", lambda: dict(settings))
    return tmp_path, projects, settings


def test_backup_keeps_unchanged_files_once_and_rotates(site):
    tmp, projects, _ = site
    first = backup.run_backup()
    assert first["files"] == {"count": 2, "bytes": 8} and first["database"] is None
    second = backup.run_backup()
    copy = lambda m: tmp / "backups" / m["name"] / "files" / "film" / "media" / "a.mp4"
    assert copy(first).stat().st_ino == copy(second).stat().st_ino
    (projects / "film" / "media" / "a.mp4").write_bytes(b"new video")
    third = backup.run_backup()
    assert copy(third).read_bytes() == b"new video" and copy(second).read_bytes() == b"video"
    assert [b["name"] for b in backup.list_backups()] == [third["name"], second["name"]]
    assert not list((tmp / "backups").glob("*.partial"))


def test_restore_puts_files_back(site):
    tmp, _, _ = site
    made = backup.run_backup()
    target = tmp / "restored"
    assert backup.restore(made["name"], "", target) == ["files"]
    assert (target / "film" / "media" / "a.mp4").read_bytes() == b"video"
    with pytest.raises(backup.BackupError):
        backup.restore("../projects", "", target)


def test_schedule_and_failures(site, monkeypatch):
    tmp, _, settings = site
    assert backup.due()
    backup.run_backup()
    assert not backup.due()
    assert backup.due(time.time() + 25 * 3600)

    settings["includeFiles"] = False  # nothing left to back up
    with pytest.raises(backup.BackupError):
        backup.run_backup()
    assert "nothing to back up" in backup.status()["lastError"]["error"]
    assert not backup.due(time.time()) and len(backup.list_backups()) == 1

    settings["enabled"] = False
    assert not backup.due(time.time() + 1000 * 3600)


def test_only_one_backup_at_a_time(site):
    with backup._lock() as free:
        assert free and backup.running()
        assert backup.run_backup() is None


def test_backups_may_not_live_in_the_served_folder(site, monkeypatch):
    _, projects, _ = site
    monkeypatch.setenv("BACKUP_DIR", str(projects / "backups"))
    with pytest.raises(backup.BackupError):
        backup.backup_dir()


def test_database_password_is_not_on_the_command_line(monkeypatch):
    seen = {}

    def fake_run(cmd, env, **_):
        seen.update(cmd=cmd, env=env)
        return type("R", (), {"returncode": 0, "stderr": ""})()

    monkeypatch.setattr(backup.shutil, "which", lambda _t: "/usr/bin/x")
    monkeypatch.setattr(backup.subprocess, "run", fake_run)
    backup._pg_tool("pg_restore", "postgresql://app:s3cr%40t@db.test:6000/shop?sslmode=require", ["--clean", "/x/db.dump"])
    assert not any("s3cr" in part for part in seen["cmd"])
    assert seen["env"]["PGPASSWORD"] == "s3cr@t" and seen["env"]["PGSSLMODE"] == "require"
    assert seen["cmd"][-1] == "/x/db.dump" and "shop" in seen["cmd"]
