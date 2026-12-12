import os
import random
import time
import tomllib

import pytest

from backupproof import cli, paths
from backupproof.app import perform_check
from backupproof.config import parse_config
from backupproof.db import Store
from backupproof.report import format_report
from tests.fakedrive import DAY, config_text, make_fake_drive, make_read_only, make_writable, snapshot


@pytest.fixture
def fake(tmp_path):
    d = make_fake_drive(tmp_path / "drive")
    cfg = parse_config(tomllib.loads(config_text(d["root"], d["source"])))
    return d, cfg


def run(cfg, **kw):
    kw.setdefault("send_email", False)
    kw.setdefault("rng", random.Random(5))
    return perform_check(cfg, **kw)


def test_healthy_drive_passes_and_is_untouched(fake, isolated_env):
    d, cfg = fake
    make_read_only(d["root"])
    before = snapshot(d["root"])
    out = run(cfg)
    assert snapshot(d["root"]) == before
    make_writable(d["root"])
    assert out.status == "OK", out.all_problems
    by = {s.name: s for s in out.sets}
    assert set(by) == {"file-history", "system-image", "macrium", "veeam", "photos"}
    assert by["photos"].file_count == 12 and by["photos"].sample_ok == 12
    assert all(s.source == "match" for s in by["photos"].samples)
    assert by["macrium"].format == "macrium"  # detected when not configured
    # temp folder cleaned, DB written to app data (not the drive)
    assert list(isolated_env["temp"].iterdir()) == []
    assert paths.db_path().is_file()
    with Store(paths.db_path()) as store:
        assert store.last_completed_run()["status"] == "OK"
        assert len(store.latest_set_results()) == 5


def test_stale_backup_fails(fake):
    _, cfg = fake
    out = run(cfg, now=time.time() + 5 * DAY)  # 120 h: over 48 h, under 192 h
    by = {s.name: s for s in out.sets}
    assert out.status == "FAIL"
    assert [p.code for p in by["file-history"].problems] == ["stale"]
    assert by["system-image"].status == "OK"  # 192 h limit not reached yet


def test_count_drop_over_threshold_fails(fake):
    d, cfg = fake
    assert run(cfg).status == "OK"
    victims = sorted(p for p in d["mirror"].rglob("*.jpg"))[:4]  # 4/12 = 33% > 20%
    for p in victims:
        p.unlink()
    out = run(cfg)
    photos = next(s for s in out.sets if s.name == "photos")
    codes = {p.code for p in photos.problems}
    assert "count_drop" in codes and photos.prev_file_count == 12 and photos.file_count == 8


def test_small_drop_is_fine(fake):
    d, cfg = fake
    run(cfg)
    next(d["mirror"].rglob("*.jpg")).unlink()  # 1/12 = 8%
    photos = next(s for s in run(cfg).sets if s.name == "photos")
    assert "count_drop" not in {p.code for p in photos.problems}


def test_drive_missing_fails_every_set(tmp_path):
    cfg = parse_config(tomllib.loads(config_text(tmp_path / "unplugged")))
    out = run(cfg)
    assert out.status == "FAIL"
    assert [p.code for p in out.problems] == ["drive_missing"]
    assert all(s.status == "FAIL" and s.problems[0].code == "drive_missing" for s in out.sets)


def test_path_missing_and_empty_sets(fake):
    d, _ = fake
    (d["root"] / "EmptySet").mkdir()
    extra = """
[[sets]]
name = "gone"
path = "NoSuchFolder"
max_age_hours = 24

[[sets]]
name = "blank"
path = "EmptySet"
max_age_hours = 24
"""
    cfg = parse_config(tomllib.loads(config_text(d["root"], sets_extra=extra)))
    by = {s.name: s for s in run(cfg).sets}
    assert [p.code for p in by["gone"].problems] == ["path_missing"]
    assert [p.code for p in by["blank"].problems] == ["empty"]


def test_source_unavailable_is_warn(fake, tmp_path):
    d, _ = fake
    cfg = parse_config(tomllib.loads(config_text(d["root"], tmp_path / "no-source")))
    photos = next(s for s in run(cfg).sets if s.name == "photos")
    assert photos.status == "WARN" and photos.problems[0].code == "source_unavailable"


def test_bit_rot_in_mirror_is_detected(fake):
    d, cfg = fake
    victim = sorted(d["mirror"].rglob("*.jpg"))[0]
    st = victim.stat()
    data = bytearray(victim.read_bytes())
    data[len(data) // 2] ^= 0x01
    victim.write_bytes(bytes(data))
    os.utime(victim, ns=(st.st_atime_ns, st.st_mtime_ns))  # same mtime as source: "unchanged"
    out = run(cfg)
    photos = next(s for s in out.sets if s.name == "photos")
    assert photos.status == "FAIL" and [p.code for p in photos.problems] == ["source_mismatch"]


def test_one_broken_set_does_not_stop_others(fake, monkeypatch):
    from backupproof import check

    _, cfg = fake
    real = check.scan_tree

    def flaky(root, *a, **k):
        if root.name == "Veeam":
            raise RuntimeError("boom")
        return real(root, *a, **k)

    monkeypatch.setattr(check, "scan_tree", flaky)
    by = {s.name: s for s in run(cfg).sets}
    assert by["veeam"].problems[0].code == "internal_error"
    assert by["photos"].status == "OK"


def test_budget_respected(fake):
    d, _ = fake
    cfg = parse_config(tomllib.loads(config_text(d["root"], check_extra="sample_budget_seconds = 0")))
    photos = next(s for s in run(cfg).sets if s.name == "photos")
    assert photos.sample_done == 0 and photos.problems[0].code == "no_samples_completed"
    assert photos.status == "WARN"


def test_report_lists_sets(fake):
    _, cfg = fake
    run(cfg)
    with Store(paths.db_path()) as store:
        text = format_report(store)
    assert "photos" in text and "file-history" in text and "Last 7 day(s): 1 run(s)" in text


# ------------------------------------------------------------------------- CLI (in-process)


@pytest.fixture
def cfg_file(tmp_path):
    d = make_fake_drive(tmp_path / "drive")
    p = tmp_path / "config.toml"
    p.write_text(config_text(d["root"], d["source"]), encoding="utf-8")
    return p, d


def test_cli_check_and_report(cfg_file, capsys):
    p, _ = cfg_file
    assert cli.main(["--config", str(p), "check", "--no-email"]) == 0
    out = capsys.readouterr().out
    assert "BackupProof check #1" in out and "photos" in out
    assert cli.main(["--config", str(p), "report"]) == 0
    assert "Last check: #1" in capsys.readouterr().out
    assert (paths.log_dir() / "backupproof.log").is_file()


def test_cli_exit_codes_on_findings(cfg_file, capsys):
    p, d = cfg_file
    old = time.time() - 30 * DAY
    for f in (d["root"] / "Veeam").rglob("*"):
        if f.is_file():
            os.utime(f, (old, old))
    assert cli.main(["--config", str(p), "check", "--no-email"]) == 1
    assert "stale" in capsys.readouterr().out
    assert cli.main(["--config", str(p), "check", "--no-email", "--task"]) == 0


def test_cli_unknown_set_and_bad_config(cfg_file, tmp_path, capsys):
    p, _ = cfg_file
    assert cli.main(["--config", str(p), "check", "--set", "nope"]) == 2
    bad = tmp_path / "bad.toml"
    bad.write_text("[drive]\nroot = 5\n", encoding="utf-8")
    assert cli.main(["--config", str(bad), "check"]) == 2
    assert "config error" in capsys.readouterr().err


def test_cli_only_selected_set(cfg_file, capsys):
    p, _ = cfg_file
    assert cli.main(["--config", str(p), "check", "--no-email", "--set", "photos"]) == 0
    with Store(paths.db_path()) as store:
        assert [r["set_name"] for r in store.latest_set_results()] == ["photos"]


def test_app_data_on_drive_is_refused(cfg_file, monkeypatch, capsys):
    p, d = cfg_file
    before = snapshot(d["root"])
    monkeypatch.setenv("BACKUPPROOF_HOME", str(d["root"] / "BackupProofData"))
    assert cli.main(["--config", str(p), "check", "--no-email"]) == 2
    assert "safety stop" in capsys.readouterr().err
    assert snapshot(d["root"]) == before
    assert not (d["root"] / "BackupProofData").exists()


def test_report_without_db(capsys):
    assert cli.main(["report"]) == 0
    assert "No results yet" in capsys.readouterr().out
