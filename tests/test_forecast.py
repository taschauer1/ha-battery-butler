from datetime import UTC, datetime, timedelta

from battery_butler.forecast import (
    GROUP,
    HIGH,
    LIFETIME,
    NOW,
    TREND,
    Day,
    History,
    detect_changes,
    forecast,
    level_cycles,
    merge_changes,
)

T0 = datetime(2024, 10, 1, tzinfo=UTC)


def days(values: list[float], start: datetime = T0) -> list[Day]:
    return [Day(start + timedelta(days=i), v, v, v) for i, v in enumerate(values)]


def coin_cell(plateau: int, fall: int, start: datetime = T0) -> list[float]:
    """A BLU H&T: 100 % for `plateau` days, then down to 0 in `fall` days."""
    return [100.0] * plateau + [100.0 - 100.0 * (i + 1) / fall for i in range(fall)]


def test_change_found_on_rise():
    d = days(coin_cell(400, 30) + [100.0] * 50)
    assert detect_changes(d) == [T0 + timedelta(days=430)]


def test_noise_is_no_change():
    d = days([100, 99, 82, 99, 97, 100, 100])
    assert detect_changes(d) == []


def test_single_zero_readings_are_no_change():
    # Shelly BLU Button: now and then one report of 0 %, the day mean drops, the next day is back at 90
    d = [Day(T0 + timedelta(days=i), m, lo, hi) for i, (m, lo, hi) in enumerate(
        [(90, 89, 91), (87, 0, 100), (56, 0, 89), (89, 89, 89), (93, 7, 100), (92, 90, 93)])]
    assert detect_changes(d) == []


def test_coin_cell_drops_at_once_and_waits():
    # BLU H&T as seen: 100 % for two years, 8 % from one day to the next, sits at 6 % until the battery is changed
    values = [100.0] * 760 + [8.0] * 30 + [60.0, 100.0] + [100.0] * 20
    d = days(values)
    changes, lifetimes, start, _ = level_cycles(History(days=d))
    assert changes == [T0 + timedelta(days=790)]
    assert lifetimes == [760.0]
    f = forecast(History(days=d, level=100.0), [], d[-1].at)
    assert f.method == LIFETIME and f.empty_at == T0 + timedelta(days=790 + 760)


def test_rise_to_low_level_is_no_change():
    # a sensor that comes back from 0 to 40 % (cold, contact) is not a fresh battery
    assert detect_changes(days([10, 5, 0, 45, 40])) == []


def test_recorded_change_replaces_found_one():
    found = [T0 + timedelta(days=10)]
    recorded = [T0 + timedelta(days=11)]
    assert merge_changes(found, recorded) == recorded
    assert merge_changes(found, [T0 + timedelta(days=30)]) == [T0 + timedelta(days=10), T0 + timedelta(days=30)]


def test_first_cycle_counts_when_it_starts_fresh():
    d = days(coin_cell(700, 30) + [100.0] * 20)
    changes, lifetimes, start, approx = level_cycles(History(days=d))
    assert changes == [T0 + timedelta(days=730)]
    # until the first day at 20 % or below, not until the change
    assert lifetimes == [723.0]
    assert start == T0 + timedelta(days=730)
    assert not approx


def test_unknown_start_when_first_value_is_not_fresh():
    d = days([70.0] * 30)
    _, lifetimes, start, _ = level_cycles(History(days=d))
    assert lifetimes == [] and start is None


def test_plateau_without_history_has_no_forecast():
    d = days([100.0] * 60, start=datetime(2026, 10, 1, tzinfo=UTC))
    now = d[-1].at
    # starts fresh, so the cycle start is known, but nothing is known about the lifetime
    f = forecast(History(days=d, level=100.0), [], now)
    assert f.empty_at is None and f.method is None
    assert f.cycle_start_approx


def test_plateau_uses_lifetime_of_the_group():
    d = days([100.0] * 60, start=datetime(2026, 10, 1, tzinfo=UTC))
    f = forecast(History(days=d, level=100.0), [700.0, 760.0], d[-1].at)
    assert f.method == GROUP
    assert f.empty_at == datetime(2026, 10, 1, tzinfo=UTC) + timedelta(days=730)


def test_own_lifetime_before_group():
    d = days(coin_cell(500, 20) + [100.0] * 100)
    now = d[-1].at
    f = forecast(History(days=d, level=100.0), [100.0], now)
    assert f.method == LIFETIME
    assert f.empty_at == T0 + timedelta(days=520) + timedelta(days=515)


def test_falling_level_projects_to_empty():
    # 100 for a year, then about 2 points a day
    values = [100.0] * 365 + [100.0 - 2 * i for i in range(1, 21)]
    d = days(values)
    now = d[-1].at
    f = forecast(History(days=d, level=values[-1]), [], now)
    assert f.method == TREND
    assert f.confidence == HIGH
    # 60 % now, 2 points a day, empty at 5 %: about 27 days
    assert abs((f.empty_at - now).days - 27) <= 3


def test_trend_beats_a_later_lifetime():
    values = [100.0] * 365 + [100.0 - 2 * i for i in range(1, 21)]
    d = days(values)
    f = forecast(History(days=d, level=values[-1]), [2000.0], d[-1].at)
    assert f.method == TREND


def test_low_level_is_due_now():
    d = days([100.0] * 30 + [8.0])
    now = d[-1].at + timedelta(hours=5)
    f = forecast(History(days=d, level=6.0), [], now)
    assert f.due and f.method == NOW and f.empty_at == now


def test_slow_drift_is_no_trend():
    # contacts lose about 1 point a month: no projection from 45 days, lifetime unknown
    values = [100.0 - i / 30 for i in range(300)]
    f = forecast(History(days=days(values), level=values[-1]), [], days(values)[-1].at)
    assert f.method is None


def test_binary_lifetime_between_change_and_warning():
    t = datetime(2026, 1, 1, tzinfo=UTC)
    h = History(
        cleared=[t, t + timedelta(days=400)],
        warnings=[t + timedelta(days=390)],
        low=False,
    )
    f = forecast(h, [], t + timedelta(days=420), binary=True)
    assert f.lifetimes_days == [390.0]
    assert f.method == LIFETIME
    assert f.empty_at == t + timedelta(days=400 + 390)


def test_binary_warning_is_due():
    t = datetime(2026, 1, 1, tzinfo=UTC)
    f = forecast(History(low=True), [], t, binary=True)
    assert f.due and f.method == NOW


def test_binary_without_change_has_no_forecast():
    t = datetime(2026, 1, 1, tzinfo=UTC)
    f = forecast(History(low=False), [300.0], t, binary=True)
    assert f.empty_at is None


def test_outlived_lifetime_with_good_level_is_no_forecast():
    # a sibling's battery lasted 600 days; this one is 795 days old and still at 100 %
    d = days([100.0] * 795)
    f = forecast(History(days=d, level=100.0), [600.0], d[-1].at)
    assert f.empty_at is None


def test_outlived_lifetime_with_weak_level_is_overdue():
    d = days([100.0] * 790 + [25.0] * 5)
    f = forecast(History(days=d, level=25.0), [600.0], d[-1].at)
    assert f.method == GROUP and f.empty_at < d[-1].at
