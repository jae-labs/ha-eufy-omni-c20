"""Config flow for Eufy Omni C20 (T2280), including Captcha and 2FA."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api.cloud import EufyAuthError, EufyCloudClient, EufyCloudError, LoginResult
from .const import CONF_COUNTRY, CONF_OPENUDID, CONF_SESSION, DEFAULT_COUNTRY, DOMAIN

_LOGGER = logging.getLogger(__name__)

CONF_CAPTCHA = "captcha"
CONF_CODE = "code"


class EufyC20ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Eufy Omni C20."""

    VERSION = 1

    def __init__(self) -> None:
        self._email: str = ""
        self._password: str = ""
        self._country: str = DEFAULT_COUNTRY
        self._client: EufyCloudClient | None = None
        self._captcha_image: str = ""
        self._reauth_entry: ConfigEntry | None = None

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start re-authentication when the saved Eufy session expires or is kicked."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        self._email = str(entry_data.get(CONF_EMAIL, ""))
        self._country = str(entry_data.get(CONF_COUNTRY, DEFAULT_COUNTRY))
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm credentials and re-authenticate with a fresh openudid."""
        errors: dict[str, str] = {}

        if user_input is not None:
            self._password = user_input[CONF_PASSWORD]
            self._client = EufyCloudClient(
                session=async_get_clientsession(self.hass),
                email=self._email,
                password=self._password,
                country=self._country,
            )
            try:
                result = await self._client.login()
            except EufyAuthError:
                errors["base"] = "invalid_auth"
            except EufyCloudError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error during Eufy reauth")
                errors["base"] = "unknown"
            else:
                return await self._handle_login_result(result)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={"email": self._email},
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial credentials step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            self._email = user_input[CONF_EMAIL].strip()
            self._password = user_input[CONF_PASSWORD]
            self._country = (
                user_input.get(CONF_COUNTRY, DEFAULT_COUNTRY).strip().upper()
                or DEFAULT_COUNTRY
            )

            self._client = EufyCloudClient(
                session=async_get_clientsession(self.hass),
                email=self._email,
                password=self._password,
                country=self._country,
            )

            try:
                result = await self._client.login()
            except EufyAuthError:
                errors["base"] = "invalid_auth"
            except EufyCloudError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error during Eufy login")
                errors["base"] = "unknown"
            else:
                return await self._handle_login_result(result)

        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL, default=self._email): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Optional(CONF_COUNTRY, default=self._country): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_captcha(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a Eufy captcha challenge."""
        errors: dict[str, str] = {}

        if user_input is not None and self._client is not None:
            try:
                result = await self._client.solve_captcha(
                    user_input[CONF_CAPTCHA].strip()
                )
            except EufyAuthError:
                errors["base"] = "invalid_auth"
            except EufyCloudError:
                errors["base"] = "cannot_connect"
            else:
                if result.status == "captcha" and result.captcha_retry:
                    self._captcha_image = result.captcha_image or ""
                    errors["base"] = "invalid_captcha"
                else:
                    return await self._handle_login_result(result)

        return self.async_show_form(
            step_id="captcha",
            data_schema=vol.Schema({vol.Required(CONF_CAPTCHA): str}),
            description_placeholders={"captcha_image": self._captcha_image},
            errors=errors,
        )

    async def async_step_two_factor(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a Eufy 2FA verification code."""
        errors: dict[str, str] = {}

        if user_input is not None and self._client is not None:
            try:
                result = await self._client.submit_verify_code(
                    user_input[CONF_CODE].strip()
                )
            except EufyAuthError:
                errors["base"] = "invalid_code"
            except EufyCloudError:
                errors["base"] = "cannot_connect"
            else:
                return await self._handle_login_result(result)

        return self.async_show_form(
            step_id="two_factor",
            data_schema=vol.Schema({vol.Required(CONF_CODE): str}),
            errors=errors,
        )

    async def _handle_login_result(self, result: LoginResult) -> ConfigFlowResult:
        if result.status == "captcha":
            self._captcha_image = result.captcha_image or ""
            return await self.async_step_captcha()
        if result.status == "2fa":
            return await self.async_step_two_factor()

        assert self._client is not None
        new_data = {
            CONF_EMAIL: self._email,
            CONF_PASSWORD: self._password,
            CONF_COUNTRY: self._country,
            CONF_OPENUDID: self._client.openudid,
            CONF_SESSION: self._client.export_session(),
        }

        if self._reauth_entry is not None:
            return self.async_update_reload_and_abort(
                self._reauth_entry,
                data_updates=new_data,
            )

        try:
            devices = await self._client.get_c20_devices()
        except EufyCloudError:
            return self.async_abort(reason="cannot_connect")

        if not devices:
            return self.async_abort(reason="no_c20_found")

        await self.async_set_unique_id(self._email.lower())
        self._abort_if_unique_id_configured()

        title = devices[0].name if len(devices) == 1 else f"Eufy Omni C20 ({self._email})"
        return self.async_create_entry(title=title, data=new_data)
