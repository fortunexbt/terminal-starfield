"""Bounded local flight history. Simulation and snapshots never touch this file."""

from __future__ import annotations

import fcntl
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List

from .content import DEPTHS, DOCTRINES, HULLS, MODULES

OLD_ROUTES = ("frontier", "forge", "veil", "graveyard")      # stops in version 4 logs

MAX_LOG_CHARS = 1_000_000
HISTORY_LIMIT = 30
MAX_RECORD_NUMBER = 2 ** 63 - 1


class FlightLogError(Exception):
    """A log is unreadable, invalid, or could not be saved safely."""


def default_record_path() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "terminal-starfield" / "flight-log.json"


def _validate_result(entry: Any) -> None:
    if not isinstance(entry, dict):
        raise FlightLogError("invalid flight entry")
    for key in ("id", "finished_at"):
        value = entry.get(key)
        if not isinstance(value, str) or not 1 <= len(value) <= 80 or not value.isprintable():
            raise FlightLogError("invalid flight entry")
    if (entry.get("mode") not in ("campaign", "endless", "daily") or
            not isinstance(entry.get("ship"), str) or entry["ship"] not in HULLS or
            entry.get("outcome") not in ("game_over", "victory")):
        raise FlightLogError("invalid flight entry")
    for key in ("seed", "score", "kills", "wave", "best_combo"):
        value = entry.get(key)
        if type(value) is not int or (key != "seed" and not 0 <= value <= MAX_RECORD_NUMBER):
            raise FlightLogError("invalid flight entry")
    seconds = entry.get("seconds")
    # Check range before math.isfinite converts arbitrary-size integers to float.
    if (type(seconds) not in (int, float) or not 0 <= seconds <= MAX_RECORD_NUMBER or
            not math.isfinite(seconds)):
        raise FlightLogError("invalid flight duration")
    # Older logs remain readable; new rulesets carry their own replay identity.
    if "ruleset" in entry and (not isinstance(entry["ruleset"], str) or
                               not 1 <= len(entry["ruleset"]) <= 32 or not entry["ruleset"].isprintable()):
        raise FlightLogError("invalid flight ruleset")
    if "route" in entry:
        route = entry["route"]
        if (not isinstance(route, list) or len(route) > 32 or
                any(not isinstance(stop, str) or stop not in OLD_ROUTES for stop in route)):
            raise FlightLogError("invalid flight route")
    for key in ("grazes", "bosses"):
        if key in entry and (type(entry[key]) is not int or not 0 <= entry[key] <= MAX_RECORD_NUMBER):
            raise FlightLogError("invalid flight statistic")
    if "depth" in entry and (type(entry["depth"]) is not int or not 0 <= entry["depth"] < len(DEPTHS)):
        raise FlightLogError("invalid flight depth")
    if "day" in entry and (not isinstance(entry["day"], str) or len(entry["day"]) > 10 or not entry["day"].isprintable()):
        raise FlightLogError("invalid flight day")
    if "accuracy" in entry and (type(entry["accuracy"]) not in (int, float) or not 0 <= entry["accuracy"] <= 100):
        raise FlightLogError("invalid flight accuracy")


def empty_profile() -> Dict[str, Any]:
    return {"marks": 0, "owned": [], "depth": 0, "days": {}}


def _validate_profile(profile: Any) -> None:
    if (not isinstance(profile, dict) or type(profile.get("marks")) is not int or not 0 <= profile["marks"] <= MAX_RECORD_NUMBER or
            type(profile.get("depth")) is not int or not 0 <= profile["depth"] < len(DEPTHS) or
            not isinstance(profile.get("owned"), list) or not isinstance(profile.get("days"), dict) or len(profile["days"]) > 400):
        raise FlightLogError("invalid hangar")
    if any(item not in MODULES and item not in DOCTRINES for item in profile["owned"]):
        raise FlightLogError("invalid hangar")
    if any(len(day) > 10 or type(score) is not int or not 0 <= score <= MAX_RECORD_NUMBER for day, score in profile["days"].items()):
        raise FlightLogError("invalid hangar")


def load_records(path: Path) -> Dict[str, Any]:
    """Read without creating anything. Refuse malformed data instead of erasing it."""
    try:
        with Path(path).open("r", encoding="utf-8") as source:
            raw = source.read(MAX_LOG_CHARS + 1)
    except FileNotFoundError:
        return {"version": 1, "total_runs": 0, "best": None, "history": []}
    except (OSError, UnicodeError) as error:
        raise FlightLogError("cannot read flight log") from error
    try:
        if len(raw) > MAX_LOG_CHARS:
            raise FlightLogError("flight log is too large")
        data = json.loads(raw)
        if (not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1 or
                type(data.get("total_runs")) is not int or not 0 <= data["total_runs"] <= MAX_RECORD_NUMBER or
                not isinstance(data.get("history"), list) or len(data["history"]) > HISTORY_LIMIT or
                "best" not in data or data["total_runs"] < len(data["history"])):
            raise FlightLogError("invalid flight log")
        if data["best"] is not None:
            _validate_result(data["best"])
        for entry in data["history"]:
            _validate_result(entry)
        # The hangar arrived with version 5. Older logs simply do not have one yet.
        if "profile" in data:
            _validate_profile(data["profile"])
        return data
    except (ValueError, TypeError, RecursionError) as error:
        raise FlightLogError("invalid flight log") from error


def _write(path: Path, change: Any) -> Dict[str, Any]:
    """Serialize writers, apply `change` to fresh data, then replace the file atomically."""
    path = Path(path)
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_fd = os.open(str(path) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(lock_fd, "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = load_records(path)
            if change(data) is False:
                return data
            fd, temporary = tempfile.mkstemp(prefix="flight-", suffix=".tmp", dir=path.parent)
            with os.fdopen(fd, "w", encoding="utf-8") as destination:
                json.dump(data, destination, indent=2, allow_nan=False)
                destination.write("\n")
                destination.flush()
                os.fsync(destination.fileno())
            os.replace(temporary, path)
            temporary = None
            return data
    except (OSError, ValueError) as error:
        raise FlightLogError("cannot save flight log") from error
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def record_run(path: Path, entry: Dict[str, Any], marks: int = 0) -> Dict[str, Any]:
    """Log a finished flight and pay its marks into the hangar."""
    _validate_result(entry)

    def add(data: Dict[str, Any]) -> Any:
        if any(previous["id"] == entry["id"] for previous in data["history"]):
            return False
        if data["total_runs"] == MAX_RECORD_NUMBER:
            raise FlightLogError("flight count limit reached")
        data["total_runs"] += 1
        data["history"] = [dict(entry)] + data["history"][:HISTORY_LIMIT - 1]
        if data["best"] is None or entry["score"] > data["best"]["score"]:
            data["best"] = dict(entry)
        profile = data.setdefault("profile", empty_profile())
        profile["marks"] = min(MAX_RECORD_NUMBER, profile["marks"] + max(0, marks))
        if entry["outcome"] == "victory" and entry.get("mode") == "campaign":
            profile["depth"] = min(len(DEPTHS) - 1, max(profile["depth"], entry.get("depth", 0) + 1))
        if entry.get("day"):
            days = profile["days"]
            days[entry["day"]] = max(days.get(entry["day"], 0), entry["score"])
            for day in sorted(days)[:-60]:
                del days[day]
        return True

    return _write(path, add)


def buy(path: Path, item: str, price: int) -> Dict[str, Any]:
    """Spend marks on a module or a fit. Nothing happens without enough marks."""
    def pay(data: Dict[str, Any]) -> Any:
        profile = data.setdefault("profile", empty_profile())
        if item in profile["owned"] or profile["marks"] < price:
            return False
        profile["marks"] -= price
        owned: List[str] = profile["owned"]
        owned.append(item)
        return True

    return _write(path, pay)
