"""Eufy mega (Anker AIoT) HTTPS client for Passport auth, C20 discovery, and MQTT creds."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from ..const import (
    DEFAULT_APP_NAME,
    DEFAULT_APP_VERSION,
    DEFAULT_COUNTRY,
    DEFAULT_OS_VERSION,
    DEFAULT_PHONE_MODEL,
    MODEL_C20,
)
from .crypto import (
    SessionKey,
    decrypt_body,
    encrypt_body,
    encrypt_login_password,
    finish_key_exchange,
    gen_id,
    gtoken,
    now_sec,
    prepare_key_exchange,
    sign_request,
)

_LOGGER = logging.getLogger(__name__)

CODE_IDENTITY_KEY_STALE = 4404
CODE_SIGNATURE_INVALID = 4416
CODE_PROBE_RETRY = 10000
CODE_SESSION_KICKED = 26084
CODE_CAPTCHA_REQUIRED = 100032
CODE_CAPTCHA_WRONG = 100033

_TOKEN_REJECTED_RE = re.compile(
    r"user_id is empty|invalid[^,]*\btoken\b|\btoken\b[^,]*(expired|error|not exist)"
    r"|kicked|(?:\btoken\b|\bsession\b)[^,]*does not exist|unauthor",
    re.IGNORECASE,
)


class EufyCloudError(Exception):
    """Base error from the Eufy mega cloud API."""

    def __init__(
        self,
        message: str,
        *,
        code: int | None = None,
        status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class EufyAuthError(EufyCloudError):
    """Authentication or session failure."""


class EufySessionExpiredError(EufyAuthError):
    """Persisted or active session token is no longer valid."""


@dataclass
class LoginResult:
    """Outcome of a login / captcha / 2FA step."""

    status: str  # "ok", "captcha", "2fa"
    captcha_image: str | None = None
    captcha_retry: bool = False


@dataclass
class MqttCredentials:
    """Per-user mutual-TLS MQTT credentials from get_user_mqtt_info."""

    endpoint_addr: str
    endpoint_port: int
    certificate_pem: str
    private_key: str
    ca_pem: str
    thing_name: str
    user_id: str


@dataclass
class C20DeviceInfo:
    """Discovered Eufy Omni C20 (T2280) device record."""

    sn: str
    name: str
    model: str
    firmware_version: str | None = None
    initial_dps: dict[int, str] = field(default_factory=dict)


def _parse_maybe_json(text: str) -> Any:
    if not text:
        return ""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _token_rejected(code: int | None, msg: str | None) -> bool:
    return code == CODE_SESSION_KICKED or bool(_TOKEN_REJECTED_RE.search(msg or ""))


class EufyCloudClient:
    """Minimal Eufy mega HTTPS client focused on Omni C20 (T2280)."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
        country: str = DEFAULT_COUNTRY,
        *,
        openudid: str | None = None,
        persisted_session: dict[str, Any] | None = None,
    ) -> None:
        self._http = session
        self._email = email
        self._password = password
        self._country = country.upper()
        self._openudid = openudid or gen_id()[:16]
        self._region = "us-pr"
        self._bootstrap_domain: str | None = None
        self._session_key: SessionKey | None = None
        self._user_id: str | None = None
        self._account_user_id: str | None = None
        self._auth_token: str | None = None
        self._token_expires_at: int = 0
        self._pending_captcha_id: str | None = None
        self._pending_2fa: bool = False
        self._logging_in: bool = False
        self._content_type_by_host: dict[str, str] = {}

        if persisted_session:
            self.load_session(persisted_session)

    @property
    def openudid(self) -> str:
        return self._openudid

    @property
    def user_id(self) -> str:
        return self._account_user_id or self._user_id or ""

    @property
    def logged_in(self) -> bool:
        return bool(self._auth_token and self._session_key and not self._pending_2fa)

    def export_session(self) -> dict[str, Any] | None:
        """Serialize the active session for persistence in ConfigEntry."""
        if not self.logged_in or not self._session_key:
            return None
        return {
            "user_id": self._user_id,
            "account_user_id": self._account_user_id or self._user_id,
            "auth_token": self._auth_token,
            "region": self._region,
            "country": self._country,
            "openudid": self._openudid,
            "key_ident": self._session_key.key_ident,
            "share_key": self._session_key.share_key,
            "token_expires_at": self._token_expires_at,
        }

    def load_session(self, data: dict[str, Any]) -> bool:
        """Restore a persisted session if it matches country and is not expired."""
        if not isinstance(data, dict):
            return False
        if (
            data.get("country")
            and str(data["country"]).upper() != self._country
        ):
            return False
        expires_at = int(data.get("token_expires_at") or 0)
        if expires_at and expires_at <= time.time() + 300:
            return False
        token = data.get("auth_token")
        key_ident = data.get("key_ident")
        share_key = data.get("share_key")
        user_id = data.get("user_id")
        if not (token and key_ident and share_key and user_id):
            return False
        self._user_id = str(user_id)
        self._account_user_id = str(data.get("account_user_id") or user_id)
        self._auth_token = str(token)
        self._region = str(data.get("region") or "us-pr")
        if data.get("openudid"):
            self._openudid = str(data["openudid"])
        self._token_expires_at = expires_at
        self._session_key = SessionKey(
            key_ident=str(key_ident),
            share_key=str(share_key),
            created_at=time.time(),
        )
        self._pending_2fa = False
        return True

    def clear_session(self) -> None:
        """Clear in-memory authentication state."""
        self._user_id = None
        self._account_user_id = None
        self._auth_token = None
        self._session_key = None
        self._pending_captcha_id = None
        self._pending_2fa = False

    def _base_headers(self) -> dict[str, str]:
        return {
            "app-name": DEFAULT_APP_NAME,
            "app-version": DEFAULT_APP_VERSION,
            "app_version": DEFAULT_APP_VERSION,
            "os-type": "android",
            "os_type": "android",
            "os-version": DEFAULT_OS_VERSION,
            "os_version": DEFAULT_OS_VERSION,
            "phone-model": DEFAULT_PHONE_MODEL,
            "phone_model": DEFAULT_PHONE_MODEL,
            "model-type": "PHONE",
            "country": self._country,
            "ab_code": self._country,
            "openudid": self._openudid,
            "language": "en",
            "test-flag": "false",
            "user-agent": "ktor-client",
            "accept": "application/json",
            "accept-charset": "UTF-8",
        }

    def _auth_headers(self) -> dict[str, str]:
        if not self._auth_token:
            return {}
        return {
            "x-auth-token": self._auth_token,
            "authorization": self._auth_token,
            "gtoken": gtoken(self.user_id),
        }

    async def _http_post(
        self, url: str, body: str | dict[str, Any], headers: dict[str, str]
    ) -> tuple[int, Any]:
        payload = body if isinstance(body, str) else json.dumps(body)
        timeout = aiohttp.ClientTimeout(total=20)
        async with self._http.post(
            url, data=payload, headers=headers, timeout=timeout
        ) as resp:
            text = await resp.text()
            return resp.status, _parse_maybe_json(text)

    async def estimate_domain(self) -> None:
        """Discover the account's regional shard (eu-pr vs us-pr)."""
        url = f"https://mega-{self._region}.eufy.com/passport/estimate_domain"
        headers = {**self._base_headers(), "content-type": "application/json"}
        _, data = await self._http_post(
            url, {"ab": self._country.lower(), "mode": 1}, headers
        )
        inner = data.get("data", {}) if isinstance(data, dict) else {}
        if not isinstance(inner, dict):
            inner = {}
        domain = str(
            inner.get("domain")
            or inner.get("host")
            or inner.get("server_secret_info")
            or ""
        )
        blob = json.dumps(inner)
        if "-eu-" in blob or "-eu-" in domain:
            self._region = "eu-pr"
        elif "-us-" in blob or "-us-" in domain:
            self._region = "us-pr"
        if domain and not domain.startswith("mega-"):
            self._bootstrap_domain = domain

    async def ensure_session_key(self, *, force: bool = False) -> SessionKey:
        """Ensure an active ECDH session key for the *.eufy.com gateway."""
        if (
            not force
            and self._session_key
            and time.time() - self._session_key.created_at < 12 * 3600
        ):
            return self._session_key

        host = self._bootstrap_domain or f"app-openapi-{self._region}.eufy.com"
        prep = prepare_key_exchange()
        headers = {
            **self._base_headers(),
            **prep.headers,
            **self._auth_headers(),
            "content-type": "application/json",
        }
        status, data = await self._http_post(
            f"https://{host}/openapi/oauth/key/exchange",
            {"client_public_key": prep.encrypted_client_public_key},
            headers,
        )
        if (
            status != 200
            or not isinstance(data, dict)
            or data.get("code") != 0
            or not isinstance(data.get("data"), dict)
            or not data["data"].get("server_public_key")
        ):
            msg = data.get("msg") if isinstance(data, dict) else str(data)[:160]
            code = data.get("code") if isinstance(data, dict) else None
            raise EufyCloudError(
                f"key/exchange failed ({status}/{code}): {msg}",
                code=code,
                status=status,
            )

        self._session_key = finish_key_exchange(
            prep, str(data["data"]["server_public_key"])
        )
        return self._session_key

    async def post_signed(
        self,
        host: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        authed: bool = True,
        header_overrides: dict[str, str] | None = None,
        _retried_identity: bool = False,
        _retried_reauth: bool = False,
    ) -> Any:
        """Send an algo_ecdh encrypted and signed POST request."""
        entry = await self.ensure_session_key()
        enc_body = encrypt_body(json.dumps(body or {}), entry.share_key)

        cached_ct = self._content_type_by_host.get(host)
        wants_text = "/passport/" in path
        preferred = cached_ct or ("text/plain" if wants_text else "application/json")
        order = (
            ("text/plain", "application/json")
            if preferred == "text/plain"
            else ("application/json", "text/plain")
        )

        last_status: int | None = None
        last_code: int | None = None
        last_msg: str = ""

        for content_type in order:
            ts = now_sec()
            once = gen_id()
            headers = {
                **self._base_headers(),
                "content-type": content_type,
                "x-encryption-info": "algo_ecdh",
                "x-key-ident": entry.key_ident,
                "x-request-ts": ts,
                "x-request-once": once,
                "x-signature": sign_request(entry.share_key, ts, once, enc_body),
                "x-replay-info": "replay",
                **(header_overrides or {}),
            }
            if authed:
                headers.update(self._auth_headers())

            status, data = await self._http_post(
                f"https://{host}{path}", enc_body, headers
            )
            env = data if isinstance(data, dict) else {}
            code = env.get("code") if isinstance(env.get("code"), int) else None
            if status == 200 and code == 0:
                self._content_type_by_host[host] = content_type
                payload = env.get("data")
                if isinstance(payload, str) and payload:
                    pt = decrypt_body(payload, entry.share_key).decode("utf-8")
                    return _parse_maybe_json(pt)
                return payload

            detail = str(env.get("msg") or str(data)[:200])
            last_status, last_code, last_msg = status, code, detail
            retryable = (
                (status == 403 and code == CODE_SIGNATURE_INVALID)
                or code == CODE_PROBE_RETRY
                or status == 400
            )
            if not retryable:
                break

        identity_err = authed and (
            last_code == CODE_IDENTITY_KEY_STALE
            or "identity error" in last_msg.lower()
        )
        if identity_err and not _retried_identity and self._auth_token:
            _LOGGER.debug("Identity key stale on %s, re-exchanging session key", path)
            try:
                await self.ensure_session_key(force=True)
            except EufyCloudError as err:
                self.clear_session()
                raise EufySessionExpiredError(
                    f"{path} failed (key re-exchange rejected): {last_msg}",
                    code=last_code,
                    status=last_status,
                ) from err
            return await self.post_signed(
                host,
                path,
                body,
                authed=authed,
                header_overrides=header_overrides,
                _retried_identity=True,
                _retried_reauth=_retried_reauth,
            )

        if (identity_err and _retried_identity) or (
            authed and last_status == 401 and _token_rejected(last_code, last_msg)
        ):
            self.clear_session()
            if (
                authed
                and not _retried_reauth
                and not self._logging_in
                and self._email
                and self._password
            ):
                _LOGGER.debug(
                    "Session rejected on %s (%s/%s); attempting silent re-login",
                    path,
                    last_status,
                    last_code,
                )
                try:
                    relogin = await self.login()
                except EufyCloudError:
                    relogin = None
                if relogin and relogin.status == "ok":
                    return await self.post_signed(
                        host,
                        path,
                        body,
                        authed=authed,
                        header_overrides=header_overrides,
                        _retried_identity=False,
                        _retried_reauth=True,
                    )
            raise EufySessionExpiredError(
                f"{path} failed ({last_status}/{last_code}): {last_msg}",
                code=last_code,
                status=last_status,
            )

        raise EufyCloudError(
            f"{path} failed ({last_status}/{last_code}): {last_msg}",
            code=last_code,
            status=last_status,
        )

    async def post_service(
        self,
        service: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        header_overrides: dict[str, str] | None = None,
    ) -> Any:
        """Send an authenticated POST to app-{service}-{region}.eufy.com."""
        return await self.post_signed(
            f"app-{service}-{self._region}.eufy.com",
            path,
            body,
            authed=True,
            header_overrides=header_overrides,
        )

    def _login_body(
        self,
        *,
        verify_code: str = "",
        captcha_id: str = "",
        answer: str = "",
    ) -> dict[str, Any]:
        client_pub_hex, enc_password = encrypt_login_password(self._password)
        base: dict[str, Any] = {
            "email": self._email,
            "password": enc_password,
            "ab": self._country,
            "client_secret_info": {"public_key": client_pub_hex},
        }
        if verify_code:
            return {**base, "verify_code": verify_code, "login_id": ""}
        return {
            **base,
            "answer": answer,
            "captcha_id": captcha_id,
            "verify_code": "",
            "login_id": "",
        }

    async def _generate_captcha(self) -> tuple[str, str]:
        res = await self.post_signed(
            f"app-passport-{self._region}.eufy.com",
            "/passport/generate/captcha",
            {},
            authed=False,
        )
        return str(res["captcha_id"]), str(res["item"])

    async def _send_verify_code(self, message_type: int = 2) -> None:
        await self.post_signed(
            f"app-push-{self._region}.eufy.com",
            "/app/sendmsg/verify_code",
            {
                "biz_type": 1004,
                "message_type": message_type,
                "transaction": str(int(time.time() * 1000)),
            },
            authed=True,
        )

    async def _attempt_login(
        self, body: dict[str, Any], message_type: int = 2
    ) -> LoginResult:
        self._logging_in = True
        try:
            return await self._login_round_trip(body, message_type)
        finally:
            self._logging_in = False

    async def _login_round_trip(
        self, body: dict[str, Any], message_type: int = 2
    ) -> LoginResult:
        await self.estimate_domain()
        await self.ensure_session_key()
        passport_host = f"app-passport-{self._region}.eufy.com"
        is_verify = bool(body.get("verify_code"))

        try:
            res = await self.post_signed(
                passport_host,
                "/passport/login",
                body,
                authed=bool(self._auth_token),
            )
        except EufyCloudError as err:
            if err.code in (CODE_CAPTCHA_REQUIRED, CODE_CAPTCHA_WRONG):
                captcha_id, image = await self._generate_captcha()
                self._pending_captcha_id = captcha_id
                return LoginResult(
                    status="captcha",
                    captcha_image=image,
                    captcha_retry=(err.code == CODE_CAPTCHA_WRONG),
                )
            raise EufyAuthError(
                str(err), code=err.code, status=err.status
            ) from err

        if not isinstance(res, dict):
            raise EufyAuthError("Login returned unexpected payload")

        user_id = res.get("ap_cloud_user_id") or res.get("user_id") or res.get("userId")
        account_user_id = res.get("user_id") or res.get("userId") or user_id
        auth_token = res.get("auth_token") or res.get("token")
        if not user_id or not auth_token:
            raise EufyAuthError("Login response did not contain a session token")

        fa_info = res.get("fa_info")
        two_factor_pending = isinstance(fa_info, dict) and bool(fa_info.get("info"))

        if not is_verify and two_factor_pending:
            self._user_id = str(user_id)
            self._account_user_id = str(account_user_id)
            self._auth_token = str(auth_token)
            self._pending_captcha_id = None
            self._pending_2fa = True
            await self._send_verify_code(message_type)
            return LoginResult(status="2fa")

        self._user_id = str(user_id)
        self._account_user_id = str(account_user_id)
        self._auth_token = str(auth_token)
        self._token_expires_at = int(res.get("token_expires_at") or 0)
        self._pending_captcha_id = None
        self._pending_2fa = False

        # Re-exchange key with auth token so gateway binds key_ident to user
        await self.ensure_session_key(force=True)
        return LoginResult(status="ok")

    async def login(self, message_type: int = 2) -> LoginResult:
        """Start login (or short-circuit if a valid session is already loaded)."""
        if self.logged_in:
            return LoginResult(status="ok")
        return await self._attempt_login(self._login_body(), message_type)

    async def solve_captcha(self, answer: str, message_type: int = 2) -> LoginResult:
        """Submit captcha answer for a pending challenge."""
        if not self._pending_captcha_id:
            raise EufyAuthError("No pending captcha challenge")
        return await self._attempt_login(
            self._login_body(captcha_id=self._pending_captcha_id, answer=answer),
            message_type,
        )

    async def submit_verify_code(self, code: str) -> LoginResult:
        """Submit 2FA verification code."""
        return await self._attempt_login(self._login_body(verify_code=code))

    async def get_c20_devices(self) -> list[C20DeviceInfo]:
        """Discover all Eufy Omni C20 (T2280) devices on the account."""
        bodies: list[dict[str, Any]] = [{}]
        try:
            houses = await self.post_service("house", "/app/house/get_house_list")
            if isinstance(houses, dict):
                for house in houses.get("house_infos") or []:
                    house_id = house.get("house_id") if isinstance(house, dict) else None
                    if house_id:
                        bodies.append({"house_id": house_id})
        except EufySessionExpiredError:
            raise
        except EufyCloudError as err:
            _LOGGER.debug("get_house_list failed, falling back to default scope: %s", err)

        devices: dict[str, C20DeviceInfo] = {}
        for body in bodies:
            try:
                res = await self.post_service("house", "/app/house/get_devs_list", body)
            except EufySessionExpiredError:
                raise
            except EufyCloudError as err:
                _LOGGER.debug("get_devs_list(%s) failed: %s", body, err)
                continue

            raw_list = res.get("devices") if isinstance(res, dict) else None
            for raw in raw_list or []:
                if not isinstance(raw, dict):
                    continue
                if raw.get("device_model") != MODEL_C20:
                    continue
                sn = str(raw.get("device_sn") or "")
                if not sn:
                    continue
                dps: dict[int, str] = {}
                for param in raw.get("params") or []:
                    if not isinstance(param, dict):
                        continue
                    ptype = param.get("param_type")
                    pval = param.get("param_value")
                    if isinstance(ptype, int) and pval is not None:
                        dps[ptype] = str(pval)
                devices[sn] = C20DeviceInfo(
                    sn=sn,
                    name=str(raw.get("device_name") or "Eufy Omni C20"),
                    model=MODEL_C20,
                    firmware_version=(
                        str(raw["main_sw_version"])
                        if raw.get("main_sw_version")
                        else None
                    ),
                    initial_dps=dps,
                )

        # Best-effort overlay of cloud DP snapshot from devicerelation
        if devices:
            try:
                rel = await self.post_service(
                    "devicerelation",
                    "/app/devicerelation/get_device_list",
                    {"attribute": 7, "house_id": ""},
                    header_overrides={"category": "eufy_home"},
                )
                rel_items = rel.get("devices") if isinstance(rel, dict) else None
                for entry in rel_items or []:
                    dev_obj = entry.get("device") if isinstance(entry, dict) else None
                    if not isinstance(dev_obj, dict):
                        continue
                    sn = str(dev_obj.get("device_sn") or "")
                    if sn not in devices:
                        continue
                    raw_dps = dev_obj.get("dps")
                    if isinstance(raw_dps, dict):
                        for key, val in raw_dps.items():
                            try:
                                dp_id = int(key)
                            except (TypeError, ValueError):
                                continue
                            if val is not None and not isinstance(val, (dict, list)):
                                devices[sn].initial_dps[dp_id] = (
                                    "1"
                                    if val is True
                                    else "0"
                                    if val is False
                                    else str(val)
                                )
            except EufySessionExpiredError:
                raise
            except EufyCloudError as err:
                _LOGGER.debug("devicerelation DP overlay skipped: %s", err)

        return list(devices.values())

    async def get_mqtt_credentials(self) -> MqttCredentials:
        """Fetch per-user mutual-TLS credentials for the Anker AIoT broker."""
        res = await self.post_service(
            "devicemanage", "/app/devicemanage/get_user_mqtt_info", {}
        )
        if not isinstance(res, dict) or not res.get("endpoint_addr"):
            raise EufyCloudError("get_user_mqtt_info returned invalid credentials")
        return MqttCredentials(
            endpoint_addr=str(res["endpoint_addr"]),
            endpoint_port=int(res.get("endpoint_port") or 8883),
            certificate_pem=str(res["certificate_pem"]),
            private_key=str(res["private_key"]),
            ca_pem=str(res["aws_root_ca1_pem"]),
            thing_name=str(res.get("thing_name") or f"{self.user_id}-{DEFAULT_APP_NAME}"),
            user_id=str(res.get("user_id") or self.user_id),
        )
