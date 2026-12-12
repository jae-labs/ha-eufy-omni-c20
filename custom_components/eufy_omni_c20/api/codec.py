"""Pure-Python protobuf DP codecs and MQTT envelope helpers for Eufy Omni C20 (T2280)."""

from __future__ import annotations

import base64
import json
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

from ..const import (
    DP_BATTERY,
    DP_BOOST_IQ,
    DP_CLEAN_PARAM,
    DP_CLEAN_STATS,
    DP_CONSUMABLES,
    DP_DOCK,
    DP_ERROR_CODE,
    DP_POWER,
    DP_SETTINGS,
    DP_SUCTION,
    DP_VOLUME,
    DP_WORK_STATUS,
)

# ── Wire tables ─────────────────────────────────────────────────────────────────

MODE_CTRL_METHOD_START_GOHOME = 6
MODE_CTRL_METHOD_PAUSE_TASK = 13
MODE_CTRL_METHOD_RESUME_TASK = 14

# DP 173 StationRequest.manual_cmd oneof fields
STATION_CMD_DRY_MOPS = 2
STATION_CMD_EMPTY_DUST = 3
STATION_CMD_WASH_MOPS = 4

STATION_STATE_ACTIVITY: dict[int, str] = {
    0: "idle",
    1: "washing",
    2: "drying",
    3: "descaling",
}

STATION_BUSY_FIELDS: tuple[tuple[int, str], ...] = (
    (3, "emptying_dust"),
    (4, "adding_water"),
    (5, "recycling_water"),
    (6, "making_disinfectant"),
    (7, "cutting_hair"),
)

WORK_STATE_ACTIVITY: dict[int, str] = {
    0: "idle",       # STANDBY
    1: "idle",       # SLEEP
    2: "error",      # FAULT
    3: "docked",     # CHARGING
    4: "cleaning",   # FAST_MAPPING
    5: "cleaning",   # CLEANING (refined by sub-messages)
    6: "cleaning",   # REMOTE_CTRL
    7: "returning",  # GO_HOME
    8: "cleaning",   # CRUISING
}

CHARGE_STATES: tuple[str, ...] = ("charging", "charged", "fault")
TRIGGER_SOURCES: tuple[str, ...] = (
    "unknown",
    "app",
    "button",
    "schedule",
    "robot",
    "remote",
)

CLEAN_TYPE_BY_ID: dict[int, str] = {
    0: "sweep",
    1: "mop",
    2: "sweepAndMop",
    3: "sweepThenMop",
}
CLEAN_TYPE_TO_ID: dict[str, int] = {v: k for k, v in CLEAN_TYPE_BY_ID.items()}

CLEAN_EXTENT_BY_ID: dict[int, str] = {
    0: "normal",
    1: "narrow",
    2: "quick",
}
CLEAN_EXTENT_TO_ID: dict[str, int] = {v: k for k, v in CLEAN_EXTENT_BY_ID.items()}

MOP_LEVEL_BY_ID: dict[int, str] = {
    0: "low",
    1: "middle",
    2: "high",
}
MOP_LEVEL_TO_ID: dict[str, int] = {v: k for k, v in MOP_LEVEL_BY_ID.items()}

CARPET_STRATEGY_BY_ID: dict[int, str] = {
    0: "autoRaise",
    1: "avoid",
    2: "ignore",
}

CONSUMABLE_FIELDS: tuple[tuple[int, str], ...] = (
    (1, "side_brush_hours"),
    (2, "rolling_brush_hours"),
    (3, "filter_hours"),
    (4, "scraper_hours"),
    (5, "sensor_hours"),
    (6, "mop_hours"),
    (7, "dust_bag_hours"),
)

SUCTION_BY_ID: dict[int, str] = {
    0: "Quiet",
    1: "Standard",
    2: "Turbo",
    3: "Max",
    4: "BoostIQ",
    5: "MaxPro",
}
SUCTION_TO_ID: dict[str, int] = {v: k for k, v in SUCTION_BY_ID.items()}

_BASE64_RE = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")
_AIOT_META_KEYS = frozenset({"protocol", "t", "account_id", "device_sn"})


# ── Low-level protobuf wire helpers ─────────────────────────────────────────────


def encode_varint(value: int) -> bytes:
    """Encode a non-negative integer as a base-128 protobuf varint."""
    if value < 0:
        raise ValueError(f"varint must be non-negative, got {value}")
    out = bytearray()
    v = value
    while v > 0x7F:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.append(v)
    return bytes(out)


def decode_varint(data: bytes, start: int = 0) -> tuple[int, int]:
    """Decode a base-128 protobuf varint starting at `start`."""
    value = 0
    shift = 0
    limit = min(len(data), start + 10)
    for idx in range(start, limit):
        byte = data[idx]
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, idx + 1
        shift += 7
    raise ValueError("Malformed or truncated varint")


@dataclass(frozen=True)
class ProtoField:
    """One decoded protobuf field with its raw wire slice."""

    field_id: int
    wire_type: int
    raw: bytes
    int_value: int | None = None
    body: bytes | None = None


def parse_proto_fields(data: bytes) -> list[ProtoField]:
    """Walk a protobuf message body into its top-level fields."""
    fields: list[ProtoField] = []
    offset = 0
    length = len(data)
    while offset < length:
        start = offset
        tag, offset = decode_varint(data, offset)
        field_id = tag >> 3
        wire_type = tag & 7
        if field_id == 0:
            raise ValueError("Invalid protobuf field number 0")

        int_val: int | None = None
        body: bytes | None = None
        if wire_type == 0:
            int_val, offset = decode_varint(data, offset)
        elif wire_type == 1:
            if offset + 8 > length:
                raise ValueError("Truncated fixed64 field")
            int_val = int.from_bytes(data[offset : offset + 8], "little")
            offset += 8
        elif wire_type == 2:
            size, after_len = decode_varint(data, offset)
            offset = after_len + size
            if offset > length:
                raise ValueError("Truncated length-delimited field")
            body = data[after_len:offset]
        elif wire_type == 5:
            if offset + 4 > length:
                raise ValueError("Truncated fixed32 field")
            int_val = int.from_bytes(data[offset : offset + 4], "little")
            offset += 4
        else:
            raise ValueError(f"Unsupported protobuf wire type {wire_type}")

        fields.append(
            ProtoField(
                field_id=field_id,
                wire_type=wire_type,
                raw=data[start:offset],
                int_value=int_val,
                body=body,
            )
        )
    return fields


def decode_raw_dp(value: str | None) -> list[ProtoField] | None:
    """Decode a base64(varint(len) || protobuf) Raw DP value."""
    if not value or not isinstance(value, str):
        return None
    try:
        packet = base64.b64decode(value, validate=True)
        if not packet:
            return None
        body_len, start = decode_varint(packet, 0)
        if start + body_len != len(packet):
            return None
        return parse_proto_fields(packet[start:])
    except Exception:
        return None


def decode_nested(body: bytes | None) -> list[ProtoField] | None:
    """Decode a nested protobuf sub-message."""
    if body is None:
        return None
    try:
        return parse_proto_fields(body)
    except Exception:
        return None


class RawDpWriter:
    """Minimal protobuf builder producing varint-length-prefixed base64 Raw DPs."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def write_int(self, field_id: int, value: int) -> RawDpWriter:
        if field_id < 1:
            raise ValueError(f"Invalid field id {field_id}")
        self._buf.extend(encode_varint((field_id << 3) | 0))
        self._buf.extend(encode_varint(value))
        return self

    def write_bytes(self, field_id: int, data: bytes) -> RawDpWriter:
        if field_id < 1:
            raise ValueError(f"Invalid field id {field_id}")
        self._buf.extend(encode_varint((field_id << 3) | 2))
        self._buf.extend(encode_varint(len(data)))
        self._buf.extend(data)
        return self

    def to_bytes(self) -> bytes:
        return bytes(self._buf)

    def finish(self) -> str:
        body = self.to_bytes()
        return base64.b64encode(encode_varint(len(body)) + body).decode("ascii")


def _encode_message(field_id: int, body: bytes) -> bytes:
    return encode_varint((field_id << 3) | 2) + encode_varint(len(body)) + body


# ── C20 command encoders ────────────────────────────────────────────────────────


def encode_mode_ctrl(method: int, seq: int) -> str:
    """Encode a ModeCtrlRequest (DP 152) for pause / resume / return_to_dock."""
    return RawDpWriter().write_int(1, method).write_int(2, seq).finish()


def encode_auto_clean(seq: int, clean_times: int = 1) -> str:
    """Encode ModeCtrlRequest START_AUTO_CLEAN (method=0, AutoClean{clean_times}) on DP 152."""
    auto_clean = RawDpWriter().write_int(1, clean_times).to_bytes()
    return RawDpWriter().write_int(2, seq).write_bytes(3, auto_clean).finish()


def encode_station_command(command: int) -> str:
    """Encode a DP 173 StationRequest.manual_cmd oneof command."""
    manual_cmd = RawDpWriter().write_int(command, 1).to_bytes()
    return RawDpWriter().write_bytes(2, manual_cmd).finish()


def decode_dock_activity(raw: str | None) -> str | None:
    """Decode DP 173 (StationResponse) into the dock's current activity."""
    fields = decode_raw_dp(raw)
    if fields is None:
        return None
    status_container = _find_field(fields, 2)
    if not status_container or status_container.body is None:
        return None
    status = decode_nested(status_container.body)
    if status is None:
        return None
    for field_id, activity in STATION_BUSY_FIELDS:
        flag = _find_field(status, field_id)
        if flag and flag.int_value:
            return activity
    state = _find_field(status, 2)
    if state is None:
        return "idle"
    if state.int_value is not None:
        return STATION_STATE_ACTIVITY.get(state.int_value, "unknown")
    return "unknown"


def _change_clean_wrapper(wrapper: ProtoField, value: int) -> bytes:
    if wrapper.wire_type != 2 or wrapper.body is None:
        raise ValueError("Invalid clean settings wrapper")
    inner = parse_proto_fields(wrapper.body)
    field1 = [f for f in inner if f.field_id == 1]
    if len(field1) > 1 or any(f.wire_type != 0 for f in field1):
        raise ValueError("Ambiguous clean settings value")
    rest = b"".join(f.raw for f in inner if f.field_id != 1)
    replacement = b"" if value == 0 else (b"\x08" + encode_varint(value))
    return _encode_message(wrapper.field_id, replacement + rest)


def preserve_c20_clean_param(
    raw: str | None,
    clean_type: str,
    clean_extent: str,
    mop_level: str,
) -> str:
    """Update C20 CleanParam (DP 154) while preserving all other reported fields.

    Fails closed when a complete recent DP 154 report is unavailable, keeping
    unknown fields and mop_mode.corner_clean intact.
    """
    if not isinstance(raw, str) or not _BASE64_RE.match(raw):
        raise ValueError("C20 clean settings report unavailable")
    if clean_type not in CLEAN_TYPE_TO_ID:
        raise ValueError(f"Unsupported clean_type: {clean_type}")
    if clean_extent not in CLEAN_EXTENT_TO_ID:
        raise ValueError(f"Unsupported clean_extent: {clean_extent}")
    if mop_level not in MOP_LEVEL_TO_ID:
        raise ValueError(f"Unsupported mop_level: {mop_level}")

    packet = base64.b64decode(raw)
    body_len, start = decode_varint(packet, 0)
    if start + body_len != len(packet):
        raise ValueError("Invalid clean settings frame")
    outer = parse_proto_fields(packet[start:])
    configured = [f for f in outer if f.field_id == 1]
    if len(configured) != 1 or configured[0].wire_type != 2 or configured[0].body is None:
        raise ValueError("C20 configured clean settings unavailable")

    current = parse_proto_fields(configured[0].body)
    changes = {
        1: CLEAN_TYPE_TO_ID[clean_type],
        3: CLEAN_EXTENT_TO_ID[clean_extent],
        4: MOP_LEVEL_TO_ID[mop_level],
    }
    for fid in changes:
        if sum(1 for f in current if f.field_id == fid) != 1:
            raise ValueError("Incomplete C20 clean settings")

    body = b"".join(
        _change_clean_wrapper(f, changes[f.field_id])
        if f.field_id in changes
        else f.raw
        for f in current
    )
    request = _encode_message(1, body)
    return base64.b64encode(encode_varint(len(request)) + request).decode("ascii")


# ── C20 state decoders ──────────────────────────────────────────────────────────


def _find_field(fields: list[ProtoField] | None, field_id: int) -> ProtoField | None:
    if not fields:
        return None
    for f in fields:
        if f.field_id == field_id:
            return f
    return None


def _sub_int(body: bytes | None, field_id: int) -> int:
    nested = decode_nested(body)
    found = _find_field(nested, field_id)
    if found and found.int_value is not None:
        return found.int_value
    return 0


def decode_work_status(
    raw: str | None,
) -> tuple[str | None, str | None, str | None]:
    """Decode DP 153 (WorkStatus) into (activity, charge_state, trigger_source)."""
    fields = decode_raw_dp(raw)
    if fields is None:
        return None, None, None
    return _decode_work_status_fields(fields)


def _decode_work_status_fields(
    fields: list[ProtoField],
) -> tuple[str | None, str | None, str | None]:
    activity: str | None = None
    state_field = _find_field(fields, 2)
    if state_field and state_field.int_value is not None:
        state_num = state_field.int_value
        base_activity = WORK_STATE_ACTIVITY.get(state_num, "unknown")
        if state_num == 5:
            go_wash = _find_field(fields, 7)
            station = _find_field(fields, 14)
            cleaning = _find_field(fields, 6)
            if go_wash and go_wash.body is not None and _sub_int(go_wash.body, 2) in (1, 2) or (
                station
                and station.body is not None
                and _find_field(decode_nested(station.body), 3) is not None
            ):
                activity = "docked"
            elif (
                cleaning
                and cleaning.body is not None
                and go_wash is None
                and _sub_int(cleaning.body, 1) == 1
            ):
                activity = "paused"
            else:
                activity = "cleaning"
        else:
            activity = base_activity

    charge_state: str | None = None
    charging = _find_field(fields, 3)
    if charging and charging.body is not None:
        idx = _sub_int(charging.body, 1)
        if 0 <= idx < len(CHARGE_STATES):
            charge_state = CHARGE_STATES[idx]

    trigger_source: str | None = None
    trigger = _find_field(fields, 20)
    if trigger and trigger.body is not None:
        idx = _sub_int(trigger.body, 1)
        if 0 <= idx < len(TRIGGER_SOURCES):
            trigger_source = TRIGGER_SOURCES[idx]

    return activity, charge_state, trigger_source


def decode_clean_param(
    raw: str | None,
) -> tuple[str | None, str | None, str | None]:
    """Decode DP 154 (CleanParamResponse) into (clean_type, clean_extent, mop_level)."""
    fields = decode_raw_dp(raw)
    if fields is None:
        return None, None, None
    configured = _find_field(fields, 1)
    if not configured or not configured.body:
        return None, None, None
    inner = decode_nested(configured.body)
    if not inner:
        return None, None, None

    def _read_setting(wrapper_id: int, inner_id: int) -> int | None:
        wrapper = _find_field(inner, wrapper_id)
        if wrapper is None:
            return None
        if wrapper.int_value is not None:
            return wrapper.int_value
        if not wrapper.body:
            return 0
        nested = decode_nested(wrapper.body)
        val = _find_field(nested, inner_id)
        if val is None:
            return 0
        return val.int_value

    ct_id = _read_setting(1, 1)
    ce_id = _read_setting(3, 1)
    ml_id = _read_setting(4, 1)

    return (
        CLEAN_TYPE_BY_ID.get(ct_id) if ct_id is not None else None,
        CLEAN_EXTENT_BY_ID.get(ce_id) if ce_id is not None else None,
        MOP_LEVEL_BY_ID.get(ml_id) if ml_id is not None else None,
    )


def decode_clean_param_extras(
    raw: str | None,
) -> tuple[str | None, int | None, bool | None]:
    """Decode extra DP 154 fields: (carpet_strategy, clean_times, mop_corner_clean)."""
    fields = decode_raw_dp(raw)
    if fields is None:
        return None, None, None
    configured = _find_field(fields, 1)
    if not configured or not configured.body:
        return None, None, None
    inner = decode_nested(configured.body)
    if not inner:
        return None, None, None

    carpet: str | None = None
    carpet_field = _find_field(inner, 2)
    if carpet_field is not None:
        if carpet_field.int_value is not None:
            carpet = CARPET_STRATEGY_BY_ID.get(carpet_field.int_value)
        elif carpet_field.body is not None:
            carpet = CARPET_STRATEGY_BY_ID.get(_sub_int(carpet_field.body, 1))

    clean_times: int | None = None
    times_field = _find_field(inner, 7)
    if times_field is not None:
        if times_field.int_value is not None:
            clean_times = times_field.int_value
        elif times_field.body is not None:
            clean_times = _sub_int(times_field.body, 1)

    mop_corner: bool | None = None
    mop_field = _find_field(inner, 4)
    if mop_field is not None and mop_field.body is not None:
        mop_corner = _sub_int(mop_field.body, 2) != 0

    return carpet, clean_times, mop_corner


def decode_consumables(raw: str | None) -> dict[str, int]:
    """Decode DP 168 (ConsumableRuntime) into hours-used per replaceable part."""
    fields = decode_raw_dp(raw)
    if fields is None:
        return {}
    runtime = _find_field(fields, 1)
    if not runtime or runtime.body is None:
        return {}
    parts = decode_nested(runtime.body)
    if not parts:
        return {}
    out: dict[str, int] = {}
    for field_id, attr in CONSUMABLE_FIELDS:
        part = _find_field(parts, field_id)
        readings = decode_nested(part.body) if part is not None else None
        if readings is None:
            continue
        hours = _find_field(readings, 1)
        if hours is None:
            out[attr] = 0
        elif hours.int_value is not None:
            out[attr] = hours.int_value
    return out


def decode_unisetting(raw: str | None) -> dict[str, int | bool]:
    """Decode DP 176 (UnisettingResponse) into settings and device diagnostics."""
    fields = decode_raw_dp(raw)
    if fields is None:
        return {}
    out: dict[str, int | bool] = {}

    child_lock = _find_field(fields, 1)
    if child_lock is not None and child_lock.body is not None:
        out["child_lock"] = _sub_int(child_lock.body, 1) != 0

    multi_map = _find_field(fields, 3)
    if multi_map is not None and multi_map.body is not None:
        out["multi_map"] = _sub_int(multi_map.body, 1) != 0

    wifi = _find_field(fields, 11)
    if wifi is not None and wifi.int_value is not None:
        out["wifi_signal"] = wifi.int_value

    unistate = _find_field(fields, 10)
    if unistate is not None and unistate.body is not None:
        state_fields = decode_nested(unistate.body)
        if state_fields is not None:
            map_valid = _find_field(state_fields, 4)
            if map_valid is not None and (map_fields := decode_nested(map_valid.body)) is not None:
                flag = _find_field(map_fields, 1)
                if flag is None:
                    out["has_valid_map"] = False  # Omitted protobuf scalar defaults to zero.
                elif flag.int_value is not None:
                    out["has_valid_map"] = flag.int_value != 0
            strat = _find_field(state_fields, 7)
            if strat is None:
                out["clean_strategy_version"] = 0
            elif strat.int_value is not None:
                out["clean_strategy_version"] = strat.int_value

    return out


def decode_clean_stats(raw: str | None) -> dict[str, int]:
    """Decode DP 167 (CleanStatistics) into session and lifetime metrics."""
    fields = decode_raw_dp(raw)
    if fields is None:
        return {}
    out: dict[str, int] = {}

    groups = (
        (1, ("session_duration", "session_area")),
        (3, ("lifetime_duration", "lifetime_area", "lifetime_clean_count")),
    )
    for field_id, names in groups:
        group = _find_field(fields, field_id)
        nested = decode_nested(group.body) if group is not None else None
        if nested is None:
            continue
        for index, name in enumerate(names, start=1):
            metric = _find_field(nested, index)
            out[name] = metric.int_value if metric is not None and metric.int_value is not None else 0

    return out


def _first_repeated_uint(fields: list[ProtoField], field_id: int) -> int | None:
    for f in fields:
        if f.field_id != field_id:
            continue
        if f.int_value is not None:
            return f.int_value
        if f.body:
            try:
                val, _ = decode_varint(f.body, 0)
                return val
            except ValueError:
                continue
    return None


def decode_fault_code(raw: str | None) -> int | None:
    """Decode DP 177 into the first fault/warning code, 0 if clear, or None if unreadable."""
    fields = decode_raw_dp(raw)
    if fields is None:
        return None
    err = _first_repeated_uint(fields, 2)
    if err is not None:
        return err
    warn = _first_repeated_uint(fields, 3)
    if warn is not None:
        return warn
    # No code could be read from a nonempty packed field; this is not a clear report.
    if any(field.field_id in (2, 3) and field.body for field in fields):
        return None
    return 0


# ── MQTT envelope helpers ───────────────────────────────────────────────────────


def build_clean_dp_envelope(
    account_id: str,
    device_sn: str,
    dp: int,
    value: bool | int | str,
    *,
    timestamp_ms: int | None = None,
    request_uuid: str | None = None,
) -> str:
    """Build the AIoT MQTT /req JSON envelope for a C20 DP write."""
    payload = json.dumps(
        {
            "t": request_uuid or str(uuid.uuid4()),
            "protocol": 2,
            "account_id": account_id,
            "device_sn": device_sn,
            "data": {str(dp): value},
        },
        separators=(",", ":"),
    )
    return json.dumps(
        {
            "head": {
                "cmd": 65537,
                "cmd_status": 2,
                "sign_code": 0,
                "timestamp": timestamp_ms if timestamp_ms is not None else int(time.time() * 1000),
            },
            "payload": payload,
        },
        separators=(",", ":"),
    )


def parse_aiot_dp_report(raw_payload: bytes | str | dict[str, Any]) -> dict[int, str] | None:
    """Parse an inbound AIoT MQTT DP report into {dp_id: str_value}."""
    try:
        envelope = (
            raw_payload
            if isinstance(raw_payload, dict)
            else json.loads(
                raw_payload.decode("utf-8")
                if isinstance(raw_payload, (bytes, bytearray))
                else raw_payload
            )
        )
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError):
        return None
    if not isinstance(envelope, dict):
        return None

    payload = envelope.get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return None
    if not isinstance(payload, dict):
        return None

    points = payload.get("data")
    if not isinstance(points, dict):
        points = payload

    out: dict[int, str] = {}
    for key, val in points.items():
        if key in _AIOT_META_KEYS or not str(key).strip():
            continue
        try:
            dp_id = int(key)
        except (TypeError, ValueError):
            continue
        if val is None or isinstance(val, (dict, list)):
            continue
        out[dp_id] = "1" if val is True else "0" if val is False else str(val)

    return out or None


# ── Aggregated C20 runtime state ────────────────────────────────────────────────


@dataclass
class C20State:
    """Decoded state of a single Eufy Omni C20 robot."""

    sn: str
    name: str
    firmware_version: str | None = None
    available: bool = True
    activity: str | None = None
    charge_state: str | None = None
    trigger_source: str | None = None
    power: bool | None = None
    boost_iq: bool | None = None
    dock_state: str | None = None
    battery: int | None = None
    suction_level: str | None = None
    clean_type: str | None = None
    clean_extent: str | None = None
    mop_level: str | None = None
    carpet_strategy: str | None = None
    clean_times: int | None = None
    mop_corner_clean: bool | None = None
    volume: int | None = None
    wifi_signal: int | None = None
    child_lock: bool | None = None
    multi_map: bool | None = None
    has_valid_map: bool | None = None
    clean_strategy_version: int | None = None
    side_brush_hours: int | None = None
    rolling_brush_hours: int | None = None
    filter_hours: int | None = None
    scraper_hours: int | None = None
    sensor_hours: int | None = None
    mop_hours: int | None = None
    dust_bag_hours: int | None = None
    raw_clean_param: str | None = None
    session_duration: int | None = None
    session_area: int | None = None
    lifetime_duration: int | None = None
    lifetime_area: int | None = None
    lifetime_clean_count: int | None = None
    fault_code: int | None = None

    def apply_dps(self, dps: dict[int, str]) -> bool:
        """Apply a dict of raw DPs to this state; returns True if anything changed."""
        changed = False

        if DP_WORK_STATUS in dps:
            fields = decode_raw_dp(dps[DP_WORK_STATUS])
            if fields is not None:
                activity, charge, trigger = _decode_work_status_fields(fields)
                if activity is not None and activity != self.activity:
                    self.activity = activity
                    changed = True
                if charge != self.charge_state:
                    self.charge_state = charge
                    changed = True
                if trigger is not None and trigger != self.trigger_source:
                    self.trigger_source = trigger
                    changed = True

        if DP_CLEAN_PARAM in dps:
            raw_cp = dps[DP_CLEAN_PARAM]
            if raw_cp != self.raw_clean_param:
                self.raw_clean_param = raw_cp
                changed = True
            ct, ce, ml = decode_clean_param(raw_cp)
            if ct is not None and ct != self.clean_type:
                self.clean_type = ct
                changed = True
            if ce is not None and ce != self.clean_extent:
                self.clean_extent = ce
                changed = True
            if ml is not None and ml != self.mop_level:
                self.mop_level = ml
                changed = True
            carpet, times, corner = decode_clean_param_extras(raw_cp)
            if carpet is not None and carpet != self.carpet_strategy:
                self.carpet_strategy = carpet
                changed = True
            if times is not None and times != self.clean_times:
                self.clean_times = times
                changed = True
            if corner is not None and corner != self.mop_corner_clean:
                self.mop_corner_clean = corner
                changed = True

        if DP_VOLUME in dps:
            try:
                vol = int(dps[DP_VOLUME])
                if 0 <= vol <= 100 and vol != self.volume:
                    self.volume = vol
                    changed = True
            except ValueError:
                pass

        if DP_CONSUMABLES in dps:
            for key, val in decode_consumables(dps[DP_CONSUMABLES]).items():
                if getattr(self, key) != val:
                    setattr(self, key, val)
                    changed = True

        if DP_SETTINGS in dps:
            for key, val in decode_unisetting(dps[DP_SETTINGS]).items():
                if getattr(self, key) != val:
                    setattr(self, key, val)
                    changed = True

        if DP_BATTERY in dps:
            try:
                bat = int(dps[DP_BATTERY])
                if 0 <= bat <= 100 and bat != self.battery:
                    self.battery = bat
                    changed = True
            except ValueError:
                pass

        if DP_SUCTION in dps:
            try:
                level = SUCTION_BY_ID.get(int(dps[DP_SUCTION]))
                if level is not None and level != self.suction_level:
                    self.suction_level = level
                    changed = True
            except ValueError:
                pass

        if DP_CLEAN_STATS in dps:
            stats = decode_clean_stats(dps[DP_CLEAN_STATS])
            for key, val in stats.items():
                if getattr(self, key) != val:
                    setattr(self, key, val)
                    changed = True

        if DP_POWER in dps:
            val = dps[DP_POWER].lower() in ("1", "true")
            if val != self.power:
                self.power = val
                changed = True

        if DP_BOOST_IQ in dps:
            val = dps[DP_BOOST_IQ].lower() in ("1", "true")
            if val != self.boost_iq:
                self.boost_iq = val
                changed = True

        if DP_DOCK in dps:
            dock = decode_dock_activity(dps[DP_DOCK])
            if dock is not None and dock != self.dock_state:
                self.dock_state = dock
                changed = True

        if DP_ERROR_CODE in dps:
            fault = decode_fault_code(dps[DP_ERROR_CODE])
            if fault is not None and fault != self.fault_code:
                self.fault_code = fault
                changed = True

        return changed
