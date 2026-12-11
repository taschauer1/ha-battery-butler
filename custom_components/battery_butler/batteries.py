"""Battery types, suggestions from the device model and the shopping list. Pure, tested in tests/test_batteries.py.

The suggestions cover the devices found in the author's home (Shelly, Shelly BLU via BTHome, Homematic IP, Medisana,
SwitchBot) plus a few obvious names. Anything else is "unknown" until it is set in the options of the integration.
Rechargeable devices (phones, robots, devices with a built-in battery) are left out entirely: they are charged, not
changed.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

RECHARGEABLE = "rechargeable"
UNKNOWN = "unknown"

TYPES = ["CR2032", "CR2477", "CR2450", "CR2430", "CR1632", "CR123A", "CR2", "AA", "AAA", "9V", "LR44", "C", "D"]

# platforms whose devices are charged
RECHARGEABLE_PLATFORMS = {"mobile_app", "roborock", "hass_agent"}

# (pattern on "manufacturer model", type, count), first match wins
MODEL_RULES: list[tuple[str, str, int]] = [
    (r"awtrix", RECHARGEABLE, 0),
    (r"shelly motion 2|shmos-02", RECHARGEABLE, 0),
    (r"blu h&t|blu ht", "CR2032", 1),
    (r"blu motion", "CR2477", 1),
    (r"blu door|blu window", "CR2032", 1),
    (r"blu button|blu remote", "CR2032", 1),
    (r"plus smoke|snsn-0031z", "CR123A", 1),
    (r"flood gen4|s4sn-0071a", "AA", 4),
    (r"hmip-etrv", "AA", 2),
    (r"hmip-wth", "AAA", 2),
    (r"hmip-sthd", "AAA", 2),
    (r"hmip-swdo|hmip-sci", "AAA", 1),
    (r"bu ?570", "AAA", 4),  # Medisana blood pressure monitor
    (r"meter pro", "AA", 2),  # SwitchBot Meter Pro (CO2)
]

# generic devices ("BTHome sensor") by the name the user gave them
NAME_RULES: list[tuple[str, str, int]] = [
    (r"klimasensor|thermometer|h&t", "CR2032", 1),
    (r"fenster|t(ü|ue)r|door|window", "CR2032", 1),
    (r"taster|button|schalter", "CR2032", 1),
    (r"bewegung|motion", "CR2477", 1),
]


@dataclass(frozen=True)
class Battery:
    type: str
    count: int
    suggested: bool  # from the rules above, not confirmed in the options


def suggest(platform: str | None, manufacturer: str | None, model: str | None, name: str | None) -> Battery:
    if platform in RECHARGEABLE_PLATFORMS:
        return Battery(RECHARGEABLE, 0, True)
    text = f"{manufacturer or ''} {model or ''}".lower()
    for pattern, kind, count in MODEL_RULES:
        if re.search(pattern, text):
            return Battery(kind, count, True)
    if "bthome" in text or not (manufacturer or model):
        for pattern, kind, count in NAME_RULES:
            if re.search(pattern, (name or "").lower()):
                return Battery(kind, count, True)
    return Battery(UNKNOWN, 1, True)


def group_key(battery: Battery, manufacturer: str | None, model: str | None, name: str | None) -> str:
    """Devices whose batteries last about as long: same type and model; generic devices ("BTHome sensor") also by
    the kind of device in their name, so window contacts do not learn from climate sensors."""
    kind = ""
    if "bthome" in f"{manufacturer or ''} {model or ''}".lower() or not (manufacturer or model):
        kind = next((p for p, _, _ in NAME_RULES if re.search(p, (name or "").lower())), "")
    return f"{battery.type}|{(model or '').lower()}|{kind}"


def configured(options: dict[str, dict], key: str, fallback: Battery) -> Battery:
    """The battery set in the options for this device (key = device id), else the suggestion."""
    entry = options.get(key)
    if not entry:
        return fallback
    return Battery(str(entry.get("type") or UNKNOWN), int(entry.get("count") or 1), False)


@dataclass(frozen=True)
class Need:
    name: str
    battery: Battery
    empty_at: datetime | None
    due: bool


def shopping(needs: list[Need], until: datetime) -> tuple[Counter[str], list[Need]]:
    """Batteries for devices that are due now or empty before `until`; devices without a known type are listed but
    not counted."""
    selected = [n for n in needs if n.battery.type != RECHARGEABLE and (n.due or (n.empty_at and n.empty_at <= until))]
    selected.sort(key=lambda n: (not n.due, n.empty_at or until))
    counts: Counter[str] = Counter()
    for n in selected:
        if n.battery.type != UNKNOWN:
            counts[n.battery.type] += max(n.battery.count, 1)
    return counts, selected


def summary(counts: Counter[str]) -> str:
    """'2× AA, 1× CR2032' - sorted by the order of TYPES, other types afterwards."""
    order = {t: i for i, t in enumerate(TYPES)}
    return ", ".join(f"{c}× {t}" for t, c in sorted(counts.items(), key=lambda x: (order.get(x[0], 99), x[0])))
