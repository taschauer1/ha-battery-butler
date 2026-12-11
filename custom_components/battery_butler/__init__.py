"""Battery butler: when will which battery run out, and what to buy.

Tracks the battery entities with a label ("battery" by default) and forecasts for each device when its battery will
be empty: from the falling level in the long-term statistics and from how long batteries lasted before (battery
changes are found in the statistics or recorded with the action battery_butler.battery_replaced). Devices that only
report "battery low" learn their lifetime from the time between two warnings.

Provides a "Batterie leer am" sensor on every device, summary sensors (next empty battery, batteries to buy, devices
without a forecast), the to-do list todo.akku_butler_batterien, and once a week a push message with the batteries
needed in the coming weeks.
"""

from __future__ import annotations

from datetime import datetime

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SERVICE_REPLACED, SERVICE_SEND
from .manager import BatteryManager

PLATFORMS = [Platform.SENSOR, Platform.TODO]

type BatteryButlerConfigEntry = ConfigEntry[BatteryManager]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

REPLACED_SCHEMA = vol.Schema(
    {
        vol.Exclusive("device_id", "target"): cv.string,
        vol.Exclusive("entity_id", "target"): cv.entity_id,
        vol.Optional("when"): cv.datetime,
    }
)


def _manager(hass: HomeAssistant) -> BatteryManager:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return entries[0].runtime_data


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async def replaced(call: ServiceCall) -> None:
        manager = _manager(hass)
        device_id = call.data.get("device_id")
        entity_id = call.data.get("entity_id")
        key = next(
            (t.key for t in manager.tracked.values() if (device_id and t.device_id == device_id)
             or (entity_id and t.entity_id == entity_id)),
            None,
        )
        if key is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_tracked")
        when: datetime | None = call.data.get("when")
        if when is not None and when.tzinfo is None:
            when = when.replace(tzinfo=dt_util.get_default_time_zone())
        await manager.async_record_change(key, dt_util.as_utc(when) if when else None)

    async def send(call: ServiceCall) -> ServiceResponse:
        counts = await _manager(hass).async_send()
        return {"batterien": counts}

    hass.services.async_register(DOMAIN, SERVICE_REPLACED, replaced, schema=REPLACED_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SEND, send, supports_response=SupportsResponse.OPTIONAL)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BatteryButlerConfigEntry) -> bool:
    manager = BatteryManager(hass, entry)
    await manager.async_load()
    entry.runtime_data = manager
    _remove_stale(hass, entry, manager)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    manager.start()
    entry.async_on_unload(manager.async_stop)
    entry.async_on_unload(entry.add_update_listener(_async_reload))

    # a label added to or removed from a device or entity changes what is tracked: reload then
    async def _check() -> None:
        if set(manager.discover()) != set(manager.tracked):
            hass.config_entries.async_schedule_reload(entry.entry_id)

    debouncer = Debouncer(hass, None, cooldown=30, immediate=False, function=_check)  # type: ignore[arg-type]

    @callback
    def _registry_changed(_event: Event) -> None:
        debouncer.async_schedule_call()

    entry.async_on_unload(hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _registry_changed))
    entry.async_on_unload(hass.bus.async_listen("device_registry_updated", _registry_changed))
    entry.async_on_unload(debouncer.async_shutdown)
    return True


@callback
def _remove_stale(hass: HomeAssistant, entry: ConfigEntry, manager: BatteryManager) -> None:
    """Forecast sensors of devices that are no longer tracked."""
    registry = er.async_get(hass)
    keep = {f"{entry.entry_id}_empty_{key}" for key in manager.tracked}
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if item.unique_id.startswith(f"{entry.entry_id}_empty_") and item.unique_id not in keep:
            registry.async_remove(item.entity_id)


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    # scheduled, not awaited: options changed while a reload is still running would otherwise be lost
    hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BatteryButlerConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
