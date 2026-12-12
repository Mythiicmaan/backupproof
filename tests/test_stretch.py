"""Stretch features: status.json heartbeat and `report --json`."""

import json
import time

from backupproof import cli, paths
from tests.fakedrive import config_text, make_fake_drive


def setup_cfg(tmp_path):
    d = make_fake_drive(tmp_path / "drive")
    p = tmp_path / "config.toml"
    p.write_text(config_text(d["root"], d["source"]), encoding="utf-8")
    return p, d


def test_status_json_after_check_and_skip(tmp_path, capsys):
    p, _ = setup_cfg(tmp_path)
    assert cli.main(["--config", str(p), "check", "--no-email"]) == 0
    status = json.loads(paths.status_path().read_text(encoding="utf-8"))
    assert status["state"] == "OK" and status["run_id"] == 1 and status["failures"] == 0
    assert status["sets"]["photos"] == "OK"
    assert abs(status["updated_at"] - time.time()) < 120
    # a skipped catch-up keeps the last real result visible
    assert cli.main(["--config", str(p), "check", "--no-email", "--catch-up"]) == 0
    status = json.loads(paths.status_path().read_text(encoding="utf-8"))
    assert status["state"] == "OK" and "last_skip_at" in status


def test_status_json_on_drive_missing(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(config_text(tmp_path / "unplugged"), encoding="utf-8")
    assert cli.main(["--config", str(p), "check", "--no-email", "--task"]) == 0
    status = json.loads(paths.status_path().read_text(encoding="utf-8"))
    assert status["state"] == "FAIL" and status["failures"] >= 1


def test_status_json_on_crash(tmp_path, monkeypatch):
    p, _ = setup_cfg(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("simulated crash")

    monkeypatch.setattr("backupproof.db.Store.add_set_result", boom)
    assert cli.main(["--config", str(p), "check", "--no-email", "--task"]) == 2
    status = json.loads(paths.status_path().read_text(encoding="utf-8"))
    assert status["state"] == "ERROR" and "simulated crash" in status["error"]


def test_report_json(tmp_path, capsys):
    p, _ = setup_cfg(tmp_path)
    cli.main(["--config", str(p), "check", "--no-email"])
    capsys.readouterr()
    assert cli.main(["--config", str(p), "report", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["last_run"]["status"] == "OK"
    names = {s["name"] for s in data["sets"]}
    assert names == {"file-history", "system-image", "macrium", "veeam", "photos"}
    photos = next(s for s in data["sets"] if s["name"] == "photos")
    assert photos["samples"]["ok"] == 12 and photos["problems"] == []
