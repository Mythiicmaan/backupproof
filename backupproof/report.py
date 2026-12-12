"""Human-readable text for check output, `report`, and email bodies."""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from datetime import datetime

from backupproof.check import RunOutcome, human_hours
from backupproof.db import Store, problems_from_json
from backupproof.models import FAIL, Problem


def human_bytes(n: int | None) -> str:
    if n is None:
        return "-"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def local_time(ts: float | None) -> str:
    if ts is None:
        return "-"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [max(len(str(x)) for x in col) for col in zip(headers, *rows)] if rows else [len(h) for h in headers]
    line = lambda cells: "  ".join(str(c).ljust(w) for c, w in zip(cells, widths)).rstrip()  # noqa: E731
    return "\n".join([line(headers), line(["-" * w for w in widths])] + [line(r) for r in rows])


def _samples_cell(ok: int, total: int, target: int, partial: int) -> str:
    if not target:
        return "-"
    cell = f"{ok}/{target} ok"
    if partial:
        cell += f", {partial} partial"
    if total < target:
        cell += f", {target - total} not reached"
    return cell


def _change(now_val: int | None, prev_val: int | None) -> str:
    if now_val is None or not prev_val:
        return ""
    pct = (now_val - prev_val) * 100.0 / prev_val
    return f" ({pct:+.0f}%)" if abs(pct) >= 0.5 else ""


def group_problems(items: list[tuple[str | None, Problem]], limit: int = 5) -> list[str]:
    """Group problems by (set, code) and show at most ``limit`` examples per group."""
    groups: dict[tuple[str | None, str, str], list[str]] = defaultdict(list)
    for set_name, p in items:
        groups[(set_name, p.severity, p.code)].append(p.message)
    lines = []
    for (set_name, severity, code), messages in groups.items():
        prefix = f"[{severity}] {set_name + ': ' if set_name else ''}{code}"
        if len(messages) == 1:
            lines.append(f"{prefix}: {messages[0]}")
        else:
            lines.append(f"{prefix} x{len(messages)}:")
            lines.extend(f"    - {m}" for m in messages[:limit])
            if len(messages) > limit:
                lines.append(f"    - ... and {len(messages) - limit} more")
    return lines


def format_outcome(outcome: RunOutcome) -> str:
    if outcome.skipped:
        return f"Skipped: {outcome.skip_reason}"
    d = outcome.drive
    if d and d.ok:
        ident = f"label {d.label!r}, serial {d.serial}" if d.label or d.serial else "identity not checked"
        drive_line = f"Drive: {d.root} ({ident}{', verified' if d.identity_verified else ''})"
    else:
        drive_line = "Drive: NOT AVAILABLE"
    rows = []
    for s in outcome.sets:
        rows.append(
            [
                s.name,
                s.status,
                s.format or "-",
                human_hours(s.age_hours) if s.age_hours is not None else "-",
                (f"{s.file_count:,}" if s.file_count is not None else "-") + _change(s.file_count, s.prev_file_count),
                human_bytes(s.total_bytes) + _change(s.total_bytes, s.prev_total_bytes),
                _samples_cell(s.sample_ok, len(s.samples), s.sample_target, s.sample_partial),
            ]
        )
    parts = [
        f"BackupProof check #{outcome.run_id} at {local_time(outcome.started_at)}: {outcome.status}",
        drive_line,
        "",
        _table(["SET", "STATUS", "FORMAT", "NEWEST", "FILES", "SIZE", "SAMPLES"], rows),
    ]
    probs = group_problems(outcome.all_problems)
    if probs:
        parts += ["", "Problems:"] + [f"  {line}" for line in probs]
    if outcome.notes:
        parts += ["", "Notes:"] + [f"  {n}" for n in outcome.notes]
    return "\n".join(parts)


def format_report(store: Store, now: float | None = None, days: int = 7) -> str:
    now = time.time() if now is None else now
    since = now - days * 86400
    last = store.last_completed_run()
    lines = ["BackupProof report", ""]
    if last is None:
        lines.append("No completed checks yet. Run `backupproof check`.")
        return "\n".join(lines)
    lines.append(
        f"Last check: #{last['id']} at {local_time(last['started_at'])} ({last['trigger']}): {last['status']}"
        + (f", drive {last['drive_root']}" if last["drive_root"] else ", drive not available")
    )
    latest = store.latest_set_results()
    rows = []
    open_problems: list[tuple[str | None, Problem]] = [(None, p) for p in problems_from_json(last["problems"])]
    for r in latest:
        rows.append(
            [
                r["set_name"],
                r["status"],
                r["format"] or "-",
                local_time(r["checked_at"]),
                human_hours(r["age_hours"]) if r["age_hours"] is not None else "-",
                f"{r['file_count']:,}" if r["file_count"] is not None else "-",
                human_bytes(r["total_bytes"]),
                _samples_cell(
                    r["sample_ok"] or 0,
                    (r["sample_done"] or 0) + (r["sample_partial"] or 0),
                    r["sample_target"] or 0,
                    r["sample_partial"] or 0,
                )
                if r["sample_target"]
                else "-",
            ]
        )
        open_problems.extend((r["set_name"], p) for p in problems_from_json(r["problems"]) if p not in [q for _, q in open_problems])
    lines += ["", _table(["SET", "STATUS", "FORMAT", "CHECKED", "NEWEST", "FILES", "SIZE", "SAMPLES"], rows)]
    if open_problems:
        lines += ["", "Current problems:"] + [f"  {line}" for line in group_problems(open_problems)]

    runs = store.runs_since(since)
    results = store.set_results_since(since)
    lines += ["", f"Last {days} day(s): {len(runs)} run(s)"]
    statuses = Counter(r["status"] for r in runs)
    if runs:
        lines.append("  runs by status: " + ", ".join(f"{k or 'RUNNING'}={v}" for k, v in sorted(statuses.items(), key=str)))
    per_set: dict[str, Counter] = defaultdict(Counter)
    verified: Counter = Counter()
    verified_bytes: Counter = Counter()
    for r in results:
        per_set[r["set_name"]][r["status"]] += 1
        verified[r["set_name"]] += r["sample_ok"] or 0
        verified_bytes[r["set_name"]] += r["sample_bytes"] or 0
    for name in sorted(per_set):
        c = per_set[name]
        lines.append(
            f"  {name}: " + ", ".join(f"{k}={v}" for k, v in sorted(c.items()))
            + f"; {verified[name]} file(s) verified ({human_bytes(verified_bytes[name])} read)"
        )
    failed_mail = [n for n in store.notifications_since(since) if not n["ok"]]
    if failed_mail:
        lines += ["", "Email problems:"] + [
            f"  {local_time(n['sent_at'])} {n['kind']}: {n['error']}" for n in failed_mail[-5:]
        ]
    return "\n".join(lines)


def report_json(store: Store, now: float | None = None, days: int = 7) -> dict:
    """Machine-readable report (``backupproof report --json``)."""
    now = time.time() if now is None else now
    last = store.last_completed_run()
    sets = []
    for r in store.latest_set_results():
        sets.append(
            {
                "name": r["set_name"],
                "path": r["rel_path"],
                "format": r["format"],
                "status": r["status"],
                "checked_at": r["checked_at"],
                "newest_age_hours": r["age_hours"],
                "max_age_hours": r["max_age_hours"],
                "file_count": r["file_count"],
                "total_bytes": r["total_bytes"],
                "samples": {
                    "target": r["sample_target"],
                    "ok": r["sample_ok"],
                    "failed": r["sample_failed"],
                    "partial": r["sample_partial"],
                    "bytes_read": r["sample_bytes"],
                },
                "problems": [p.to_dict() for p in problems_from_json(r["problems"])],
            }
        )
    runs = store.runs_since(now - days * 86400)
    return {
        "generated_at": now,
        "last_run": None
        if last is None
        else {
            "id": last["id"],
            "trigger": last["trigger"],
            "status": last["status"],
            "started_at": last["started_at"],
            "finished_at": last["finished_at"],
            "drive_root": last["drive_root"],
            "problems": [p.to_dict() for p in problems_from_json(last["problems"])],
        },
        "sets": sets,
        "history": {"days": days, "runs": len(runs), "by_status": dict(Counter(r["status"] or "RUNNING" for r in runs))},
    }


def has_failures(outcome: RunOutcome) -> bool:
    return outcome.status == FAIL or any(p.severity == FAIL for _, p in outcome.all_problems)
