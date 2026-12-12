"""Offline codec cases for malformed inputs, unknown fields, and idempotent updates."""

from __future__ import annotations

import base64

import pytest

from custom_components.eufy_omni_c20 import const
from custom_components.eufy_omni_c20.api import codec, crypto


def _frame(body: bytes) -> str:
    return base64.b64encode(codec.encode_varint(len(body)) + body).decode()


def _inner(*fields: tuple[int, int]) -> bytes:
    writer = codec.RawDpWriter()
    for field, value in fields:
        writer.write_int(field, value)
    return writer.to_bytes()


def _outer(field: int, inner: bytes) -> str:
    return codec.RawDpWriter().write_bytes(field, inner).finish()


def _clean_setting(clean: bytes, extent: bytes, mop: bytes) -> str:
    body = codec.RawDpWriter().write_bytes(1, clean).write_bytes(3, extent).write_bytes(4, mop).to_bytes()
    return _outer(1, body)


def test_varints_and_fixed_fields_keep_wire_values():
    assert codec.encode_varint(300) == b"\xac\x02"
    assert codec.decode_varint(b"!\xac\x02?", 1) == (300, 3)
    with pytest.raises(ValueError, match="non-negative"):
        codec.encode_varint(-1)
    for payload in (b"\x80", b"\xff" * 10):
        with pytest.raises(ValueError, match="Malformed"):
            codec.decode_varint(payload)
    wire64 = b"\x09" + (1284).to_bytes(8, "little")
    wire32 = b"\x15" + (81).to_bytes(4, "little")
    fields = codec.parse_proto_fields(wire64 + wire32)
    assert [(f.field_id, f.wire_type, f.int_value, f.raw) for f in fields] == [
        (1, 1, 1284, wire64), (2, 5, 81, wire32),
    ]


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        (b"\x00", "field number 0"),
        (b"\x09\x01", "fixed64"),
        (b"\x0a\x02\x01", "length-delimited"),
        (b"\x0d\x01", "fixed32"),
        (b"\x0b", "wire type 3"),
    ],
)
def test_malformed_protobuf_wire_is_never_decoded_as_settings(payload, error):
    with pytest.raises(ValueError, match=error):
        codec.parse_proto_fields(payload)
    assert codec.decode_nested(payload) is None
    assert codec.decode_raw_dp(_frame(payload)) is None


@pytest.mark.parametrize("value", [None, 42, "!", "AAE=", "AAg="])
def test_bad_dp_frames_are_unavailable(value):
    assert codec.decode_raw_dp(value) is None
    assert codec.decode_clean_param(value) == (None, None, None)
    assert codec.decode_clean_param_extras(value) == (None, None, None)
    assert codec.decode_work_status(value) == (None, None, None)
    assert codec.decode_consumables(value) == {}
    assert codec.decode_unisetting(value) == {}
    assert codec.decode_clean_stats(value) == {}
    assert codec.decode_dock_activity(value) is None
    assert codec.decode_fault_code(value) is None


def test_bad_fields_cannot_form_clean_settings_requests():
    with pytest.raises(ValueError, match="Invalid field"):
        codec.RawDpWriter().write_int(0, 1)
    with pytest.raises(ValueError, match="Invalid field"):
        codec.RawDpWriter().write_bytes(-1, b"")
    valid = _clean_setting(b"", b"", b"")
    for args, error in (
        (("unknown", "normal", "low"), "clean_type"),
        (("sweep", "unknown", "low"), "clean_extent"),
        (("sweep", "normal", "unknown"), "mop_level"),
    ):
        with pytest.raises(ValueError, match=error):
            codec.preserve_c20_clean_param(valid, *args)
    for frame, error in (
        ("AAE=", "Invalid clean settings frame"),
        (codec.RawDpWriter().write_int(1, 1).finish(), "configured clean settings unavailable"),
        (_outer(1, _inner((1, 1), (3, 0), (4, 1))), "Invalid clean settings wrapper"),
        (_clean_setting(_inner((1, 1), (1, 2)), b"", b""), "Ambiguous clean settings value"),
        (_clean_setting(codec.RawDpWriter().write_bytes(1, b"").to_bytes(), b"", b""), "Ambiguous clean settings value"),
    ):
        with pytest.raises(ValueError, match=error):
            codec.preserve_c20_clean_param(frame, "sweep", "normal", "low")


@pytest.mark.parametrize(("frame", "expected"), [
    (_outer(2, _inner((2, 99))), "unknown"),
    (_outer(2, codec.RawDpWriter().write_bytes(2, b"").to_bytes()), "unknown"),
    (_outer(2, _inner((3, 0))), "idle"),
    (_outer(2, b"\x00"), None),
    (codec.RawDpWriter().write_bytes(1, b"").finish(), None),
])
def test_dock_reports_unknown_or_idle_without_guessing_a_command(frame, expected):
    assert codec.decode_dock_activity(frame) == expected


def test_work_status_without_an_enum_and_out_of_range_metadata():
    frame = (
        codec.RawDpWriter()
        .write_int(2, 5)
        .write_bytes(3, _inner((1, 99)))
        .write_bytes(20, _inner((1, 99)))
        .finish()
    )
    assert codec.decode_work_status(frame) == ("cleaning", None, None)
    assert codec.decode_work_status(codec.RawDpWriter().finish()) == (None, None, None)
    assert codec.decode_work_status(_outer(2, b"")) == (None, None, None)


@pytest.mark.parametrize("inner", [None, b"", b"\x00"])
def test_empty_or_invalid_settings_wrappers_do_not_emit_actions(inner):
    frame = codec.RawDpWriter().write_int(1, 3).finish() if inner is None else _outer(1, inner)
    assert codec.decode_clean_param(frame) == (None, None, None)
    assert codec.decode_clean_param_extras(frame) == (None, None, None)
    assert codec.decode_consumables(frame) == {}


def test_flat_clean_settings_and_wrapped_legacy_extras():
    flat = _outer(1, _inner((1, 2), (2, 1), (3, 2), (4, 1), (7, 3)))
    assert codec.decode_clean_param(flat) == ("sweepAndMop", "quick", "middle")
    assert codec.decode_clean_param_extras(flat) == ("avoid", 3, None)
    wrapped = _outer(1, codec.RawDpWriter().write_bytes(7, _inner((1, 4))).to_bytes())
    assert codec.decode_clean_param(wrapped) == (None, None, None)
    assert codec.decode_clean_param_extras(wrapped) == (None, 4, None)


def test_settings_partial_shapes_and_fault_packed_recovery():
    assert codec.decode_unisetting(_outer(10, b"\x00")) == {}
    assert codec.decode_unisetting(_outer(10, b"")) == {"clean_strategy_version": 0}
    assert codec.decode_unisetting(_outer(10, codec.RawDpWriter().write_bytes(7, b"").to_bytes())) == {}
    assert codec.decode_clean_stats(_outer(3, _inner((3, 8)))) == {
        "lifetime_duration": 0, "lifetime_area": 0, "lifetime_clean_count": 8,
    }
    error = codec.RawDpWriter().write_bytes(2, b"\x80").write_int(2, 8).write_int(3, 4).finish()
    assert codec.decode_fault_code(error) == 8
    assert codec.decode_fault_code(codec.RawDpWriter().write_int(3, 4).finish()) == 4


@pytest.mark.parametrize("value", [b"\xff", "[1]", object(), {"payload": "{"}, {"payload": []}, {"payload": {}}])
def test_unrecognized_mqtt_reports_are_ignored(value):
    assert codec.parse_aiot_dp_report(value) is None


def test_legacy_flat_mqtt_normalizes_values_and_ignores_nested_or_metadata():
    assert codec.parse_aiot_dp_report({
        "payload": {"protocol": 2, "": "ignored", "invalid": 5, "1": None, "2": [], "3": {"x": 1}, "4": True, "5": False, "6": 42}
    }) == {4: "1", 5: "0", 6: "42"}


def test_snapshot_merge_is_idempotent_and_drops_bad_scalar_values():
    state = codec.C20State(sn="test", name="synthetic")
    dps = {
        const.DP_POWER: "true",
        const.DP_BOOST_IQ: "0",
        const.DP_BATTERY: "81",
        const.DP_VOLUME: "51",
        const.DP_SUCTION: "2",
        const.DP_WORK_STATUS: codec.RawDpWriter().write_int(2, 3).write_bytes(3, b"").write_bytes(20, _inner((1, 1))).finish(),
        const.DP_DOCK: _outer(2, _inner((3, 1))),
        const.DP_CLEAN_STATS: _outer(1, _inner((1, 33), (2, 4))),
        const.DP_CLEAN_PARAM: _outer(1, codec.RawDpWriter().write_bytes(1, b"").write_bytes(3, b"").write_bytes(4, b"").write_int(7, 2).to_bytes()),
        const.DP_CONSUMABLES: _outer(1, codec.RawDpWriter().write_bytes(1, _inner((1, 21))).write_int(2, 10).to_bytes()),
        const.DP_SETTINGS: _outer(1, _inner((1, 1))),
        const.DP_ERROR_CODE: codec.RawDpWriter().write_int(2, 6).finish(),
    }
    assert state.apply_dps(dps)
    assert not state.apply_dps(dps)
    assert (state.power, state.boost_iq, state.battery, state.volume, state.suction_level) == (True, False, 81, 51, "Turbo")
    assert (state.clean_times, state.session_duration, state.session_area, state.side_brush_hours) == (2, 33, 4, 21)
    assert (state.child_lock, state.fault_code, state.dock_state, state.activity, state.charge_state, state.trigger_source) == (
        True, 6, "emptying_dust", "docked", "charging", "app",
    )
    for bad in (
        {const.DP_VOLUME: "broken", const.DP_BATTERY: "broken", const.DP_SUCTION: "broken"},
        {const.DP_VOLUME: "101", const.DP_BATTERY: "-1", const.DP_SUCTION: "99", const.DP_DOCK: "!", const.DP_ERROR_CODE: "!"},
    ):
        assert not state.apply_dps(bad)
    assert (state.battery, state.volume, state.suction_level, state.fault_code, state.dock_state) == (81, 51, "Turbo", 6, "emptying_dust")


def test_crypto_rejects_truncated_payload_and_signs_empty_body():
    key = "0123456789abcdef0123456789abcdef"
    with pytest.raises(ValueError, match="too short"):
        crypto.decrypt_body(base64.b64encode(b"short").decode(), key)
    assert crypto.sign_request(key, "9", "once") == crypto.sign_request(key, "9", "once", "")
    assert crypto.sign_request(key, "9", "once") != crypto.sign_request(key, "9", "once", "body")


def test_missing_nested_message_and_empty_fault_field_do_not_report_a_fault():
    assert codec.decode_nested(None) is None
    assert codec.decode_fault_code(codec.RawDpWriter().write_bytes(2, b"").finish()) == 0


def test_invalid_work_status_does_not_clear_last_valid_charge_state() -> None:
    state = codec.C20State("test-vacuum", "Omni C20")
    docked = codec.RawDpWriter().write_int(2, 3).write_bytes(3, b"").finish()
    assert state.apply_dps({const.DP_WORK_STATUS: docked})
    assert (state.activity, state.charge_state) == ("docked", "charging")

    assert state.apply_dps({const.DP_WORK_STATUS: "", const.DP_BATTERY: "81"})
    assert state.battery == 81
    assert (state.activity, state.charge_state) == ("docked", "charging")
    assert not state.apply_dps({const.DP_WORK_STATUS: ""})

    cleaning = codec.RawDpWriter().write_int(2, 5).finish()
    assert state.apply_dps({const.DP_WORK_STATUS: cleaning})
    assert (state.activity, state.charge_state) == ("cleaning", None)


@pytest.mark.parametrize(
    ("unreadable_group", "valid_group", "expected_update"),
    [
        (1, 3, {"lifetime_duration": 25, "lifetime_area": 0, "lifetime_clean_count": 0}),
        (3, 1, {"session_duration": 25, "session_area": 0}),
    ],
)
def test_unreadable_cleaning_statistics_keep_that_groups_last_counters(
    unreadable_group: int,
    valid_group: int,
    expected_update: dict[str, int],
) -> None:
    known = {
        "session_duration": 60,
        "session_area": 5,
        "lifetime_duration": 8000,
        "lifetime_area": 100,
        "lifetime_clean_count": 10,
    }
    state = codec.C20State("test-vacuum", "Omni C20", **known)
    snapshot = (
        codec.RawDpWriter()
        .write_bytes(unreadable_group, b"\x00")
        .write_bytes(valid_group, _inner((1, 25)))
        .finish()
    )

    assert state.apply_dps({const.DP_CLEAN_STATS: snapshot})
    assert {name: getattr(state, name) for name in known} == known | expected_update


@pytest.mark.parametrize(
    ("part_id", "part_attr", "neighbor_id", "neighbor_attr"),
    [
        (1, "side_brush_hours", 3, "filter_hours"),
        (3, "filter_hours", 1, "side_brush_hours"),
    ],
)
@pytest.mark.parametrize(
    "unusable",
    [b"\x08", codec.RawDpWriter().write_bytes(1, b"unknown").to_bytes()],
    ids=["incomplete-hours", "nonnumeric-hours"],
)
def test_consumable_report_can_update_one_part_without_resetting_another(
    part_id: int,
    part_attr: str,
    neighbor_id: int,
    neighbor_attr: str,
    unusable: bytes,
) -> None:
    zero = _outer(1, codec.RawDpWriter().write_bytes(part_id, b"").to_bytes())
    assert codec.decode_consumables(zero) == {part_attr: 0}

    state = codec.C20State("test-vacuum", "Omni C20", side_brush_hours=116, filter_hours=116)
    parts = (
        codec.RawDpWriter()
        .write_bytes(part_id, unusable)
        .write_bytes(neighbor_id, _inner((1, 120)))
        .to_bytes()
    )

    assert state.apply_dps({const.DP_CONSUMABLES: _outer(1, parts)})
    assert getattr(state, part_attr) == 116
    assert getattr(state, neighbor_attr) == 120

    assert state.apply_dps({const.DP_CONSUMABLES: zero})
    assert getattr(state, part_attr) == 0
    assert getattr(state, neighbor_attr) == 120


@pytest.mark.parametrize("field_id", [2, 3], ids=["fault", "warning"])
def test_unreadable_fault_status_keeps_last_active_code(field_id):
    state = codec.C20State(sn="test", name="Test C20")
    active = codec.RawDpWriter().write_int(2, 42).finish()
    assert state.apply_dps({codec.DP_ERROR_CODE: active})
    assert state.fault_code == 42

    unreadable = codec.RawDpWriter().write_bytes(field_id, b"\x80").finish()
    assert not state.apply_dps({codec.DP_ERROR_CODE: unreadable})
    assert state.fault_code == 42

    # An independently readable warning still updates the sensor.
    warning = codec.RawDpWriter().write_bytes(field_id, b"\x80").write_int(3, 9).finish()
    assert state.apply_dps({codec.DP_ERROR_CODE: warning})
    assert state.fault_code == 9

    # Real decoded zero and an explicitly empty code list still clear the sensor.
    clear_reports = (codec.RawDpWriter().write_int(field_id, 0).finish(), _outer(field_id, b""))
    for clear in clear_reports:
        state.apply_dps({codec.DP_ERROR_CODE: active})
        assert state.apply_dps({codec.DP_ERROR_CODE: clear})
        assert state.fault_code == 0


@pytest.mark.parametrize(
    "map_flag",
    [b"\x00", codec.RawDpWriter().write_bytes(1, b"").to_bytes()],
    ids=["unreadable-map-section", "unreadable-map-flag"],
)
def test_unreadable_map_flag_keeps_last_reading_and_valid_sibling(map_flag):
    state = codec.C20State(sn="test", name="Test C20")

    def report(flag, strategy_version):
        unistate = codec.RawDpWriter().write_bytes(4, flag).write_int(7, strategy_version).to_bytes()
        return {const.DP_SETTINGS: _outer(10, unistate)}

    assert state.apply_dps(report(_inner((1, 1)), 4))
    assert state.has_valid_map is True
    assert state.apply_dps(report(map_flag, 5))
    assert state.clean_strategy_version == 5
    assert state.has_valid_map is True

    for valid_false in (_inner((1, 0)), b""):
        state.apply_dps(report(_inner((1, 1)), 5))
        assert state.apply_dps(report(valid_false, 5))
        assert state.has_valid_map is False
