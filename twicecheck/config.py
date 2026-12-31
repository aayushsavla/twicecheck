"""Reads the settings file (twicecheck.yml) that says what to test."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


class ConfigError(Exception):
    """The settings file is missing something or has a mistake."""


@dataclass
class Request:
    """One web request the tool will send to the app."""

    method: str
    path: str
    json: dict | None = None
    headers: dict = field(default_factory=dict)


@dataclass
class Check:
    """One thing to test.

    twice:        send the request two times in a row. The app must end up
                  in the same state as after one time. Turn this on only for
                  requests that are supposed to be safe to repeat, such as
                  payment messages.
    same_moment:  how many copies to send at the exact same time. The app
                  must end up in the same state as when they arrive one by
                  one. 0 means skip this test.
    together:     two DIFFERENT requests to send at the same moment. The app
                  must end up as if one of them had fully finished before
                  the other started (either order is fine). When this is
                  set, 'request' is not used.
    """

    name: str
    request: Request | None = None
    twice: bool = False
    same_moment: int = 0
    together: list[Request] = field(default_factory=list)


@dataclass
class Config:
    base_url: str
    database_url: str
    checks: list[Check]
    schema: str = "public"
    attempts: int = 10  # how many times to retry the same-moment test
    timeout_seconds: float = 30.0


def _require(data: dict, key: str, where: str):
    if key not in data:
        raise ConfigError(f"Missing '{key}' in {where}")
    return data[key]


def _read_request(data: dict, where: str) -> Request:
    return Request(
        method=str(_require(data, "method", where)).upper(),
        path=_require(data, "path", where),
        json=data.get("json"),
        headers=data.get("headers") or {},
    )


def load(path: str | Path) -> Config:
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"Settings file not found: {path}")

    data = yaml.safe_load(path.read_text()) or {}

    checks = []
    for index, item in enumerate(_require(data, "checks", str(path)), start=1):
        where = f"check number {index}"

        if "together" in item:
            pair = [_read_request(r, where) for r in item["together"] or []]
            if len(pair) != 2:
                raise ConfigError(f"{where}: 'together' needs exactly two requests")
            default_name = " + ".join(f"{r.method} {r.path}" for r in pair)
            checks.append(Check(name=item.get("name") or default_name, together=pair))
            continue

        request = _read_request(_require(item, "request", where), where)
        check = Check(
            name=item.get("name") or f"{request.method} {request.path}",
            request=request,
            twice=bool(item.get("twice", False)),
            same_moment=int(item.get("same_moment", 0)),
        )
        if not check.twice and check.same_moment < 2:
            raise ConfigError(
                f"{where} ('{check.name}') tests nothing. "
                "Set 'twice: true' or 'same_moment' to 2 or more."
            )
        checks.append(check)

    if not checks:
        raise ConfigError("The settings file has no checks")

    return Config(
        base_url=str(_require(data, "base_url", str(path))).rstrip("/"),
        database_url=_require(data, "database_url", str(path)),
        checks=checks,
        schema=data.get("schema", "public"),
        attempts=int(data.get("attempts", 10)),
        timeout_seconds=float(data.get("timeout_seconds", 30.0)),
    )
