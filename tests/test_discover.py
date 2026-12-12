import tomllib

from backupproof import cli
from backupproof.config import parse_config
from backupproof.discover import discover, render_config, slugify, toml_str
from tests.fakedrive import make_fake_drive, snapshot


def test_discover_finds_each_format(tmp_path):
    root = make_fake_drive(tmp_path / "drive")["root"]
    d = discover(root)
    by_rel = {s.rel: s.guess.format for s in d.sets}
    assert by_rel == {
        "FileHistory": "filehistory",
        "Macrium": "macrium",
        "Mirror": "mirror",
        "Veeam": "veeam",
        "WindowsImageBackup": "windows_image",
    }
    assert "System Volume Information" in d.skipped


def test_rendered_config_parses_and_validates(tmp_path):
    root = make_fake_drive(tmp_path / "drive")["root"]
    text = render_config(discover(root))
    data = tomllib.loads(text)
    cfg = parse_config(data)
    assert cfg.drive.root == str(root)
    assert {s.name for s in cfg.sets} == {"filehistory", "macrium", "mirror", "veeam", "windowsimagebackup"}
    img = next(s for s in cfg.sets if s.format == "windows_image")
    assert img.drop_threshold_pct == 0 and img.max_age_hours == 192
    assert cfg.email.enabled is True and cfg.email.keyring_service == "homeapps-smtp"


def test_render_with_identity(tmp_path):
    root = make_fake_drive(tmp_path / "drive")["root"]
    d = discover(root, letter="H:", label="BACKUPDRIVE", serial="ABCD-1234")
    cfg = parse_config(tomllib.loads(render_config(d)))
    assert (cfg.drive.letter, cfg.drive.label, cfg.drive.serial, cfg.drive.root) == ("H:", "BACKUPDRIVE", "ABCD-1234", None)


def test_tip_for_folder_with_several_backup_subfolders(tmp_path):
    root = tmp_path / "drive"
    for app in ("AppOne", "AppTwo", "AppThree"):
        (root / "Backups" / app).mkdir(parents=True)
        (root / "Backups" / app / "backup-2026-12-01.zip").write_bytes(b"x")
    (root / "Single" / "Only").mkdir(parents=True)
    (root / "Single" / "Only" / "f.txt").write_bytes(b"y")
    text = render_config(discover(root))
    assert "This folder has 3 subfolders (AppOne, AppThree, AppTwo)" in text
    assert "path = 'Backups\\AppOne'" in text
    assert text.count("subfolders (") == 1  # no tip for a folder with a single subfolder
    parse_config(tomllib.loads(text))  # tip is comments only; config stays valid


def test_empty_drive_still_gives_valid_config(tmp_path):
    (tmp_path / "blank").mkdir()
    cfg = parse_config(tomllib.loads(render_config(discover(tmp_path / "blank"))))
    assert cfg.sets[0].path == "" and cfg.sets[0].format == "empty"


def test_slugify_and_toml_str():
    used = set()
    assert slugify("My Photos!", used) == "my-photos"
    assert slugify("my photos", used) == "my-photos-2"
    assert tomllib.loads(f"x = {toml_str('C:/a b')}")["x"] == "C:/a b"
    assert tomllib.loads(f"x = {toml_str(chr(92) + 'it' + chr(39) + 's')}")["x"] == "\\it's"


def test_cli_discover_output_never_on_drive(tmp_path, capsys):
    root = make_fake_drive(tmp_path / "drive")["root"]
    before = snapshot(root)
    out = tmp_path / "cfg" / "config.toml"
    assert cli.main(["discover", "--root", str(root), "--output", str(out)]) == 0
    assert parse_config(tomllib.loads(out.read_text(encoding="utf-8"))).sets
    # refuses to overwrite, and refuses to write onto the drive
    assert cli.main(["discover", "--root", str(root), "--output", str(out)]) == 2
    assert cli.main(["discover", "--root", str(root), "--output", str(root / "config.toml")]) == 2
    assert "never writes" in capsys.readouterr().err
    assert snapshot(root) == before


def test_cli_discover_prints(tmp_path, capsys):
    root = make_fake_drive(tmp_path / "drive")["root"]
    assert cli.main(["discover", "--root", str(root)]) == 0
    assert "[[sets]]" in capsys.readouterr().out
