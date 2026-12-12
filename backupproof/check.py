"""Run a check: per set freshness, totals vs last run, and sample verification."""

from __future__ import annotations

import logging
import random
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from backupproof import formats
from backupproof.config import Config, SetConfig
from backupproof.db import Store
from backupproof.drive import DriveResult
from backupproof.formats import detect_format
from backupproof.models import FAIL, OK, Problem, fail, status_of, warn, worst
from backupproof.safety import UnsafeWriteError, ensure_outside
from backupproof.scan import scan_tree
from backupproof.verify import PARTIAL, SampleResult, verify_sample

log = logging.getLogger(__name__)


def human_hours(hours: float) -> str:
    if hours < 1:
        return f"{hours * 60:.0f} min"
    if hours < 48:
        return f"{hours:.1f} h"
    return f"{hours / 24:.1f} days"


@dataclass
class SetResult:
    name: str
    rel_path: str
    format: str | None
    status: str
    checked_at: float
    max_age_hours: float
    newest_mtime: float | None = None
    newest_rel: str | None = None
    age_hours: float | None = None
    file_count: int | None = None
    total_bytes: int | None = None
    prev_file_count: int | None = None
    prev_total_bytes: int | None = None
    sample_target: int = 0
    samples: list[SampleResult] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    duration_s: float = 0.0

    @property
    def sample_ok(self) -> int:
        return sum(1 for s in self.samples if s.outcome == "ok")

    @property
    def sample_failed(self) -> int:
        return sum(1 for s in self.samples if s.problem is not None and s.problem.severity == FAIL)

    @property
    def sample_partial(self) -> int:
        return sum(1 for s in self.samples if s.outcome == PARTIAL)

    @property
    def sample_done(self) -> int:
        return sum(1 for s in self.samples if s.completed)

    @property
    def sample_bytes(self) -> int:
        return sum(s.bytes_read for s in self.samples)


@dataclass
class RunOutcome:
    run_id: int | None
    trigger: str
    started_at: float
    finished_at: float | None = None
    status: str = OK
    drive: DriveResult | None = None
    sets: list[SetResult] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)  # run-level (e.g. drive missing)
    notes: list[str] = field(default_factory=list)
    skipped: bool = False
    skip_reason: str | None = None

    @property
    def all_problems(self) -> list[tuple[str | None, Problem]]:
        out: list[tuple[str | None, Problem]] = [(None, p) for p in self.problems]
        for s in self.sets:
            out.extend((s.name, p) for p in s.problems if p not in self.problems)
        return out

    @property
    def failures(self) -> list[tuple[str | None, Problem]]:
        return [(n, p) for n, p in self.all_problems if p.severity == FAIL]


def _drop_problem(kind: str, before: int | None, after: int, threshold_pct: float) -> Problem | None:
    if not before or threshold_pct <= 0:
        return None
    drop_pct = (before - after) * 100.0 / before
    if drop_pct > threshold_pct:
        what = "file count" if kind == "count_drop" else "total size"
        return fail(kind, f"{what} fell {drop_pct:.0f}% since the last check ({before:,} -> {after:,}; limit {threshold_pct:g}%)")
    return None


def check_set(
    cfg: Config,
    s: SetConfig,
    drive_root: Path,
    *,
    store: Store,
    now: float,
    rng: random.Random,
    temp_dir: Path,
    clock: Callable[[], float] = time.monotonic,
) -> SetResult:
    t0 = clock()
    set_dir = Path(drive_root, *s.path.split("\\")) if s.path else Path(drive_root)
    r = SetResult(
        name=s.name,
        rel_path=s.path or "\\",
        format=s.format,
        status=OK,
        checked_at=now,
        max_age_hours=s.max_age_hours,
    )
    try:
        if not set_dir.is_dir():
            r.problems.append(fail("path_missing", f"folder {s.path or '(drive root)'} not found on the backup drive"))
            return r

        guess = detect_format(set_dir)
        r.format = s.format or guess.format
        if s.format and guess.format != s.format and guess.format not in (formats.EMPTY, formats.UNKNOWN, formats.MIRROR):
            r.problems.append(warn("format_changed", f"configured as {s.format} but now looks like {guess.format} ({guess.evidence})"))

        scan = scan_tree(set_dir, cfg.sample_size_for(s), rng)
        if scan.root_error:
            if scan.root_error.startswith("access denied"):
                r.problems.append(
                    fail("access_denied", f"cannot read {s.path or 'drive root'} ({scan.root_error}); see README troubleshooting")
                )
            else:
                r.problems.append(fail("scan_error", f"cannot list {s.path or 'drive root'}: {scan.root_error}"))
            return r

        r.file_count, r.total_bytes = scan.file_count, scan.total_bytes
        r.newest_mtime, r.newest_rel = scan.newest_mtime, scan.newest_rel
        if scan.denied_dirs:
            examples = ", ".join(scan.denied_examples[:3])
            r.problems.append(warn("unreadable_dirs", f"{scan.denied_dirs} folder(s) could not be read and were skipped (e.g. {examples})"))

        if scan.file_count == 0:
            r.problems.append(fail("empty", "no files found in the backup set"))
        elif scan.newest_mtime is not None:
            r.age_hours = max(0.0, (now - scan.newest_mtime) / 3600.0)
            if r.age_hours > s.max_age_hours:
                r.problems.append(
                    fail(
                        "stale",
                        f"newest file is {human_hours(r.age_hours)} old (limit {s.max_age_hours:g} h): {scan.newest_rel}",
                    )
                )

        prev = store.previous_set_result(s.name)
        if prev is not None:
            r.prev_file_count, r.prev_total_bytes = prev["file_count"], prev["total_bytes"]
            threshold = cfg.drop_threshold_for(s)
            for p in (
                _drop_problem("count_drop", r.prev_file_count, scan.file_count, threshold),
                _drop_problem("size_drop", r.prev_total_bytes, scan.total_bytes, threshold),
            ):
                if p:
                    r.problems.append(p)

        source_root: Path | None = None
        if s.source:
            source_root = Path(s.source)
            if not source_root.is_dir():
                r.problems.append(warn("source_unavailable", f"source folder {s.source} is not available; SHA-256 source comparison skipped"))
                source_root = None

        r.sample_target = len(scan.sample)
        deadline = clock() + cfg.check.sample_budget_seconds
        for entry in scan.sample:
            if clock() > deadline:
                break
            res = verify_sample(
                set_dir,
                entry,
                temp_dir=temp_dir,
                deadline=deadline,
                copy_max_bytes=cfg.check.copy_max_mb * 1024 * 1024,
                protected_root=drive_root,
                source_root=source_root,
                fmt=r.format,
                clock=clock,
            )
            r.samples.append(res)
            if res.problem is not None:
                r.problems.append(res.problem)
        if r.sample_target and r.sample_done == 0:
            r.problems.append(
                warn("no_samples_completed", "the time budget ran out before any sampled file was fully verified")
            )
        return r
    finally:
        r.status = status_of(r.problems)
        r.duration_s = clock() - t0


def run_check(
    cfg: Config,
    store: Store,
    drive: DriveResult,
    *,
    trigger: str = "manual",
    now: float | None = None,
    rng: random.Random | None = None,
    temp_parent: Path | None = None,
    only_sets: list[str] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> RunOutcome:
    """Check every configured set (or ``only_sets``) and store the results."""
    now = time.time() if now is None else now
    t0 = clock()
    if rng is None:
        rng = random.Random(cfg.check.sample_seed) if cfg.check.sample_seed is not None else random.Random()
    sets = cfg.sets
    if only_sets:
        wanted = {n.lower() for n in only_sets}
        sets = [s for s in sets if s.name.lower() in wanted]

    outcome = RunOutcome(run_id=store.start_run(trigger, now), trigger=trigger, started_at=now, drive=drive)
    error: str | None = None
    try:
        if not drive.ok:
            outcome.problems.append(drive.problem)
            for s in sets:
                outcome.sets.append(
                    SetResult(s.name, s.path or "\\", s.format, FAIL, now, s.max_age_hours, problems=[drive.problem])
                )
        else:
            if not drive.identity_verified:
                outcome.notes.append("drive identity not verified: set [drive] label or serial in config.toml")
            temp_parent = Path(tempfile.gettempdir()) if temp_parent is None else Path(temp_parent)
            ensure_outside(temp_parent, drive.root, "temp folder")
            temp_dir = Path(tempfile.mkdtemp(prefix="backupproof-", dir=temp_parent))
            try:
                for s in sets:
                    try:
                        res = check_set(cfg, s, drive.root, store=store, now=now, rng=rng, temp_dir=temp_dir, clock=clock)
                    except UnsafeWriteError:
                        raise
                    except Exception as exc:  # one broken set must not stop the others
                        log.exception("set %s: unexpected error", s.name)
                        res = SetResult(
                            s.name, s.path or "\\", s.format, FAIL, now, s.max_age_hours,
                            problems=[fail("internal_error", f"unexpected error: {exc!r}")],
                        )
                    outcome.sets.append(res)
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)
        for res in outcome.sets:
            store.add_set_result(outcome.run_id, res)
        outcome.status = worst([status_of(outcome.problems)] + [s.status for s in outcome.sets])
        return outcome
    except BaseException as exc:
        error = repr(exc)
        outcome.status = "ERROR"
        raise
    finally:
        outcome.finished_at = now + (clock() - t0)
        store.finish_run(
            outcome.run_id,
            finished_at=outcome.finished_at,
            status=outcome.status,
            drive=drive,
            problems=outcome.problems,
            error=error,
        )
