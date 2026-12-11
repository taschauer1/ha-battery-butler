"""Sensors.

- Per device "Batterie leer am" (timestamp; on the device itself, or on the Akku-Butler device for entities without a
  device). Attributes: battery type and count, level, method and confidence of the forecast, last change, lifetimes.
- sensor.akku_butler_naechste: the next battery to run out (timestamp); attribute "geraete" is the whole list,
  sorted by the forecast, for the dashboard card.
- sensor.akku_butler_einkauf: batteries needed within the horizon (count); attributes per type and the text.
- sensor.akku_butler_ohne_prognose: devices without a forecast (count); attribute with their names.

Entity ids and attribute names are German and fixed, so automations do not depend on the language of Home Assistant.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import BatteryButlerConfigEntry
from .batteries import UNKNOWN, summary
from .entity import ButlerEntity, linked_device
from .manager import BatteryManager, Status, Tracked


def _iso(at: datetime | None) -> str | None:
    return dt_util.as_local(at).isoformat() if at else None


def _row(s: Status) -> dict[str, Any]:
    f = s.forecast
    return {
        "name": s.tracked.name,
        "entity_id": s.tracked.entity_id,
        "device_id": s.tracked.device_id,
        "typ": s.tracked.battery.type,
        "anzahl": s.tracked.battery.count,
        "typ_vorgeschlagen": s.tracked.battery.suggested,
        "stand": s.level,
        "schwach": s.low,
        "warnung": s.tracked.binary,
        "faellig": f.due,
        "leer_am": _iso(f.empty_at),
        "methode": f.method,
        "sicherheit": f.confidence,
        "gewechselt": _iso(s.last_change),
        "laufzeiten_tage": f.lifetimes_days,
    }


async def async_setup_entry(
    hass: HomeAssistant, entry: BatteryButlerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    m = entry.runtime_data
    entities: list[SensorEntity] = [NextSensor(m), ShoppingSensor(m), WithoutForecastSensor(m)]
    entities += [DeviceForecastSensor(m, t) for t in m.tracked.values()]
    async_add_entities(entities)


class DeviceForecastSensor(ButlerEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:battery-clock-outline"
    _unrecorded_attributes = frozenset({"laufzeiten_tage", "wechsel"})

    def __init__(self, manager: BatteryManager, tracked: Tracked) -> None:
        device = linked_device(manager, tracked.device_id)
        super().__init__(manager, f"empty_{tracked.key}", device)
        self.key = tracked.key
        if device is None:
            self._attr_name = f"{tracked.name} Batterie leer am"
            self._attr_has_entity_name = True
        else:
            self._attr_translation_key = "empty_at"

    @property
    def _status(self) -> Status | None:
        return self.manager.statuses.get(self.key)

    @property
    def available(self) -> bool:
        return self._status is not None

    @property
    def native_value(self) -> datetime | None:
        s = self._status
        return s.forecast.empty_at if s else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        s = self._status
        if s is None:
            return {}
        row = _row(s)
        row.pop("name")
        row["wechsel"] = [_iso(x) for x in s.forecast.changes]
        row["zyklus_seit"] = _iso(s.forecast.cycle_start)
        row["zyklus_geschaetzt"] = s.forecast.cycle_start_approx
        return row


class NextSensor(ButlerEntity, SensorEntity):
    _attr_translation_key = "next"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:battery-alert-variant-outline"
    _unrecorded_attributes = frozenset({"geraete"})

    def __init__(self, manager: BatteryManager) -> None:
        super().__init__(manager, "next")
        self.entity_id = "sensor.akku_butler_naechste"

    @property
    def native_value(self) -> datetime | None:
        ordered = [s for s in self.manager.ordered() if s.forecast.empty_at]
        return ordered[0].forecast.empty_at if ordered else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        ordered = self.manager.ordered()
        first = next((s for s in ordered if s.forecast.empty_at), None)
        return {
            "geraet": first.tracked.name if first else None,
            "faellig": sum(1 for s in ordered if s.forecast.due),
            "geraete": [_row(s) for s in ordered],
        }


class ShoppingSensor(ButlerEntity, SensorEntity):
    _attr_translation_key = "shopping"
    _attr_icon = "mdi:cart-outline"
    _attr_native_unit_of_measurement = "Stück"

    def __init__(self, manager: BatteryManager) -> None:
        super().__init__(manager, "shopping_count")
        self.entity_id = "sensor.akku_butler_einkauf"

    @property
    def native_value(self) -> int:
        return sum(self.manager.shopping()[0].values())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        counts, selected = self.manager.shopping()
        return {
            "batterien": counts,
            "text": summary(counts) if counts else "",
            "geraete": [self.manager.describe(n) for n in selected],
            "typ_unbekannt": [n.name for n in selected if n.battery.type == UNKNOWN],
            "tage": self.manager.horizon.days,
            "zuletzt_gesendet": _iso(self.manager.last_sent),
        }


class WithoutForecastSensor(ButlerEntity, SensorEntity):
    _attr_translation_key = "without_forecast"
    _attr_icon = "mdi:battery-unknown"

    def __init__(self, manager: BatteryManager) -> None:
        super().__init__(manager, "without_forecast")
        self.entity_id = "sensor.akku_butler_ohne_prognose"

    def _names(self) -> list[str]:
        return [s.tracked.name for s in self.manager.ordered() if s.forecast.empty_at is None]

    @property
    def native_value(self) -> int:
        return len(self._names())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"namen": self._names()}
