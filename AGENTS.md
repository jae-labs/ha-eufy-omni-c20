# AGENTS.md

## Overview

- Standalone Home Assistant custom integration (`eufy_omni_c20`) exclusively for the eufy Omni C20 (`T2280`) robot vacuum.
- Direct Eufy Passport `algo_ecdh` HTTPS auth + mutual-TLS Anker AIoT MQTT (`paho-mqtt`) + pure-Python protobuf DP codecs.

## Commands

- `uv run --with pytest --with cryptography --with aiohttp --with paho-mqtt pytest -v` — run unit tests
- `uv run --with ruff ruff check .` — lint

## Constraints

- Scope strictly to model `T2280`; ignore all other Eufy devices.
- DP 154 writes must use `preserve_c20_clean_param` and fail closed when a complete recent report is unavailable.
- Generate a unique `openudid` per config entry; never reuse a deterministic email-derived ID.
- Keep zero external protobuf dependencies; keep `uv.lock` untracked.
