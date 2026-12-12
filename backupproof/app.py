"""High-level operations shared by the CLI: a guarded, locked, stored check run."""

from __future__ import annotations

import json
import logging
import os
import random
import time
from collections.abc import Callable

from backupproof import __version__, paths
from backupproof.check import RunOutcome, human_hours, run_check
from backupproof.config import Config
from backupproof.db import Store
from backupproof.drive import DriveResult, locate_drive
from backupproof.lock import InstanceLock
from backupproof.safety import ensure_outside

log = logging.getLogger(__name__)


def guard_write_locations(drive: DriveResult) -> None:
    """Refuse to run if app data or %TEMP% would be on the backup drive."""
    protected = drive.root if drive.root is not None else None
    ensure_outside(paths.app_dir(), protected, "app data folder")
    ensure_outside(paths.temp_base(), protected, "temp folder")


def write_status(outcome: RunOutcome | None = None, *, error: str | None = None, now: float | None = None) -> None:
    """Write %LOCALAPPDATA%\\BackupProof\\status.json for watchdogs such as HubWatch.

    Written atomically (temp file + rename). Never contains secrets or file contents.
    """
    now = time.time() if now is None else now
    data: dict = {"app": "BackupProof", "version": __version__, "updated_at": now}
    if error is not None:
        data.update(state="ERROR", error=error)
    elif outcome is not None and outcome.skipped:
        data.update(state="SKIPPED", reason=outcome.skip_reason)
    elif outcome is not None:
        data.update(
            state=outcome.status,
            run_id=outcome.run_id,
            trigger=outcome.trigger,
            started_at=outcome.started_at,
            finished_at=outcome.finished_at,
            failures=len(outcome.failures),
            warnings=sum(1 for _, p in outcome.all_problems if p.severity == "WARN"),
            sets={s.name: s.status for s in outcome.sets},
        )
    target = paths.status_path()
    previous = None
    if target.is_file() and data.get("state") == "SKIPPED":
        try:
            previous = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = None
    if previous and previous.get("state") not in (None, "SKIPPED"):
        # keep the last real result visible; just note that a catch-up was skipped
        previous["last_skip_at"] = now
        data = previous
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, target)


def perform_check(
    cfg: Config,
    *,
    drive: DriveResult | None = None,
    trigger: str = "manual",
    catch_up: bool = False,
    send_email: bool = True,
    only_sets: list[str] | None = None,
    now: float | None = None,
    rng: random.Random | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> RunOutcome:
    """Locate the drive, take the single-instance lock, run the check, store it, notify."""
    now = time.time() if now is None else now
    if drive is None:
        drive = locate_drive(cfg.drive)
    guard_write_locations(drive)
    with InstanceLock(paths.lock_path()):
        with Store(paths.db_path()) as store:
            if catch_up:
                last = store.last_completed_run()
                if last is not None and now - last["finished_at"] < cfg.check.catch_up_hours * 3600:
                    ago = human_hours((now - last["finished_at"]) / 3600)
                    reason = f"catch-up not needed: last check finished {ago} ago (catch_up_hours = {cfg.check.catch_up_hours:g})"
                    log.info(reason)
                    skipped = RunOutcome(None, trigger, now, finished_at=now, skipped=True, skip_reason=reason)
                    write_status(skipped, now=now)
                    return skipped
            log.info("check started (trigger=%s, drive=%s)", trigger, drive.root if drive.ok else "missing")
            outcome = run_check(cfg, store, drive, trigger=trigger, now=now, rng=rng, only_sets=only_sets, clock=clock)
            log.info("check #%s finished: %s", outcome.run_id, outcome.status)
            if send_email:
                from backupproof import notify

                for line in notify.after_check(cfg, store, outcome, now=outcome.finished_at or now):
                    outcome.notes.append(line)
            write_status(outcome, now=outcome.finished_at or now)
            return outcome
