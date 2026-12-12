"""Run unit tests without requiring Home Assistant or access to a network."""

from __future__ import annotations

import importlib.util
import socket
import sys
import types
from pathlib import Path

import pytest

if importlib.util.find_spec("homeassistant") is None:
    root = Path(__file__).resolve().parent.parent
    cc_pkg = types.ModuleType("custom_components")
    cc_pkg.__path__ = [str(root / "custom_components")]
    sys.modules.setdefault("custom_components", cc_pkg)

    c20_pkg = types.ModuleType("custom_components.eufy_omni_c20")
    c20_pkg.__path__ = [str(root / "custom_components" / "eufy_omni_c20")]
    sys.modules.setdefault("custom_components.eufy_omni_c20", c20_pkg)


@pytest.fixture(autouse=True)
def block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail closed on unexpected outbound calls before they touch the network."""

    def blocked(*args, **kwargs):
        pytest.fail("Network calls must be mocked in unit tests")

    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket, "gethostbyname", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket.socket, "sendto", blocked)
