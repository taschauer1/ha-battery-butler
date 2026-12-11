"""When will a battery be empty? Pure rules without Home Assistant imports, tested in tests/test_forecast.py.

Two hints, the earlier one wins:

- Trend: how fast the level falls in the current battery cycle (least squares over the daily means of the last
  TREND_DAYS days), projected to EMPTY percent. Many coin cell devices report 100 % for a long time and then drop to
  0 within weeks, so the trend only speaks once the level is really falling.
- Lifetime: how long batteries lasted in this device before (median of the completed cycles), or in devices of the
  same group (same battery type and model). Counted from the start of the current cycle.

A cycle starts with a battery change. Changes are found in the daily statistics (a rise of at least RISE points) or
recorded by hand. Before the first change the start is only known if the first value looks like a fresh battery
(FRESH percent or more); that cycle then counts as approximate.

Devices that only report "battery low" (binary) have no level: cycles run from a change (warning off, or recorded by
hand) to the next warning.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median

EMPTY = 5.0  # percent: the projection target
LOW = 20.0  # percent: counts as due now (same threshold as the "Akkus niedrig" sensor)
RISE = 25.0  # points: a rise of at least this much within a few days is a battery change
WEAK = 60.0  # percent: ... but only from a level at or below this
FRESH = 95.0  # percent: a first value this high counts as the start of a cycle
TREND_DAYS = 45
TREND_MIN_POINTS = 5
TREND_MIN_SPAN = timedelta(days=5)
TREND_MIN_DROP = 3.0  # points
MIN_CYCLE = timedelta(days=14)  # shorter cycles (a bad battery, a test) do not teach a lifetime
MAX_HORIZON = timedelta(days=5 * 365)
SAME_CHANGE = timedelta(days=3)  # a change found in the statistics and one recorded by hand within this are the same

TREND = "trend"
LIFETIME = "lifetime"
GROUP = "group"
NOW = "now"

HIGH = "hoch"
MEDIUM = "mittel"
LOW_CONFIDENCE = "niedrig"


@dataclass(frozen=True)
class Day:
    """One day of the long-term statistics: start of the day (UTC) and mean, min and max of the level."""

    at: datetime
    mean: float
    low: float
    high: float


@dataclass
class History:
    """What is known about one device: daily levels (percent devices) or warning periods (binary devices)."""

    days: list[Day] = field(default_factory=list)
    changes: list[datetime] = field(default_factory=list)  # recorded by hand
    warnings: list[datetime] = field(default_factory=list)  # binary: the warning came on
    cleared: list[datetime] = field(default_factory=list)  # binary: the warning went off
    level: float | None = None  # current percent
    low: bool | None = None  # current binary state


@dataclass(frozen=True)
class Forecast:
    empty_at: datetime | None
    method: str | None
    confidence: str | None
    cycle_start: datetime | None
    cycle_start_approx: bool
    changes: list[datetime]
    lifetimes_days: list[float]
    slope_per_day: float | None
    due: bool


def merge_changes(found: list[datetime], recorded: list[datetime]) -> list[datetime]:
    """Changes from both sources, sorted; a found change close to a recorded one is the same change."""
    result = sorted(recorded)
    for at in sorted(found):
        if all(abs(at - r) > SAME_CHANGE for r in recorded):
            result.append(at)
    return sorted(result)


def detect_changes(days: list[Day]) -> list[datetime]:
    """A day whose mean lies RISE points above the typical level of the three days before it (their median), with
    that level at most WEAK percent, is a battery change. Means and the median, not min and max: some devices report
    a single 0 % now and then (seen on a Shelly BLU Button), which must not look like an empty battery."""
    changes: list[datetime] = []
    for i in range(1, len(days)):
        before = median(d.mean for d in days[max(0, i - 3):i])
        if before <= WEAK and days[i].mean - before >= RISE and days[i].mean >= 60:
            if not changes or days[i].at - changes[-1] > SAME_CHANGE:
                changes.append(days[i].at)
    return changes


def _cycle_end(days: list[Day], start: datetime, change: datetime) -> datetime:
    """End of a completed cycle: the first day at LOW percent or below (coin cells drop within a day and then sit at a
    few percent until someone notices), else the change."""
    return next((d.at for d in days if start < d.at < change and d.mean <= LOW), change)


def _lifetimes(days: list[Day], starts: list[datetime], changes: list[datetime]) -> list[float]:
    result = []
    for start, change in zip(starts, changes, strict=True):
        end = _cycle_end(days, start, change)
        if end - start >= MIN_CYCLE:
            result.append((end - start).total_seconds() / 86400)
    return result


def level_cycles(history: History) -> tuple[list[datetime], list[float], datetime | None, bool]:
    """Changes, lifetimes of completed cycles (days), start of the current cycle and whether it is approximate."""
    changes = merge_changes(detect_changes(history.days), history.changes)
    starts: list[datetime] = []
    approx_first = False
    if history.days and history.days[0].mean >= FRESH and (not changes or changes[0] > history.days[0].at):
        starts.append(history.days[0].at)
        approx_first = True
    starts.extend(changes)
    lifetimes = _lifetimes(history.days, starts[:-1], starts[1:]) if len(starts) > 1 else []
    current = starts[-1] if starts else None
    approx = approx_first and current == (history.days[0].at if history.days else None)
    return changes, lifetimes, current, approx


def binary_cycles(history: History) -> tuple[list[datetime], list[float], datetime | None]:
    """Changes (warning cleared or recorded), lifetimes from a change to the next warning, start of the current cycle."""
    changes = merge_changes(history.cleared, history.changes)
    lifetimes: list[float] = []
    for change in changes:
        nxt = next((w for w in sorted(history.warnings) if w > change), None)
        if nxt is not None and nxt - change >= MIN_CYCLE:
            lifetimes.append((nxt - change).total_seconds() / 86400)
    return changes, lifetimes, changes[-1] if changes else None


def trend(days: list[Day], since: datetime | None, now: datetime) -> tuple[datetime | None, float | None, float]:
    """Projected time of EMPTY percent, the slope (points per day) and the drop over the window."""
    start = now - timedelta(days=TREND_DAYS)
    if since is not None and since > start:
        start = since
    window = [d for d in days if d.at >= start]
    if window:
        # fit from the last day at the top level on: days on a plateau would flatten the line
        top = max(d.mean for d in window)
        last_top = max(i for i, d in enumerate(window) if d.mean >= top - 1)
        window = window[last_top:]
    if len(window) < TREND_MIN_POINTS or window[-1].at - window[0].at < TREND_MIN_SPAN:
        return None, None, 0.0
    xs = [(d.at - window[0].at).total_seconds() / 86400 for d in window]
    ys = [d.mean for d in window]
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None, None, 0.0
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx
    drop = max(ys[: max(1, n // 4)]) - min(ys[-max(1, n // 4):])
    if slope >= -0.05 or drop < TREND_MIN_DROP:
        return None, slope, drop
    # project from the fitted value at the last point, so a single noisy day does not move the date much
    level = my + slope * (xs[-1] - mx)
    days_left = (level - EMPTY) / -slope
    at = window[-1].at + timedelta(days=max(days_left, 0.0))
    if at - now > MAX_HORIZON:
        return None, slope, drop
    return at, slope, drop


def forecast(history: History, group_lifetimes: list[float], now: datetime, binary: bool = False) -> Forecast:
    if binary:
        changes, lifetimes, start = binary_cycles(history)
        approx = False
        slope = None
        trend_at = None
        drop = 0.0
        due = bool(history.low)
    else:
        changes, lifetimes, start, approx = level_cycles(history)
        trend_at, slope, drop = trend(history.days, start, now)
        due = history.level is not None and history.level <= LOW

    candidates: list[tuple[datetime, str, str]] = []
    if trend_at is not None:
        candidates.append((trend_at, TREND, HIGH if drop >= 10 else MEDIUM))
    if start is not None:
        if lifetimes:
            candidates.append((start + timedelta(days=median(lifetimes)), LIFETIME, MEDIUM))
        elif group_lifetimes:
            candidates.append((start + timedelta(days=median(group_lifetimes)), GROUP, LOW_CONFIDENCE))
    # a battery that has outlived the expected lifetime and still looks fine says the estimate was wrong, not that it
    # is empty: drop it (binary sensors without a warning look fine too); a weak level keeps it as overdue
    fine = not history.low if binary else history.level is None or history.level > WEAK
    candidates = [c for c in candidates if c[1] == TREND or c[0] >= now or not fine]

    if due:
        empty_at, method, confidence = now, NOW, HIGH
    elif candidates:
        empty_at, method, confidence = min(candidates)
    else:
        empty_at = method = confidence = None
    return Forecast(
        empty_at=empty_at, method=method, confidence=confidence, cycle_start=start, cycle_start_approx=approx,
        changes=changes, lifetimes_days=[round(x, 1) for x in lifetimes], slope_per_day=slope, due=due,
    )
