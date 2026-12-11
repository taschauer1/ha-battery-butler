# Battery butler for Home Assistant

Custom integration that forecasts when the batteries in your devices run out, and tells you once a week which
batteries to buy. It reads the battery entities Home Assistant already has; it does not talk to any device.

## How it works

Tracked are the battery entities with a label (Home Assistant's own **battery** label by default), on the entity or
on its device: sensors in percent and binary "battery low" sensors. Rechargeable devices (phones, robot vacuums,
devices with a built-in battery) are left out: they are charged, not changed.

For every device the butler combines two hints and uses the earlier one:

- **Trend:** how fast the level falls in the current battery cycle, projected to 5 %. The line is fitted from the
  last day at the top level on, so a long plateau does not hide a drop.
- **Lifetime:** how long batteries lasted in this device before, counted from the last change to the first day at
  20 % or below. Without an own lifetime, devices of the same group count (same battery type and model; generic
  devices such as "BTHome sensor" also by the kind of device in their name).

Many coin cell devices (Shelly BLU, for example) report 100 % for two years and then 8 % from one day to the next.
For them the trend says nothing until it is too late; the lifetime of earlier batteries does.

**Battery changes** are found in the long-term statistics (a rise of at least 25 points from a level of 60 % or
less, on daily means, so single bad readings do not count) or recorded with the action `battery_butler.battery_replaced`.
Devices that only report "battery low" learn their lifetime from a change to the next warning; their warnings are
taken from the recorded history on the first start and recorded live afterwards.

**History:** levels come from Home Assistant's long-term statistics, which are kept without a time limit, so
changes from years ago count. Changes recorded by hand, the warnings of binary sensors and the to-do list are stored
in `/config/.storage/battery_butler.<entry id>`.

## Entities

| Entity | Content |
|---|---|
| *Device* `Battery empty at` | On every tracked device (timestamp). Attributes: `typ`, `anzahl`, `typ_vorgeschlagen`, `stand`, `schwach`, `faellig`, `methode` (`trend`, `lifetime`, `group`, `now`), `sicherheit` (`hoch`, `mittel`, `niedrig`), `gewechselt`, `wechsel`, `laufzeiten_tage`, `zyklus_seit`. |
| `sensor.akku_butler_naechste` | The next battery to run out (timestamp); `geraet`, `faellig`, and `geraete`: all devices sorted by the forecast (for a dashboard card). |
| `sensor.akku_butler_einkauf` | Batteries needed within the horizon; `batterien` (per type), `text`, `geraete`, `typ_unbekannt`, `zuletzt_gesendet`. |
| `sensor.akku_butler_ohne_prognose` | Devices without a forecast; `namen`. |
| `todo.akku_butler_batterien` | One item per battery type to buy. Tick an item off when bought: that type is not added again for 30 days unless more is needed. Items renamed or added by hand are left alone. |

Entity ids and attribute names are German and fixed, so automations do not depend on the language of Home Assistant.
Entity names are translated (English, German).

**Weekly:** on the configured weekday and time the to-do list is updated and, if anything is due within the horizon
(28 days by default), a push message goes out through the configured notify action. The action
`battery_butler.send_shopping_list` does the same at any time.

## Battery types

Types are suggested from the device model (Shelly BLU, Shelly Plus Smoke, Shelly Flood Gen4, Homematic IP
thermostats and wall thermostats, Medisana BU 570, SwitchBot Meter Pro) and, for generic BTHome devices, from their name. Anything else is *unknown*: it is
forecast, but not counted on the shopping list. Set the type and count of a device in *Settings > Devices & services
> Battery butler > Configure > Battery of a device*; "rechargeable" leaves a device out.

## Installation

Marketplace (formerly HACS): add `https://github.com/taschauer1/ha-battery-butler` as a custom repository of type
*Integration*, install *Battery butler*, restart Home Assistant. Manual: copy `custom_components/battery_butler` to
`/config/custom_components/` and restart.

Requires Home Assistant 2026.3 or later.

Then *Settings > Devices & services > Add integration > Battery butler*: label, notify action (for example
`notify.mobile_app_my_phone`, empty for no push message), weekday and time, and how many days ahead the shopping
list looks. A newly labelled device is picked up within a minute.

## Development

```
uvx --python 3.14 --with homeassistant==2026.11.3 --with pytest==9.2.0 --with tzdata pytest -q tests
```

The forecast (`forecast.py`) and the battery rules (`batteries.py`) have no Home Assistant imports and are tested on
curves modelled on real devices.
