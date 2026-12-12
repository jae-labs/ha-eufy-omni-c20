# AGENTS.md

## Overview

- Standalone Home Assistant custom integration (`eufy_omni_c20`) exclusively for the eufy Omni C20 (`T2280`) robot vacuum.
- Direct Eufy Passport `algo_ecdh` HTTPS auth + mutual-TLS Anker AIoT MQTT (`paho-mqtt`) + pure-Python protobuf DP codecs.

## Commands

- `uv run --locked --no-build ruff check .` — lint
- `lefthook run pre-commit` — run configured pre-commit checks (`lefthook.yml`)

## Constraints

- Scope strictly to model `T2280`; ignore all other Eufy devices.
- DP 154 writes must use `preserve_c20_clean_param` and fail closed when a complete recent report is unavailable.
- Generate a unique `openudid` per config entry; never reuse a deterministic email-derived ID.
- Keep zero external protobuf dependencies. Commit `uv.lock` whenever development dependencies change.
- All code changes must go through a pull request with passing CI checks; merge only after CI passes.
- Every time code changes, scan and update affected docs and CI workflows in the same change.

## Testing

Follow the [JAE Labs testing guidelines](https://github.com/jae-labs/.github/blob/main/AGENTS.md#testing).

- Run `uv run --locked --no-build pytest -v` for unit tests.

## Engineering Principles & Org Standards

Follow the shared JAE Labs [engineering principles](https://github.com/jae-labs/.github/blob/main/AGENTS.md#engineering-principles), [CI and security](https://github.com/jae-labs/.github/blob/main/AGENTS.md#ci-and-security), [dependencies and releases](https://github.com/jae-labs/.github/blob/main/AGENTS.md#dependencies-and-releases), and [pull request rules](https://github.com/jae-labs/.github/blob/main/AGENTS.md#pull-requests).
