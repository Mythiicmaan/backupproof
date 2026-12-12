"""Small shared types: statuses and problems."""

from __future__ import annotations

from dataclasses import dataclass

OK = "OK"
WARN = "WARN"
FAIL = "FAIL"

_RANK = {OK: 0, WARN: 1, FAIL: 2}


@dataclass(frozen=True)
class Problem:
    """A finding about a backup set or the drive.

    ``severity`` is WARN (degraded, reported in the weekly summary) or FAIL (a real problem:
    triggers an immediate alert email).
    """

    code: str
    severity: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "severity": self.severity, "message": self.message}

    @classmethod
    def from_dict(cls, data: dict[str, str]) -> Problem:
        return cls(code=data["code"], severity=data["severity"], message=data["message"])


def fail(code: str, message: str) -> Problem:
    return Problem(code, FAIL, message)


def warn(code: str, message: str) -> Problem:
    return Problem(code, WARN, message)


def worst(statuses) -> str:
    """Return the most severe status of an iterable of statuses (OK if empty)."""
    result = OK
    for status in statuses:
        if _RANK.get(status, 0) > _RANK[result]:
            result = status
    return result


def status_of(problems) -> str:
    return worst(p.severity for p in problems)
