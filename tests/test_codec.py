"""Tests for C20 protobuf DP codecs, preserve logic, and MQTT envelope parsing."""

from __future__ import annotations

import base64
import json

import pytest

from custom_components.eufy_omni_c20.api.codec import (
    MODE_CTRL_METHOD_PAUSE_TASK,
    MODE_CTRL_METHOD_START_GOHOME,
    STATION_CMD_DRY_MOPS,
    STATION_CMD_EMPTY_DUST,
    STATION_CMD_WASH_MOPS,
    C20State,
    RawDpWriter,
    build_clean_dp_envelope,
    decode_clean_param,
    decode_clean_param_extras,
    decode_clean_stats,
    decode_consumables,
    decode_dock_activity,
    decode_fault_code,
    decode_nested,
    decode_raw_dp,
    decode_unisetting,
    decode_work_status,
    encode_auto_clean,
    encode_mode_ctrl,
    encode_station_command,
    parse_aiot_dp_report,
    preserve_c20_clean_param,
)
from custom_components.eufy_omni_c20.api.mqtt import (
    c20_command_topic,
    c20_subscribe_topics,
    parse_topic_sn,
)
from custom_components.eufy_omni_c20.const import (
    DP_BATTERY,
    DP_CLEAN_PARAM,
    DP_CLEAN_STATS,
    DP_ERROR_CODE,
    DP_SUCTION,
    DP_WORK_STATUS,
)


def _build_c20_clean_param_report(
    *,
    clean_type: int = 2,
    clean_extent: int = 0,
    mop_level: int = 2,
    mop_corner: int | None = 1,
    extra_carpet: int | None = 1,
) -> str:
    inner = RawDpWriter()
    ct = RawDpWriter()
    if clean_type != 0:
        ct.write_int(1, clean_type)
    inner.write_bytes(1, ct.to_bytes())

    if extra_carpet is not None:
        inner.write_bytes(2, RawDpWriter().write_int(1, extra_carpet).to_bytes())

    ce = RawDpWriter()
    if clean_extent != 0:
        ce.write_int(1, clean_extent)
    inner.write_bytes(3, ce.to_bytes())

    mop = RawDpWriter()
    if mop_level != 0:
        mop.write_int(1, mop_level)
    if mop_corner is not None:
        mop.write_int(2, mop_corner)
    inner.write_bytes(4, mop.to_bytes())

    return RawDpWriter().write_bytes(1, inner.to_bytes()).finish()


def test_encode_mode_ctrl_and_auto_clean() -> None:
    pause = encode_mode_ctrl(MODE_CTRL_METHOD_PAUSE_TASK, 125)
    fields = decode_raw_dp(pause)
    assert fields is not None
    assert [(f.field_id, f.int_value) for f in fields] == [(1, 13), (2, 125)]

    dock = encode_mode_ctrl(MODE_CTRL_METHOD_START_GOHOME, 127)
    dock_fields = decode_raw_dp(dock)
    assert dock_fields is not None
    assert [(f.field_id, f.int_value) for f in dock_fields] == [(1, 6), (2, 127)]

    start = encode_auto_clean(124)
    start_fields = decode_raw_dp(start)
    assert start_fields is not None
    assert start_fields[0].field_id == 2
    assert start_fields[0].int_value == 124
    assert start_fields[1].field_id == 3
    assert start_fields[1].body == b"\x08\x01"


def test_preserve_c20_clean_param_keeps_unknown_fields_and_corner_flag() -> None:
    report = _build_c20_clean_param_report(
        clean_type=2, clean_extent=0, mop_level=2, mop_corner=1, extra_carpet=1
    )
    assert decode_clean_param(report) == ("sweepAndMop", "normal", "high")

    updated = preserve_c20_clean_param(report, "sweep", "normal", "low")
    assert decode_clean_param(updated) == ("sweep", "normal", "low")

    # Verify carpet field (2) and mop corner flag (4 -> 2) survived untouched
    outer = decode_raw_dp(updated)
    assert outer is not None and outer[0].body is not None
    from custom_components.eufy_omni_c20.api.codec import decode_nested

    inner = decode_nested(outer[0].body)
    assert inner is not None
    by_id = {f.field_id: f for f in inner}
    assert 2 in by_id
    assert by_id[2].body == b"\x08\x01"
    mop_fields = decode_nested(by_id[4].body)
    assert mop_fields is not None
    assert [(f.field_id, f.int_value) for f in mop_fields] == [(2, 1)]


def test_preserve_c20_clean_param_fails_closed() -> None:
    with pytest.raises(ValueError):
        preserve_c20_clean_param(None, "sweep", "normal", "low")
    with pytest.raises(ValueError):
        preserve_c20_clean_param("not-valid!!!", "sweep", "normal", "low")

    # Missing mop_mode (field 4)
    incomplete = RawDpWriter().write_bytes(
        1,
        RawDpWriter()
        .write_bytes(1, b"")
        .write_bytes(3, b"")
        .to_bytes(),
    ).finish()
    with pytest.raises(ValueError, match="Incomplete"):
        preserve_c20_clean_param(incomplete, "sweep", "normal", "low")


def test_decode_work_status_states() -> None:
    # Docked + charging + app trigger
    docked = (
        RawDpWriter()
        .write_int(2, 3)
        .write_bytes(3, b"")
        .write_bytes(20, RawDpWriter().write_int(1, 1).to_bytes())
        .finish()
    )
    assert decode_work_status(docked) == ("docked", "charging", "app")

    # Cleaning state 5 + cleaning.state = PAUSED (1)
    paused = (
        RawDpWriter()
        .write_int(2, 5)
        .write_bytes(6, RawDpWriter().write_int(1, 1).to_bytes())
        .finish()
    )
    assert decode_work_status(paused) == ("paused", None, None)

    # Cleaning state 5 + go_wash.mode = WASHING (1) -> docked beats paused
    washing = (
        RawDpWriter()
        .write_int(2, 5)
        .write_bytes(6, RawDpWriter().write_int(1, 1).to_bytes())
        .write_bytes(7, RawDpWriter().write_int(2, 1).to_bytes())
        .finish()
    )
    assert decode_work_status(washing) == ("docked", None, None)

    # Returning to dock (state 7)
    returning = RawDpWriter().write_int(2, 7).finish()
    assert decode_work_status(returning) == ("returning", None, None)


def test_decode_clean_stats_and_fault_code() -> None:
    stats_raw = (
        RawDpWriter()
        .write_bytes(1, RawDpWriter().write_int(1, 1800).write_int(2, 42).to_bytes())
        .write_bytes(
            3,
            RawDpWriter()
            .write_int(1, 36000)
            .write_int(2, 950)
            .write_int(3, 25)
            .to_bytes(),
        )
        .finish()
    )
    assert decode_clean_stats(stats_raw) == {
        "session_duration": 1800,
        "session_area": 42,
        "lifetime_duration": 36000,
        "lifetime_area": 950,
        "lifetime_clean_count": 25,
    }

    no_fault = RawDpWriter().finish()
    assert decode_fault_code(no_fault) == 0

    fault_raw = RawDpWriter().write_bytes(2, b"\x2a").finish()
    assert decode_fault_code(fault_raw) == 42


def test_mqtt_envelope_and_topics() -> None:
    env = json.loads(
        build_clean_dp_envelope(
            "acc-1", "T2280P10", 158, 2, timestamp_ms=1700000000000, request_uuid="u-1"
        )
    )
    assert env["head"]["cmd"] == 65537
    assert env["head"]["cmd_status"] == 2
    assert env["head"]["timestamp"] == 1700000000000
    inner = json.loads(env["payload"])
    assert inner == {
        "t": "u-1",
        "protocol": 2,
        "account_id": "acc-1",
        "device_sn": "T2280P10",
        "data": {"158": 2},
    }

    parsed = parse_aiot_dp_report(json.dumps(env).encode("utf-8"))
    assert parsed == {158: "2"}

    assert c20_command_topic("T2280P10") == "cmd/eufy_home/T2280/T2280P10/req"
    assert c20_subscribe_topics("T2280P10") == (
        "cmd/eufy_home/T2280/T2280P10/res",
        "biz/eufy_home/T2280/T2280P10/res",
        "biz/eufy_home/T2280/T2280P10/req",
        "dt/eufy_home/T2280/T2280P10/param_info",
    )
    assert parse_topic_sn("cmd/eufy_home/T2280/T2280P10/res") == "T2280P10"


def test_c20_state_apply_dps() -> None:
    state = C20State(sn="T2280P10", name="Omni C20")
    cp = _build_c20_clean_param_report(clean_type=2, clean_extent=0, mop_level=2)
    ws = RawDpWriter().write_int(2, 3).write_bytes(3, b"").finish()
    stats = (
        RawDpWriter()
        .write_bytes(1, RawDpWriter().write_int(1, 600).write_int(2, 18).to_bytes())
        .finish()
    )
    changed = state.apply_dps(
        {
            DP_WORK_STATUS: ws,
            DP_CLEAN_PARAM: cp,
            DP_BATTERY: "94",
            DP_SUCTION: "2",
            DP_CLEAN_STATS: stats,
            DP_ERROR_CODE: base64.b64encode(b"\x00").decode("ascii"),
        }
    )
    assert changed is True
    assert state.activity == "docked"
    assert state.charge_state == "charging"
    assert state.battery == 94
    assert state.suction_level == "Turbo"
    assert state.clean_type == "sweepAndMop"
    assert state.clean_extent == "normal"
    assert state.mop_level == "high"
    assert state.session_duration == 600
    assert state.session_area == 18
    assert state.fault_code == 0


def test_station_command_and_dock_activity() -> None:
    for cmd in (STATION_CMD_EMPTY_DUST, STATION_CMD_WASH_MOPS, STATION_CMD_DRY_MOPS):
        encoded = encode_station_command(cmd)
        outer = decode_raw_dp(encoded)
        assert outer is not None and len(outer) == 1
        assert outer[0].field_id == 2
        inner = decode_nested(outer[0].body)
        assert inner is not None
        assert [(f.field_id, f.int_value) for f in inner] == [(cmd, 1)]

    idle_raw = RawDpWriter().write_bytes(2, b"").finish()
    assert decode_dock_activity(idle_raw) == "idle"

    washing_raw = (
        RawDpWriter()
        .write_bytes(2, RawDpWriter().write_int(2, 1).to_bytes())
        .finish()
    )
    assert decode_dock_activity(washing_raw) == "washing"

    emptying_raw = (
        RawDpWriter()
        .write_bytes(2, RawDpWriter().write_int(3, 1).to_bytes())
        .finish()
    )
    assert decode_dock_activity(emptying_raw) == "emptying_dust"


def test_decode_consumables_unisetting_and_clean_extras() -> None:
    consumables = RawDpWriter().write_bytes(
        1,
        RawDpWriter()
        .write_bytes(1, RawDpWriter().write_int(1, 116).to_bytes())
        .write_bytes(2, RawDpWriter().write_int(1, 116).to_bytes())
        .write_bytes(3, RawDpWriter().write_int(1, 116).to_bytes())
        .write_bytes(4, RawDpWriter().write_int(1, 116).to_bytes())
        .write_bytes(5, RawDpWriter().write_int(1, 116).to_bytes())
        .write_bytes(6, RawDpWriter().write_int(1, 74).to_bytes())
        .write_bytes(7, RawDpWriter().write_int(1, 2577).to_bytes())
        .to_bytes(),
    ).finish()
    assert decode_consumables(consumables) == {
        "side_brush_hours": 116,
        "rolling_brush_hours": 116,
        "filter_hours": 116,
        "scraper_hours": 116,
        "sensor_hours": 116,
        "mop_hours": 74,
        "dust_bag_hours": 2577,
    }

    unisetting = (
        RawDpWriter()
        .write_bytes(1, b"")  # child_lock = False
        .write_bytes(3, RawDpWriter().write_int(1, 1).to_bytes())  # multi_map = True
        .write_bytes(
            10,
            RawDpWriter()
            .write_bytes(4, RawDpWriter().write_int(1, 1).to_bytes())  # has_valid_map
            .write_int(7, 2)  # clean_strategy_version
            .to_bytes(),
        )
        .write_int(11, 48)  # wifi_signal
        .finish()
    )
    assert decode_unisetting(unisetting) == {
        "child_lock": False,
        "multi_map": True,
        "has_valid_map": True,
        "clean_strategy_version": 2,
        "wifi_signal": 48,
    }

    report = _build_c20_clean_param_report(
        clean_type=2, clean_extent=0, mop_level=2, mop_corner=1, extra_carpet=0
    )
    assert decode_clean_param_extras(report) == ("autoRaise", None, True)
