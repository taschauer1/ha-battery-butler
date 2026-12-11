from datetime import UTC, datetime, timedelta

from battery_butler.batteries import RECHARGEABLE, UNKNOWN, Battery, Need, configured, shopping, suggest, summary

NOW = datetime(2026, 12, 14, 7, tzinfo=UTC)


def test_suggestions_for_known_devices():
    assert suggest("bthome", "Shelly", "BLU H&T", "Klimasensor Arbeitszimmer").type == "CR2032"
    assert suggest("bthome", "Shelly", "BLU Motion", "Bewegungsmelder WC").type == "CR2477"
    assert suggest("shelly", "Shelly", "Shelly Plus Smoke", "Rauchmelder Flur") == Battery("CR123A", 1, True)
    assert suggest("shelly", "Shelly", "Shelly Flood Gen4", "Wassersensor WC") == Battery("AA", 4, True)
    assert suggest("homematicip_local", "eQ-3", "HmIP-eTRV-B-2 R4M", "Heizkörperthermostat") == Battery("AA", 2, True)
    assert suggest("homematicip_local", "eQ-3", "HmIP-WTH-2", "Wandthermostat") == Battery("AAA", 2, True)
    assert suggest("home_health_bp", "Medisana", "BU 570 connect", "Blutdruck") == Battery("AAA", 4, True)
    assert suggest("switchbot", "SwitchBot", "Meter Pro (CO2)", "Luftmesser") == Battery("AA", 2, True)


def test_generic_bthome_by_name():
    assert suggest("bthome", None, "BTHome sensor", "Klimasensor WC").type == "CR2032"
    assert suggest("bthome", None, "BTHome sensor", "Wohnungstür").type == "CR2032"
    assert suggest("bthome", None, "BTHome sensor", "Taster Küche").type == "CR2032"
    assert suggest("bthome", None, "BTHome sensor", "Bewegungsmelder Reserve").type == "CR2477"


def test_rechargeable_and_unknown():
    assert suggest("mobile_app", "Apple", "iPhone18,3", "iPhone").type == RECHARGEABLE
    assert suggest("roborock", "Roborock", "roborock.vacuum.a104", "Saugroboter").type == RECHARGEABLE
    assert suggest("mqtt", "Blueforcer", "AWTRIX 3", "Awtrix").type == RECHARGEABLE
    assert suggest("shelly", "Shelly", "Shelly Motion 2", "Bewegungsmelder").type == RECHARGEABLE
    assert suggest("zha", "Acme", "Gadget", "Irgendwas").type == UNKNOWN


def test_options_win_over_suggestion():
    fallback = Battery("CR2032", 1, True)
    assert configured({"d1": {"type": "CR2450", "count": 2}}, "d1", fallback) == Battery("CR2450", 2, False)
    assert configured({}, "d1", fallback) is fallback


def test_shopping_list():
    needs = [
        Need("Klimasensor WC", Battery("CR2032", 1, True), NOW, True),
        Need("Klimasensor Schlafzimmer", Battery("CR2032", 1, True), NOW + timedelta(days=10), False),
        Need("Thermostat", Battery("AA", 2, True), NOW + timedelta(days=20), False),
        Need("Rauchmelder", Battery("CR123A", 1, True), NOW + timedelta(days=200), False),
        Need("Ohne Prognose", Battery("AAA", 2, True), None, False),
        Need("Blutdruck", Battery(UNKNOWN, 1, True), NOW + timedelta(days=3), False),
        Need("Handy", Battery(RECHARGEABLE, 0, True), None, True),
    ]
    counts, selected = shopping(needs, NOW + timedelta(days=28))
    assert counts == {"CR2032": 2, "AA": 2}
    assert [n.name for n in selected] == ["Klimasensor WC", "Blutdruck", "Klimasensor Schlafzimmer", "Thermostat"]
    assert summary(counts) == "2× CR2032, 2× AA"
