"""Setup and options.

Setup asks for the label of the battery entities, the notify action for the weekly push message (optional), the
weekday and time, and how many days ahead the shopping list looks. The options have the same settings plus the
battery of each device: type and count (the suggestions from batteries.py are used until a device is set here;
"Akku (wird geladen)" leaves a device out).
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    LabelSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TimeSelector,
)

from .batteries import RECHARGEABLE, TYPES, UNKNOWN
from .const import (
    CONF_COUNT,
    CONF_DEVICE,
    CONF_DEVICES,
    CONF_HORIZON,
    CONF_LABEL,
    CONF_NOTIFY,
    CONF_TIME,
    CONF_TYPE,
    CONF_WEEKDAY,
    DEFAULT_HORIZON,
    DEFAULT_LABEL,
    DEFAULT_TIME,
    DEFAULT_WEEKDAY,
    DOMAIN,
    WEEKDAYS,
)

# battery types are shown as they are (translation keys must be lower case); only these get a hint
TYPE_LABELS = {
    "AA": "AA (Mignon)", "AAA": "AAA (Micro)", "C": "C (Baby)", "D": "D (Mono)",
    UNKNOWN: "Unbekannt / unknown", RECHARGEABLE: "Akku, weglassen / rechargeable, leave out",
}


def _settings_schema(values: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_LABEL, default=values.get(CONF_LABEL, DEFAULT_LABEL)): LabelSelector(),
            vol.Optional(CONF_NOTIFY, description={"suggested_value": values.get(CONF_NOTIFY, "")}): TextSelector(),
            vol.Required(CONF_WEEKDAY, default=str(values.get(CONF_WEEKDAY, DEFAULT_WEEKDAY))): SelectSelector(
                SelectSelectorConfig(options=WEEKDAYS, translation_key="weekday", mode=SelectSelectorMode.DROPDOWN)
            ),
            vol.Required(CONF_TIME, default=values.get(CONF_TIME, DEFAULT_TIME)): TimeSelector(),
            vol.Required(CONF_HORIZON, default=values.get(CONF_HORIZON, DEFAULT_HORIZON)): NumberSelector(
                NumberSelectorConfig(min=7, max=120, step=1, mode=NumberSelectorMode.BOX, unit_of_measurement="d")
            ),
        }
    )


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    result = dict(user_input)
    result[CONF_HORIZON] = int(result[CONF_HORIZON])
    result[CONF_NOTIFY] = str(result.get(CONF_NOTIFY) or "").strip()
    return result


class BatteryButlerConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return BatteryButlerOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="Akku-Butler", data=_clean(user_input))
        return self.async_show_form(step_id="user", data_schema=_settings_schema({}))


class BatteryButlerOptionsFlow(OptionsFlow):
    def __init__(self) -> None:
        self._device: str | None = None

    def _values(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["settings", "device"])

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={**self.config_entry.options, **_clean(user_input)})
        return self.async_show_form(step_id="settings", data_schema=_settings_schema(self._values()))

    async def async_step_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        manager = self.config_entry.runtime_data
        if user_input is not None:
            self._device = user_input[CONF_DEVICE]
            return await self.async_step_battery()
        # all devices with the label, including the ones left out as rechargeable, so they can be brought back
        options = [
            SelectOptionDict(value=t.key, label=f"{t.name} ({t.battery.type}{'' if t.battery.suggested else ' ✓'})")
            for t in sorted(manager.discover_all().values(), key=lambda t: t.name.lower())
        ]
        return self.async_show_form(
            step_id="device",
            data_schema=vol.Schema(
                {vol.Required(CONF_DEVICE): SelectSelector(SelectSelectorConfig(options=options))}
            ),
        )

    async def async_step_battery(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        manager = self.config_entry.runtime_data
        devices: dict[str, dict] = dict(self._values().get(CONF_DEVICES, {}) or {})
        tracked = manager.discover_all()[self._device]
        if user_input is not None:
            devices[self._device] = {CONF_TYPE: user_input[CONF_TYPE], CONF_COUNT: int(user_input[CONF_COUNT])}
            return self.async_create_entry(data={**self.config_entry.options, CONF_DEVICES: devices})
        types = [SelectOptionDict(value=t, label=TYPE_LABELS.get(t, t)) for t in [*TYPES, UNKNOWN, RECHARGEABLE]]
        return self.async_show_form(
            step_id="battery",
            description_placeholders={"device": tracked.name},
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TYPE, default=tracked.battery.type): SelectSelector(
                        SelectSelectorConfig(
                            options=types, custom_value=True, mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Required(CONF_COUNT, default=max(tracked.battery.count, 1)): NumberSelector(
                        NumberSelectorConfig(min=1, max=12, step=1, mode=NumberSelectorMode.BOX)
                    ),
                }
            ),
        )
