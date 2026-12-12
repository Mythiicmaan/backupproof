import backupproof
from backupproof import cli


def test_version_is_set():
    assert backupproof.__version__.count(".") == 2


def test_cli_version_flag(capsys):
    try:
        cli.main(["--version"])
    except SystemExit as exc:
        assert exc.code == 0
    assert "backupproof" in capsys.readouterr().out
