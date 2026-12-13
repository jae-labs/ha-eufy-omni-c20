"""Offline behavior tests for the integration lifecycle, config flow, and HA entities."""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import sys
from dataclasses import dataclass
from enum import IntFlag, StrEnum, auto
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from custom_components.eufy_omni_c20.api.cloud import (
    C20DeviceInfo,
    EufyAuthError,
    EufyCloudError,
    EufySessionExpiredError,
    LoginResult,
)
from custom_components.eufy_omni_c20.api.codec import (
    C20State,
    RawDpWriter,
    decode_clean_param,
    decode_nested,
    decode_raw_dp,
)
from custom_components.eufy_omni_c20.const import (
    DEFAULT_COUNTRY,
    DOMAIN,
    DP_BATTERY,
    DP_BOOST_IQ,
    DP_CLEAN_PARAM,
    DP_DOCK,
    DP_LOCATE,
    DP_MODE_CTRL,
    DP_POWER,
    DP_SUCTION,
    PLATFORMS,
)

SERIAL = "TEST-C20"
EMAIL = "unit@example.invalid"
PASSWORD = "synthetic-password"


class AuthFailed(Exception):
    pass


class NotReady(Exception):
    pass


class HAError(Exception):
    pass


class UpdateFailed(Exception):
    pass


class ConfigEntry[T]:
    pass


class Flow:
    def __init_subclass__(cls, *, domain):
        super().__init_subclass__()
        cls.domain = domain

    async def async_set_unique_id(self, value):
        self.unique_id = value

    def _abort_if_unique_id_configured(self):
        pass

    def async_show_form(self, **fields):
        return {"type": "form", **fields}

    def async_create_entry(self, **fields):
        return {"type": "create_entry", **fields}

    def async_abort(self, **fields):
        return {"type": "abort", **fields}

    def async_update_reload_and_abort(self, entry, *, data_updates):
        self.hass.config_entries.async_update_entry(entry, data=data_updates)
        return self.async_abort(reason="reauth_successful")


class Coordinator[T]:
    def __init__(self, hass, _logger, *, name, update_interval):
        self.hass = hass
        self.name = name
        self.update_interval = update_interval
        self.data = None
        self.last_update_success = True

    def async_set_updated_data(self, data):
        self.data = data

    async def async_config_entry_first_refresh(self):
        self.async_set_updated_data(await self._async_update_data())


class CoordinatorEntity[T]:
    def __init__(self, coordinator):
        self.coordinator = coordinator

    @property
    def available(self):
        return self.coordinator.last_update_success


@dataclass(frozen=True, kw_only=True)
class Description:
    key: str
    name: str
    icon: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    native_unit_of_measurement: str | None = None
    entity_category: str | None = None
    entity_registry_enabled_default: bool = True


class Activity(StrEnum):
    CLEANING = "cleaning"
    DOCKED = "docked"
    PAUSED = "paused"
    RETURNING = "returning"
    IDLE = "idle"
    ERROR = "error"


class Features(IntFlag):
    STATE = auto()
    START = auto()
    PAUSE = auto()
    RETURN_HOME = auto()
    LOCATE = auto()
    FAN_SPEED = auto()


@pytest.fixture(scope="module")
def ha():
    """Provide only the HA boundary that the locked offline test suite uses."""
    package_name = "custom_components.eufy_omni_c20"
    module_names = set(sys.modules)
    with pytest.MonkeyPatch.context() as patch:
        def install(name, **attrs):
            module = ModuleType(name)
            vars(module).update(attrs)
            patch.setitem(sys.modules, name, module)

        for parent in ("homeassistant", "homeassistant.helpers", "homeassistant.components"):
            install(parent, __path__=[])
        install("homeassistant.config_entries", ConfigEntry=ConfigEntry, ConfigFlow=Flow, ConfigFlowResult=dict)
        install(
            "homeassistant.const",
            CONF_EMAIL="email", CONF_PASSWORD="password", PERCENTAGE="%",
            EntityCategory=SimpleNamespace(CONFIG="config", DIAGNOSTIC="diagnostic"),
            UnitOfArea=SimpleNamespace(SQUARE_METERS="m²"),
            UnitOfTime=SimpleNamespace(HOURS="h", SECONDS="s"),
        )
        install("homeassistant.core", HomeAssistant=object, callback=lambda fn: fn)
        install("homeassistant.exceptions", ConfigEntryAuthFailed=AuthFailed, ConfigEntryNotReady=NotReady, HomeAssistantError=HAError)
        install("homeassistant.helpers.aiohttp_client", async_get_clientsession=lambda hass: hass.session)
        install("homeassistant.helpers.device_registry", DeviceInfo=dict)
        install(
            "homeassistant.helpers.update_coordinator",
            DataUpdateCoordinator=Coordinator, CoordinatorEntity=CoordinatorEntity, UpdateFailed=UpdateFailed,
        )
        for name, cls in (
            ("button", "Button"), ("select", "Select"), ("binary_sensor", "BinarySensor"),
            ("sensor", "Sensor"), ("switch", "Switch"), ("vacuum", "StateVacuum"),
        ):
            attrs = {cls + "Entity": type(cls + "Entity", (), {})}
            attrs[cls + "EntityDescription"] = Description
            if name == "sensor":
                attrs.update(
                    SensorDeviceClass=SimpleNamespace(BATTERY="battery", DURATION="duration"),
                    SensorStateClass=SimpleNamespace(MEASUREMENT="measurement", TOTAL_INCREASING="total_increasing"),
                )
            if name == "vacuum":
                attrs.update(VacuumActivity=Activity, VacuumEntityFeature=Features)
            install(f"homeassistant.components.{name}", **attrs)

        # The project's existing conftest leaves the integration entrypoint unloaded.
        install("voluptuous", Schema=lambda value: value, Required=lambda name, **_: name, Optional=lambda name, **_: name)
        file = Path(__file__).resolve().parents[1] / "custom_components" / DOMAIN / "__init__.py"
        spec = importlib.util.spec_from_file_location(package_name, file)
        package = importlib.util.module_from_spec(spec)
        patch.setitem(sys.modules, package_name, package)
        spec.loader.exec_module(package)
        result = SimpleNamespace(package=package)
        for name in ("config_flow", "coordinator", "button", "select", "binary_sensor", "sensor", "switch", "vacuum"):
            setattr(result, name, importlib.import_module(f"{package_name}.{name}"))
        yield result
    for name in set(sys.modules) - module_names:
        if name.startswith(package_name + "."):
            sys.modules.pop(name)


@pytest.fixture
def hass():
    return SimpleNamespace(
        session=object(), loop=object(),
        config_entries=SimpleNamespace(
            async_get_entry=Mock(), async_update_entry=Mock(),
            async_unload_platforms=AsyncMock(), async_forward_entry_setups=AsyncMock(),
        ),
    )


@pytest.fixture
def entry():
    return SimpleNamespace(data={"email": EMAIL, "password": PASSWORD}, runtime_data=None)


@pytest.fixture
def cloud():
    return SimpleNamespace(
        logged_in=False,
        login=AsyncMock(return_value=LoginResult("ok")),
        solve_captcha=AsyncMock(),
        submit_verify_code=AsyncMock(),
        get_c20_devices=AsyncMock(return_value=[C20DeviceInfo(SERIAL, "Test C20", "T2280")]),
        get_mqtt_credentials=AsyncMock(return_value=object()),
        openudid="test-openudid",
        export_session=Mock(return_value={"token": "synthetic"}),
    )


@pytest.mark.parametrize(("logged_in", "exported", "updates"), [(False, True, 1), (False, False, 0), (True, True, 0)])
def test_setup_login_persistence_and_forwarding(ha, hass, entry, cloud, monkeypatch, logged_in, exported, updates):
    cloud.logged_in = logged_in
    if not exported:
        cloud.export_session.return_value = None
    create_cloud = Mock(return_value=cloud)
    coordinator = SimpleNamespace(async_config_entry_first_refresh=AsyncMock(), async_start_mqtt=AsyncMock())
    create_coordinator = Mock(return_value=coordinator)
    monkeypatch.setattr(ha.package, "EufyCloudClient", create_cloud)
    monkeypatch.setattr(ha.package, "EufyC20Coordinator", create_coordinator)
    assert asyncio.run(ha.package.async_setup_entry(hass, entry))
    create_cloud.assert_called_once_with(
        session=hass.session, email=EMAIL, password=PASSWORD, country=DEFAULT_COUNTRY,
        openudid=None, persisted_session=None,
    )
    assert cloud.login.await_count == int(not logged_in)
    assert hass.config_entries.async_update_entry.call_count == updates
    if updates:
        hass.config_entries.async_update_entry.assert_called_once_with(
            entry, data={**entry.data, "session": {"token": "synthetic"}},
        )
    create_coordinator.assert_called_once_with(hass, entry, cloud)
    coordinator.async_config_entry_first_refresh.assert_awaited_once()
    coordinator.async_start_mqtt.assert_awaited_once()
    assert entry.runtime_data is coordinator
    hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(entry, PLATFORMS)


@pytest.mark.parametrize(
    ("login_error", "result", "expected"),
    [
        (EufySessionExpiredError("expired"), None, AuthFailed),
        (EufyAuthError("invalid"), None, AuthFailed),
        (EufyCloudError("offline"), None, NotReady),
        (None, LoginResult("captcha"), AuthFailed),
    ],
)
def test_setup_maps_login_errors(ha, hass, entry, cloud, monkeypatch, login_error, result, expected):
    cloud.login.side_effect = login_error
    cloud.login.return_value = result
    monkeypatch.setattr(ha.package, "EufyCloudClient", Mock(return_value=cloud))
    with pytest.raises(expected):
        asyncio.run(ha.package.async_setup_entry(hass, entry))
    assert entry.runtime_data is None
    hass.config_entries.async_forward_entry_setups.assert_not_awaited()


@pytest.mark.parametrize("unloaded", [True, False])
def test_unload_only_shuts_down_after_platforms(ha, hass, entry, unloaded):
    entry.runtime_data = SimpleNamespace(async_shutdown=AsyncMock())
    hass.config_entries.async_unload_platforms.return_value = unloaded
    assert asyncio.run(ha.package.async_unload_entry(hass, entry)) is unloaded
    assert entry.runtime_data.async_shutdown.await_count == int(unloaded)


@pytest.fixture
def flow(ha, hass, cloud, monkeypatch):
    create_cloud = Mock(return_value=cloud)
    monkeypatch.setattr(ha.config_flow, "EufyCloudClient", create_cloud)
    flow = ha.config_flow.EufyC20ConfigFlow()
    flow.hass = hass
    return flow, create_cloud


@pytest.mark.parametrize(
    ("failure", "error"),
    [(EufyAuthError("invalid"), "invalid_auth"), (EufyCloudError("offline"), "cannot_connect"), (RuntimeError("boom"), "unknown")],
)
@pytest.mark.parametrize("reauthenticate", [False, True])
def test_login_forms_map_errors(flow, cloud, failure, error, reauthenticate):
    subject, _ = flow
    cloud.login.side_effect = failure
    if reauthenticate:
        result = asyncio.run(subject.async_step_reauth_confirm({"password": PASSWORD}))
        assert result["step_id"] == "reauth_confirm"
    else:
        result = asyncio.run(subject.async_step_user({"email": EMAIL, "password": PASSWORD}))
        assert result["step_id"] == "user"
    assert result["errors"] == {"base": error}


@pytest.mark.parametrize("count", [1, 2])
def test_login_creates_entry_with_normalized_identity(flow, cloud, count):
    subject, create_cloud = flow
    cloud.get_c20_devices.return_value *= count
    assert asyncio.run(subject.async_step_user())["step_id"] == "user"
    result = asyncio.run(subject.async_step_user({"email": " UNIT@example.invalid ", "password": PASSWORD, "country": " ie "}))
    create_cloud.assert_called_once_with(
        session=subject.hass.session, email="UNIT@example.invalid", password=PASSWORD, country="IE",
    )
    assert subject.unique_id == EMAIL
    assert result["type"] == "create_entry"
    assert result["title"] == ("Test C20" if count == 1 else "Eufy Omni C20 (UNIT@example.invalid)")
    assert result["data"]["openudid"] == "test-openudid"
    assert result["data"]["session"] == {"token": "synthetic"}


@pytest.mark.parametrize("discovery_error", [None, EufyCloudError("offline")])
def test_login_aborts_without_discoverable_devices(flow, cloud, discovery_error):
    subject, create_cloud = flow
    cloud.get_c20_devices.side_effect = discovery_error
    cloud.get_c20_devices.return_value = []
    result = asyncio.run(subject.async_step_user({"email": EMAIL, "password": PASSWORD, "country": " "}))
    assert result == {"type": "abort", "reason": "cannot_connect" if discovery_error else "no_c20_found"}
    assert create_cloud.call_args.kwargs["country"] == DEFAULT_COUNTRY


def test_captcha_then_two_factor_login(flow, cloud):
    subject, _ = flow
    cloud.login.return_value = LoginResult("captcha", "initial-test-image")
    cloud.solve_captcha.side_effect = [LoginResult("captcha", "updated-test-image", captcha_retry=True), LoginResult("2fa")]
    cloud.submit_verify_code.return_value = LoginResult("ok")

    first = asyncio.run(subject.async_step_user({"email": EMAIL, "password": PASSWORD}))
    assert first["step_id"] == "captcha"
    assert first["description_placeholders"]["captcha_image"] == "initial-test-image"
    retry = asyncio.run(subject.async_step_captcha({"captcha": " 111 "}))
    assert retry["errors"] == {"base": "invalid_captcha"}
    assert retry["description_placeholders"]["captcha_image"] == "updated-test-image"
    factor = asyncio.run(subject.async_step_captcha({"captcha": " 222 "}))
    assert factor["step_id"] == "two_factor"
    assert asyncio.run(subject.async_step_two_factor({"code": " 101010 "}))["type"] == "create_entry"
    assert cloud.solve_captcha.await_args_list == [call("111"), call("222")]
    cloud.submit_verify_code.assert_awaited_once_with("101010")


@pytest.mark.parametrize(("method", "field", "cloud_method", "auth_error"), [
    ("async_step_captcha", "captcha", "solve_captcha", "invalid_auth"),
    ("async_step_two_factor", "code", "submit_verify_code", "invalid_code"),
])
@pytest.mark.parametrize("network_error", [False, True])
def test_verification_forms_report_synthetic_errors(flow, cloud, method, field, cloud_method, auth_error, network_error):
    subject, _ = flow
    # A stale submission before a client exists is rendered as a form, not dispatched.
    assert asyncio.run(getattr(subject, method)({field: " 0 "}))["errors"] == {}
    cloud.login.return_value = LoginResult("captcha" if field == "captcha" else "2fa")
    asyncio.run(subject.async_step_user({"email": EMAIL, "password": PASSWORD}))
    handler = getattr(cloud, cloud_method)
    handler.side_effect = EufyCloudError("offline") if network_error else EufyAuthError("invalid")
    result = asyncio.run(getattr(subject, method)({field: " 0 "}))
    assert result["errors"] == {"base": "cannot_connect" if network_error else auth_error}
    handler.assert_awaited_once_with("0")


def test_reauth_updates_original_entry_without_inventory_lookup(flow, hass, entry, cloud):
    subject, _ = flow
    subject.context = {"entry_id": "test-existing"}
    hass.config_entries.async_get_entry.return_value = entry
    form = asyncio.run(subject.async_step_reauth(entry.data))
    assert form["description_placeholders"] == {"email": EMAIL}
    result = asyncio.run(subject.async_step_reauth_confirm({"password": "replacement"}))
    assert result == {"type": "abort", "reason": "reauth_successful"}
    hass.config_entries.async_get_entry.assert_called_once_with("test-existing")
    hass.config_entries.async_update_entry.assert_called_once_with(
        entry, data={"email": EMAIL, "password": "replacement", "country": DEFAULT_COUNTRY,
                     "openudid": "test-openudid", "session": {"token": "synthetic"}},
    )
    cloud.get_c20_devices.assert_not_awaited()


@pytest.fixture
def coordinator(ha, hass, entry, cloud):
    return ha.coordinator.EufyC20Coordinator(hass, entry, cloud)


def test_coordinator_refresh_reuses_state_and_persists_session(coordinator, cloud, hass, entry):
    old = C20State(sn=SERIAL, name="Old name", firmware_version="old")
    coordinator.data = {SERIAL: old, "removed": C20State(sn="removed", name="Removed")}
    cloud.get_c20_devices.return_value = [
        C20DeviceInfo(SERIAL, "New name", "T2280", initial_dps={DP_BATTERY: "73"}),
        C20DeviceInfo("NEW", "Second", "T2280", "new-fw"),
    ]
    refreshed = asyncio.run(coordinator._async_update_data())
    assert refreshed[SERIAL] is old
    assert old.name == "New name"
    assert old.firmware_version == "old"
    assert old.battery == 73
    assert refreshed["NEW"].firmware_version == "new-fw"
    assert "removed" not in refreshed
    data = {**entry.data, "openudid": "test-openudid", "session": {"token": "synthetic"}}
    hass.config_entries.async_update_entry.assert_called_once_with(entry, data=data)
    entry.data = data
    hass.config_entries.async_update_entry.reset_mock()
    asyncio.run(coordinator._async_update_data())
    hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.parametrize(
    ("failure", "expected"),
    [(EufySessionExpiredError("expired"), AuthFailed), (EufyCloudError("offline"), UpdateFailed)],
)
def test_refresh_reports_correct_ha_error(coordinator, cloud, failure, expected):
    cloud.get_c20_devices.side_effect = failure
    with pytest.raises(expected, match=str(failure)):
        asyncio.run(coordinator._async_update_data())


def test_mqtt_bridge_initialization_updates_only_known_devices_and_shutdown(ha, coordinator, hass, cloud, monkeypatch):
    client = SimpleNamespace(start=AsyncMock(), stop=AsyncMock(), connected=True, publish_dp=AsyncMock())
    create = Mock(return_value=client)
    monkeypatch.setattr(ha.coordinator, "EufyMqttClient", create)
    asyncio.run(coordinator.async_start_mqtt())
    cloud.get_mqtt_credentials.assert_not_awaited()
    state = C20State(sn=SERIAL, name="Test C20")
    coordinator.data = {SERIAL: state}
    asyncio.run(coordinator.async_start_mqtt())
    client.start.assert_awaited_once()
    args = create.call_args.kwargs
    assert args["loop"] is hass.loop
    assert args["device_sns"] == [SERIAL]
    assert args["credentials"] is cloud.get_mqtt_credentials.return_value
    before = coordinator.data
    args["on_dps"]("unknown", {DP_BATTERY: "72"})
    assert coordinator.data is before
    args["on_dps"](SERIAL, {DP_BATTERY: "72"})
    assert coordinator.data is not before
    assert state.battery == 72
    before = coordinator.data
    args["on_dps"](SERIAL, {DP_BATTERY: "72"})
    assert coordinator.data is before
    args["on_connection_change"](True)
    asyncio.run(coordinator.async_shutdown())
    asyncio.run(coordinator.async_shutdown())
    client.stop.assert_awaited_once()


@pytest.mark.parametrize("expired", [True, False])
def test_mqtt_credentials_fail_without_opening_client(coordinator, cloud, expired):
    coordinator.data = {SERIAL: C20State(sn=SERIAL, name="Test")}
    cloud.get_mqtt_credentials.side_effect = EufySessionExpiredError("expired") if expired else EufyCloudError("offline")
    if expired:
        with pytest.raises(AuthFailed, match="expired"):
            asyncio.run(coordinator.async_start_mqtt())
    else:
        asyncio.run(coordinator.async_start_mqtt())
    assert coordinator._mqtt is None


def test_robot_commands_send_expected_dp_values_and_sequential_methods(coordinator):
    send = AsyncMock()
    coordinator._mqtt = SimpleNamespace(connected=True, publish_dp=send)
    for method in (
        "async_start_cleaning", "async_resume_cleaning", "async_pause_cleaning",
        "async_return_to_dock", "async_locate", "async_empty_dust", "async_wash_mops", "async_dry_mops",
    ):
        asyncio.run(getattr(coordinator, method)(SERIAL))
    asyncio.run(coordinator.async_set_power(SERIAL, False))
    asyncio.run(coordinator.async_set_boost_iq(SERIAL, True))
    asyncio.run(coordinator.async_set_suction_level(SERIAL, "Turbo"))
    args = [c.args for c in send.await_args_list]
    assert all(sn == SERIAL for sn, _, _ in args)
    assert [dp for _, dp, _ in args] == [DP_MODE_CTRL] * 4 + [DP_LOCATE] + [DP_DOCK] * 3 + [DP_POWER, DP_BOOST_IQ, DP_SUCTION]
    assert [dict((field.field_id, field.int_value) for field in decode_raw_dp(value)).get(2) for _, _, value in args[:4]] == [112, 113, 114, 115]
    assert [decode_raw_dp(args[i][2])[0].int_value for i in [1, 2, 3]] == [14, 13, 6]
    assert args[4][2] is True and args[-3][2] is False and args[-2][2] is True
    assert args[-1][2] == 2


def test_publish_errors_and_unknown_suction(coordinator):
    with pytest.raises(HAError, match="connection is not active"):
        asyncio.run(coordinator.async_locate(SERIAL))
    coordinator._mqtt = SimpleNamespace(connected=False, publish_dp=AsyncMock())
    with pytest.raises(HAError, match="connection is not active"):
        asyncio.run(coordinator.async_locate(SERIAL))
    with pytest.raises(HAError, match="Unsupported suction"):
        asyncio.run(coordinator.async_set_suction_level(SERIAL, "unsupported"))
    coordinator._mqtt.publish_dp.assert_not_awaited()
    coordinator._mqtt.connected = True
    coordinator._mqtt.publish_dp.side_effect = ConnectionError("broken transport")
    with pytest.raises(HAError, match="broken transport"):
        asyncio.run(coordinator.async_locate(SERIAL))


def _settings():
    body = RawDpWriter().write_bytes(1, b"\x08\x02").write_bytes(2, b"\x08\x01").write_bytes(3, b"").write_bytes(4, b"\x08\x02\x10\x01")
    return RawDpWriter().write_bytes(1, body.to_bytes()).finish()


def test_clean_parameter_changes_preserve_reported_settings_and_refuse_invalid_writes(coordinator):
    sn = SERIAL
    publish = AsyncMock()
    coordinator._mqtt = SimpleNamespace(connected=True, publish_dp=publish)
    with pytest.raises(HAError, match="device not found"):
        asyncio.run(coordinator.async_set_clean_param(sn, clean_type="mop"))
    state = C20State(sn=sn, name="Test")
    coordinator.data = {sn: state}
    with pytest.raises(HAError, match="Wait for the robot"):
        asyncio.run(coordinator.async_set_clean_param(sn, clean_type="mop"))
    state.apply_dps({DP_CLEAN_PARAM: _settings()})
    asyncio.run(coordinator.async_set_clean_param(sn))
    publish.assert_not_awaited()
    for changes, expected in (
        ({"mop_level": "middle"}, ("sweepAndMop", "normal", "middle")),
        ({"clean_type": "mop"}, ("mop", "normal", "high")),
        ({"clean_extent": "quick"}, ("sweepAndMop", "quick", "high")),
    ):
        asyncio.run(coordinator.async_set_clean_param(sn, **changes))
        assert publish.await_args.args[:2] == (sn, DP_CLEAN_PARAM)
        assert decode_clean_param(publish.await_args.args[2]) == expected
        if "mop_level" in changes:
            outer = decode_raw_dp(publish.await_args.args[2])
            assert outer is not None and outer[0].body is not None
            inner = decode_nested(outer[0].body)
            assert inner is not None
            fields = {field.field_id: field for field in inner}
            assert fields[2].body == b"\x08\x01"
            mop = decode_nested(fields[4].body)
            assert mop is not None
            assert {field.field_id: field.int_value for field in mop}[2] == 1
        assert state.raw_clean_param == _settings()
    state.clean_type = "sweep"
    with pytest.raises(HAError, match="mopping mode"):
        asyncio.run(coordinator.async_set_clean_param(sn, mop_level="low"))
    state.raw_clean_param = "invalid"
    with pytest.raises(HAError):
        asyncio.run(coordinator.async_set_clean_param(sn, clean_type="mop"))
    assert publish.await_count == 3


def test_concurrent_clean_settings_use_latest_report(coordinator):
    """An in-flight settings write must not race a second write for that device."""
    async def scenario():
        state = C20State(sn=SERIAL, name="Test")
        state.apply_dps({DP_CLEAN_PARAM: _settings()})
        coordinator.data = {SERIAL: state}
        first_started = asyncio.Event()
        second_started = asyncio.Event()
        release_first = asyncio.Event()
        published = []

        async def publish(sn, dp, value):
            assert (sn, dp) == (SERIAL, DP_CLEAN_PARAM)
            published.append(decode_clean_param(value))
            if len(published) == 1:
                first_started.set()
                await release_first.wait()
                # Simulate the robot confirming the first change before the publish returns.
                state.apply_dps({DP_CLEAN_PARAM: value})

        coordinator._mqtt = SimpleNamespace(connected=True, publish_dp=publish)

        async def second_write():
            second_started.set()
            await coordinator.async_set_clean_param(SERIAL, clean_extent="quick")

        async with asyncio.timeout(2):
            first = asyncio.create_task(coordinator.async_set_clean_param(SERIAL, mop_level="middle"))
            await first_started.wait()
            second = asyncio.create_task(second_write())
            try:
                await second_started.wait()
                assert published == [("sweepAndMop", "normal", "middle")]
            finally:
                release_first.set()
                await asyncio.gather(first, second)

        assert published == [
            ("sweepAndMop", "normal", "middle"),
            ("sweepAndMop", "quick", "middle"),
        ]

    asyncio.run(scenario())


def _entities(ha, coordinator, hass):
    all_platforms = {}
    entry = SimpleNamespace(runtime_data=coordinator)
    for platform in PLATFORMS:
        collection = []
        asyncio.run(getattr(ha, platform).async_setup_entry(hass, entry, collection.extend))
        all_platforms[platform] = collection
    return all_platforms


def test_entities_registered_with_device_identity_and_safe_unknown_state(ha, coordinator, hass):
    assert all(not items for items in _entities(ha, coordinator, hass).values())
    state = C20State(sn=SERIAL, name="Test C20", firmware_version="v-test", available=False)
    coordinator.data = {SERIAL: state}
    platforms = _entities(ha, coordinator, hass)
    all_entities = [e for items in platforms.values() for e in items]
    assert len({e._attr_unique_id for e in all_entities}) == len(all_entities)
    assert len(platforms["vacuum"]) == 1
    assert len(platforms["button"]) == 8
    assert len(platforms["select"]) == 4
    vacuum = platforms["vacuum"][0]
    assert vacuum.device_info == {
        "identifiers": {(DOMAIN, SERIAL)}, "manufacturer": "eufy", "model": "Omni C20 (T2280)",
        "name": "Test C20", "sw_version": "v-test", "serial_number": SERIAL,
    }
    assert not vacuum.available
    state.available = True
    state.apply_dps({DP_BATTERY: "70"})
    assert vacuum.available
    coordinator.last_update_success = False
    assert not vacuum.available
    coordinator.last_update_success = True
    expected_sensors = {
        "battery": 70, "charge_state": "charging", "dock_state": "emptying",
        "trigger_source": "manual", "session_duration": 82, "session_area": 14,
        "lifetime_duration": 1001, "lifetime_area": 140, "lifetime_clean_count": 8,
        "fault_code": 0, "wifi_signal": -53, "volume": 34, "carpet_strategy": "boost",
        "clean_times": 2, "clean_strategy_version": 7, "dust_bag_hours": 22,
        "filter_hours": 27, "mop_hours": 45, "rolling_brush_hours": 67,
        "side_brush_hours": 89, "scraper_hours": 33, "sensor_hours": 71,
    }
    for key, value in expected_sensors.items():
        setattr(state, key, value)
    assert {e.entity_description.key: e.native_value for e in platforms["sensor"]} == expected_sensors
    state.has_valid_map, state.mop_corner_clean, state.child_lock, state.multi_map = True, False, True, None
    assert {e.entity_description.key: e.is_on for e in platforms["binary_sensor"]} == {
        "has_valid_map": True, "mop_corner_clean": False, "child_lock": True, "multi_map": None,
    }
    coordinator.data = None
    assert vacuum.device_info["name"] == "Eufy Omni C20" and not vacuum.available
    assert vacuum.activity is None and vacuum.fan_speed is None
    assert all(e.current_option is None for e in platforms["select"])
    assert all(e.native_value is None for e in platforms["sensor"])
    assert all(e.is_on is None for name in ("switch", "binary_sensor") for e in platforms[name])



@pytest.mark.parametrize("percentage", [0, 100])
def test_registered_battery_sensor_displays_valid_charge_endpoints(ha, coordinator, hass, percentage):
    state = C20State(sn=SERIAL, name="Test C20")
    coordinator.data = {SERIAL: state}
    entities = []
    entry = SimpleNamespace(runtime_data=coordinator)
    asyncio.run(ha.sensor.async_setup_entry(hass, entry, entities.extend))
    battery = next(entity for entity in entities if entity.entity_description.key == "battery")

    assert battery.native_value is None
    state.apply_dps({DP_BATTERY: str(percentage)})
    assert battery.native_value == percentage


def test_cleaning_sensor_metadata_distinguishes_sessions_from_lifetime_totals(ha, coordinator, hass):
    coordinator.data = {SERIAL: C20State(sn=SERIAL, name="Test C20")}
    sensors = {
        entity.entity_description.key: entity.entity_description
        for entity in _entities(ha, coordinator, hass)["sensor"]
    }
    # Home Assistant uses these classes for long-term averages vs. accumulated totals.
    expected = {
        "session_duration": ("measurement", "s"),
        "session_area": ("measurement", "m²"),
        "lifetime_duration": ("total_increasing", "s"),
        "lifetime_area": ("total_increasing", "m²"),
        "lifetime_clean_count": ("total_increasing", None),
        # Maintenance counters track accumulated hours, not one cleaning session.
        "dust_bag_hours": ("total_increasing", "h"),
        "filter_hours": ("total_increasing", "h"),
        "mop_hours": ("total_increasing", "h"),
        "rolling_brush_hours": ("total_increasing", "h"),
        "side_brush_hours": ("total_increasing", "h"),
        "scraper_hours": ("total_increasing", "h"),
        "sensor_hours": ("total_increasing", "h"),
    }
    assert {
        key: (sensors[key].state_class, sensors[key].native_unit_of_measurement)
        for key in expected
    } == expected


def test_entity_controls_dispatch_only_allowed_options(ha, coordinator, hass, monkeypatch):
    state = C20State(sn=SERIAL, name="Test")
    coordinator.data = {SERIAL: state}
    entities = _entities(ha, coordinator, hass)
    commands = {name: AsyncMock() for name in (
        "start_cleaning", "resume_cleaning", "pause_cleaning", "return_to_dock", "locate",
        "empty_dust", "wash_mops", "dry_mops", "set_power", "set_boost_iq", "set_suction_level", "set_clean_param",
    )}
    for name, fn in commands.items():
        monkeypatch.setattr(coordinator, "async_" + name, fn)
    vacuum = entities["vacuum"][0]
    assert vacuum.activity is None
    state.activity = "paused"
    state.suction_level = "Quiet"
    assert vacuum.activity is Activity.PAUSED and vacuum.fan_speed == "Quiet"
    asyncio.run(vacuum.async_start())
    state.activity = "docked"
    asyncio.run(vacuum.async_start())
    asyncio.run(vacuum.async_pause())
    asyncio.run(vacuum.async_return_to_base())
    asyncio.run(vacuum.async_locate())
    asyncio.run(vacuum.async_set_fan_speed("Turbo"))
    for button in entities["button"]:
        asyncio.run(button.async_press())
    for name in ("resume_cleaning", "start_cleaning", "pause_cleaning", "return_to_dock", "locate"):
        assert commands[name].await_args_list == [call(SERIAL), call(SERIAL)]
    for name in ("empty_dust", "wash_mops", "dry_mops"):
        commands[name].assert_awaited_once_with(SERIAL)
    for switch in entities["switch"]:
        setattr(state, switch.entity_description.key, False)
        assert switch.is_on is False
        asyncio.run(switch.async_turn_on())
        asyncio.run(switch.async_turn_off())
    for name in ("set_power", "set_boost_iq"):
        assert commands[name].await_args_list == [call(SERIAL, True), call(SERIAL, False)]
    suction, mode, flow, intensity = entities["select"]
    assert suction.current_option == "Quiet"
    state.suction_level = "unknown"
    assert suction.current_option is None
    asyncio.run(suction.async_select_option("Standard"))
    assert commands["set_suction_level"].await_args_list == [call(SERIAL, "Turbo"), call(SERIAL, "Standard")]
    state.apply_dps({DP_CLEAN_PARAM: _settings()})
    assert [e.current_option for e in (mode, flow, intensity)] == ["Vacuum and mop", "High", "Normal"]
    asyncio.run(mode.async_select_option("Mop only"))
    asyncio.run(flow.async_select_option("Medium"))
    asyncio.run(intensity.async_select_option("Quick"))
    assert commands["set_clean_param"].await_args_list == [
        call(SERIAL, clean_type="mop"), call(SERIAL, mop_level="middle"), call(SERIAL, clean_extent="quick"),
    ]
    for entity in entities["select"]:
        with pytest.raises(HAError, match="Invalid"):
            asyncio.run(entity.async_select_option("invalid"))
