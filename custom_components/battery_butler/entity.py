"""Common base: the summary entities belong to one service device "Akku-Butler"; the forecast of a device is added
to that device itself (next to its battery entity). All are updated through the manager's signal."""

from __future__ import annotations

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, SIGNAL_UPDATED
from .manager import BatteryManager


def butler_device(manager: BatteryManager) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, manager.entry.entry_id)},
        name="Akku-Butler",
        entry_type=DeviceEntryType.SERVICE,
    )


class ButlerEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, manager: BatteryManager, key: str, device: dr.DeviceEntry | None = None) -> None:
        self.manager = manager
        self._attr_unique_id = f"{manager.entry.entry_id}_{key}"
        if device is not None:
            # an entity on another integration's device: device_entry, not a device_info with its identifiers
            self.device_entry = device
            self._attr_device_info = None
        else:
            self._attr_device_info = butler_device(manager)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_UPDATED, self.async_write_ha_state))


def linked_device(manager: BatteryManager, device_id: str | None) -> dr.DeviceEntry | None:
    if device_id is None:
        return None
    return dr.async_get(manager.hass).async_get(device_id)
