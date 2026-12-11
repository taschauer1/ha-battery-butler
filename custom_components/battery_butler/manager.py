"""Finds the battery entities, keeps what is known about them and computes the forecasts.

Tracked are the entities with the configured label (Home Assistant's "battery" label by default), on the entity or on
its device: sensors in percent and binary "battery low" sensors. Devices whose battery is rechargeable are left out.

Levels come from the long-term statistics (daily mean, min and max, kept by Home Assistant without a time limit), so
changes from years ago count. Binary sensors have no statistics: their warnings are taken from the recorded history
on the first start (as far back as the recorder keeps it) and recorded live afterwards. Changes recorded by hand
(action battery_butler.battery_replaced) and the binary events are stored in /config/.storage.

The forecasts are computed on start, every few hours, shortly after a level changed and after a change was recorded.
Once a week the shopping list goes out as a push message and into the integration's to-do list.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .batteries import RECHARGEABLE, UNKNOWN, Battery, Need, configured, group_key, shopping, suggest, summary
from .const import (
    CONF_DEVICES,
    CONF_HORIZON,
    CONF_LABEL,
    CONF_NOTIFY,
    CONF_TIME,
    CONF_WEEKDAY,
    DEFAULT_HORIZON,
    DEFAULT_LABEL,
    DEFAULT_TIME,
    DEFAULT_WEEKDAY,
    SIGNAL_UPDATED,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .forecast import Day, Forecast, History, forecast

_LOGGER = logging.getLogger(__name__)

SAVE_DELAY = 10  # seconds
REFRESH = timedelta(hours=6)
SETTLE = 60  # seconds after a level change
DONE_KEEP = timedelta(days=30)  # completed to-do items stay this long; a type bought within this is not added again


@dataclass(frozen=True)
class Tracked:
    key: str  # device id, or "entity:<entity id>" for entities without a device
    entity_id: str
    device_id: str | None
    name: str
    binary: bool
    battery: Battery
    group: str


@dataclass(frozen=True)
class Status:
    tracked: Tracked
    level: float | None
    low: bool | None
    forecast: Forecast

    @property
    def last_change(self) -> datetime | None:
        return self.forecast.changes[-1] if self.forecast.changes else None


def _name(device: dr.DeviceEntry | None, state: State | None, entity_id: str) -> str:
    if device is not None:
        return device.name_by_user or device.name or entity_id
    name = state.attributes.get("friendly_name", entity_id) if state else entity_id
    for suffix in (" Batterie", " Battery", " battery"):
        name = name.removesuffix(suffix)
    return name


class BatteryManager:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}.{entry.entry_id}")
        self.tracked: dict[str, Tracked] = {}
        self.statuses: dict[str, Status] = {}
        self.changes: dict[str, list[datetime]] = {}  # recorded by hand, by key
        self.warnings: dict[str, list[datetime]] = {}  # binary, by entity id
        self.cleared: dict[str, list[datetime]] = {}
        self.processed_until: datetime | None = None
        self.todo: list[dict[str, Any]] = []
        self.last_sent: datetime | None = None
        self._days: dict[str, list[Day]] = {}
        self._unsubs: list[CALLBACK_TYPE] = []
        self._pending: CALLBACK_TYPE | None = None

    # settings ---------------------------------------------------------------------------------------------------

    def setting(self, key: str, default: Any) -> Any:
        return self.entry.options.get(key, self.entry.data.get(key, default))

    @property
    def horizon(self) -> timedelta:
        return timedelta(days=int(self.setting(CONF_HORIZON, DEFAULT_HORIZON)))

    # discovery --------------------------------------------------------------------------------------------------

    def discover_all(self) -> dict[str, Tracked]:
        """Like discover(), including the devices left out as rechargeable (for the options)."""
        return self.discover(include_rechargeable=True)

    def discover(self, include_rechargeable: bool = False) -> dict[str, Tracked]:
        """Entities with the label (on the entity or its device) that report a battery level or a low battery."""
        label = self.setting(CONF_LABEL, DEFAULT_LABEL)
        entities = er.async_get(self.hass)
        devices = dr.async_get(self.hass)
        options: dict[str, dict] = self.setting(CONF_DEVICES, {}) or {}
        found: dict[str, Tracked] = {}
        for entry in list(entities.entities.values()):
            if entry.disabled_by is not None or entry.domain not in ("sensor", "binary_sensor"):
                continue
            device = devices.async_get(entry.device_id) if entry.device_id else None
            if label not in entry.labels and not (device and label in device.labels):
                continue
            state = self.hass.states.get(entry.entity_id)
            device_class = entry.device_class or entry.original_device_class
            if device_class != "battery":
                continue
            binary = entry.domain == "binary_sensor"
            if not binary and state is not None and state.attributes.get("unit_of_measurement") != PERCENTAGE:
                continue
            key = entry.device_id or f"entity:{entry.entity_id}"
            if key in found:  # one battery per device; a level wins over a warning
                if found[key].binary and not binary:
                    del found[key]
                else:
                    continue
            name = _name(device, state, entry.entity_id)
            manufacturer = device.manufacturer if device else None
            model = device.model if device else None
            battery = configured(options, key, suggest(entry.platform, manufacturer, model, name))
            if battery.type == RECHARGEABLE and not include_rechargeable:
                continue
            found[key] = Tracked(
                key=key, entity_id=entry.entity_id, device_id=entry.device_id, name=name, binary=binary,
                battery=battery, group=group_key(battery, manufacturer, model, name),
            )
        return found

    # lifecycle --------------------------------------------------------------------------------------------------

    async def async_load(self) -> None:
        data = await self.store.async_load() or {}
        parse = datetime.fromisoformat
        self.changes = {k: [parse(x) for x in v] for k, v in data.get("changes", {}).items()}
        self.warnings = {k: [parse(x) for x in v] for k, v in data.get("warnings", {}).items()}
        self.cleared = {k: [parse(x) for x in v] for k, v in data.get("cleared", {}).items()}
        self.processed_until = parse(data["processed_until"]) if data.get("processed_until") else None
        self.todo = data.get("todo", [])
        self.last_sent = parse(data["last_sent"]) if data.get("last_sent") else None
        self.tracked = self.discover()

    @callback
    def start(self) -> None:
        """Listen for changes and the schedule; history and statistics are read in the background, so Home Assistant
        does not wait for them on start. Until then the forecasts only know the current levels."""
        self._compute()
        self.entry.async_create_background_task(self.hass, self._async_initial(), "battery_butler initial load")
        self._unsubs.append(
            async_track_state_change_event(
                self.hass, [t.entity_id for t in self.tracked.values()], self._on_change
            )
        )
        self._unsubs.append(async_track_time_interval(self.hass, self._on_interval, REFRESH))
        at = time.fromisoformat(str(self.setting(CONF_TIME, DEFAULT_TIME)))
        self._unsubs.append(
            async_track_time_change(self.hass, self._on_weekly, hour=at.hour, minute=at.minute, second=0)
        )

    async def _async_initial(self) -> None:
        try:
            await self._async_backfill_binary()
        except Exception:  # the history is a bonus
            _LOGGER.exception("Reading the recorded history of the battery warnings failed")
        await self.async_refresh()

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._pending:
            self._pending()
            self._pending = None

    # data -------------------------------------------------------------------------------------------------------

    async def _async_statistics(self) -> dict[str, list[Day]]:
        if "recorder" not in self.hass.config.components:
            return {}
        from homeassistant.components.recorder import get_instance  # noqa: PLC0415
        from homeassistant.components.recorder.statistics import statistics_during_period  # noqa: PLC0415

        ids = {t.entity_id for t in self.tracked.values() if not t.binary}
        if not ids:
            return {}
        start = datetime(2000, 1, 1, tzinfo=dt_util.UTC)
        rows = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period, self.hass, start, None, ids, "day", None, {"mean", "min", "max"}
        )
        result: dict[str, list[Day]] = {}
        for entity_id, items in rows.items():
            result[entity_id] = [
                Day(dt_util.utc_from_timestamp(r["start"]), float(r["mean"]), float(r["min"]), float(r["max"]))
                for r in items
                if r.get("mean") is not None and r.get("min") is not None and r.get("max") is not None
            ]
        return result

    async def _async_backfill_binary(self) -> None:
        binaries = [t.entity_id for t in self.tracked.values() if t.binary]
        if not binaries or "recorder" not in self.hass.config.components:
            return
        from homeassistant.components.recorder import get_instance, history  # noqa: PLC0415

        recorder = get_instance(self.hass)
        now = dt_util.utcnow()
        earliest = now - timedelta(days=recorder.keep_days)
        start = max(self.processed_until, earliest) if self.processed_until else earliest
        states = await recorder.async_add_executor_job(
            lambda: history.get_significant_states(
                self.hass, start, now, binaries, include_start_time_state=True, significant_changes_only=False,
            )
        )
        for entity_id, items in states.items():
            last: str | None = None
            for s in items:
                if not isinstance(s, State) or s.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                    continue
                if last is not None and s.state != last and s.last_changed > start:
                    self._record_binary(entity_id, s.state, s.last_changed)
                last = s.state
        self.processed_until = now
        self._save()

    @callback
    def _record_binary(self, entity_id: str, state: str, at: datetime) -> None:
        target = self.warnings if state == STATE_ON else self.cleared
        items = target.setdefault(entity_id, [])
        if at not in items:
            items.append(at)
            items.sort()

    # forecasts --------------------------------------------------------------------------------------------------

    async def async_refresh(self) -> None:
        try:
            self._days = await self._async_statistics()
        except Exception:
            _LOGGER.exception("Reading the long-term statistics failed")
        self._compute()

    @callback
    def _history(self, t: Tracked) -> History:
        state = self.hass.states.get(t.entity_id)
        value = state.state if state else None
        level = None
        low = None
        if t.binary:
            low = value == STATE_ON if value not in (None, STATE_UNAVAILABLE, STATE_UNKNOWN) else None
        else:
            try:
                level = float(value) if value not in (None, STATE_UNAVAILABLE, STATE_UNKNOWN) else None
            except ValueError:
                level = None
        return History(
            days=self._days.get(t.entity_id, []),
            changes=self.changes.get(t.key, []),
            warnings=self.warnings.get(t.entity_id, []),
            cleared=self.cleared.get(t.entity_id, []),
            level=level,
            low=low,
        )

    @callback
    def _compute(self) -> None:
        now = dt_util.utcnow()
        histories = {k: self._history(t) for k, t in self.tracked.items()}
        own = {k: forecast(histories[k], [], now, binary=t.binary) for k, t in self.tracked.items()}
        groups: dict[str, list[float]] = defaultdict(list)
        for k, t in self.tracked.items():
            if t.battery.type != UNKNOWN:
                groups[t.group].extend(own[k].lifetimes_days)
        statuses = {}
        for k, t in self.tracked.items():
            others = [] if own[k].lifetimes_days else groups.get(t.group, [])
            f = forecast(histories[k], others, now, binary=t.binary) if others else own[k]
            statuses[k] = Status(t, histories[k].level, histories[k].low, f)
        self.statuses = statuses
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    def ordered(self) -> list[Status]:
        far = dt_util.utcnow() + timedelta(days=100 * 365)
        return sorted(
            self.statuses.values(),
            key=lambda s: (not s.forecast.due, s.forecast.empty_at or far, s.tracked.name.lower()),
        )

    def shopping(self) -> tuple[dict[str, int], list[Need]]:
        needs = [
            Need(s.tracked.name, s.tracked.battery, s.forecast.empty_at, s.forecast.due) for s in self.statuses.values()
        ]
        counts, selected = shopping(needs, dt_util.utcnow() + self.horizon)
        return dict(counts), selected

    # events -----------------------------------------------------------------------------------------------------

    @callback
    def _on_change(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        old = event.data["old_state"]
        entity_id = event.data["entity_id"]
        tracked = next((t for t in self.tracked.values() if t.entity_id == entity_id), None)
        if tracked is None or new is None:
            return
        if tracked.binary and new.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            previous = old.state if old else None
            if previous not in (None, STATE_UNAVAILABLE, STATE_UNKNOWN) and previous != new.state:
                self._record_binary(entity_id, new.state, new.last_changed)
            self.processed_until = dt_util.utcnow()
            self._save()
        if self._pending:
            self._pending()
        self._pending = async_call_later(self.hass, SETTLE, self._on_settled)

    async def _on_settled(self, _now: datetime) -> None:
        self._pending = None
        await self.async_refresh()

    async def _on_interval(self, _now: datetime) -> None:
        await self.async_refresh()

    async def _on_weekly(self, now: datetime) -> None:
        if str(dt_util.as_local(now).weekday()) != str(self.setting(CONF_WEEKDAY, DEFAULT_WEEKDAY)):
            return
        await self.async_refresh()
        await self.async_send()

    # actions ----------------------------------------------------------------------------------------------------

    async def async_record_change(self, key: str, at: datetime | None = None) -> None:
        if key not in self.tracked:
            raise KeyError(key)
        self.changes.setdefault(key, []).append(at or dt_util.utcnow())
        self.changes[key].sort()
        self._save()
        await self.async_refresh()

    async def async_send(self) -> dict[str, int]:
        """Push message and to-do list with the batteries for the next weeks. Nothing is sent if nothing is due."""
        counts, selected = self.shopping()
        self.update_todo(counts, selected)
        if selected:
            await self._async_notify(counts, selected)
        self.last_sent = dt_util.utcnow()
        self._save()
        return counts

    def describe(self, need: Need) -> str:
        if need.due:
            when = "jetzt"
        elif need.empty_at:
            when = "ca. " + dt_util.as_local(need.empty_at).strftime("%d.%m.")
        else:
            when = ""
        kind = need.battery.type if need.battery.type != UNKNOWN else "Typ unbekannt"
        return f"{need.name} ({kind}{f', {when}' if when else ''})"

    async def _async_notify(self, counts: dict[str, int], selected: list[Need]) -> None:
        service = str(self.setting(CONF_NOTIFY, "") or "").strip()
        if not service:
            return
        domain, _, name = service.partition(".")
        if not name:
            domain, name = "notify", domain
        weeks = round(self.horizon.days / 7)
        head = f"{summary(counts)} für die nächsten {weeks} Wochen" if counts else f"Fällig in den nächsten {weeks} Wochen"
        message = head + ":\n" + "\n".join(f"• {self.describe(n)}" for n in selected)
        try:
            await self.hass.services.async_call(
                domain, name, {"title": "Batterien kaufen", "message": message}, blocking=True
            )
        except Exception:
            _LOGGER.exception("Sending the shopping list with %s failed", service)

    @callback
    def update_todo(self, counts: dict[str, int], selected: list[Need]) -> None:
        """One open item per battery type. Open items of types no longer needed go; completed items stay for a while
        and keep a type from being added again while what was bought still covers it."""
        now = dt_util.utcnow()
        items = [
            i for i in self.todo
            if i["status"] == "needs_action" or now - datetime.fromisoformat(i["completed"]) < DONE_KEEP
        ]
        items = [i for i in items if i["status"] != "needs_action" or i["type"] in counts or not i.get("auto", True)]
        for kind, count in counts.items():
            devices = ", ".join(self.describe(n) for n in selected if n.battery.type == kind)
            bought = sum(i["count"] for i in items if i["type"] == kind and i["status"] == "completed")
            open_item = next((i for i in items if i["type"] == kind and i["status"] == "needs_action"), None)
            if open_item is None and bought >= count:
                continue
            summary_text = f"{kind} ({count}×)"
            if open_item is None:
                items.append({
                    "uid": f"{kind}-{int(now.timestamp())}", "type": kind, "count": count, "summary": summary_text,
                    "description": devices, "status": "needs_action", "completed": None, "auto": True,
                })
            else:
                open_item.update(count=count, summary=summary_text, description=devices)
        self.todo = items
        self._save()
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)

    # storage ----------------------------------------------------------------------------------------------------

    @callback
    def _save(self) -> None:
        self.store.async_delay_save(self._data, SAVE_DELAY)

    @callback
    def save(self) -> None:
        self._save()

    @callback
    def _data(self) -> dict[str, Any]:
        iso = lambda xs: [x.isoformat() for x in xs]  # noqa: E731
        return {
            "changes": {k: iso(v) for k, v in self.changes.items()},
            "warnings": {k: iso(v) for k, v in self.warnings.items()},
            "cleared": {k: iso(v) for k, v in self.cleared.items()},
            "processed_until": self.processed_until.isoformat() if self.processed_until else None,
            "todo": self.todo,
            "last_sent": self.last_sent.isoformat() if self.last_sent else None,
        }
