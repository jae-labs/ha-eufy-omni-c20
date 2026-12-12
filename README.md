<p align="center">
<a href="https://github.com/jae-labs/ha-eufy-omni-c20/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/jae-labs/ha-eufy-omni-c20/ci.yml?branch=main&label=CI" alt="CI"></a>
<a href="https://app.codecov.io/gh/jae-labs/ha-eufy-omni-c20"><img src="https://codecov.io/gh/jae-labs/ha-eufy-omni-c20/branch/main/graph/badge.svg" alt="Integration test coverage"></a>
<a href="https://github.com/jae-labs/ha-eufy-omni-c20/releases"><img src="https://img.shields.io/github/v/release/jae-labs/ha-eufy-omni-c20" alt="Release"></a>
<a href="LICENSE"><img src="https://img.shields.io/github/license/jae-labs/ha-eufy-omni-c20" alt="License"></a>
<a href="https://github.com/jae-labs/ha-eufy-omni-c20/issues"><img src="https://img.shields.io/github/issues/jae-labs/ha-eufy-omni-c20" alt="GitHub issues"></a>
<a href="https://github.com/jae-labs/ha-eufy-omni-c20/stargazers"><img src="https://img.shields.io/github/stars/jae-labs/ha-eufy-omni-c20" alt="GitHub stars"></a>
<a href="https://github.com/jae-labs/ha-eufy-omni-c20/network"><img src="https://img.shields.io/github/forks/jae-labs/ha-eufy-omni-c20" alt="GitHub forks"></a>
<a href="https://www.home-assistant.io"><img src="https://img.shields.io/badge/Home%20Assistant-custom%20integration-41bdf5?logo=homeassistant&logoColor=white" alt="Home Assistant"></a>
<a href="https://hacs.xyz"><img src="https://img.shields.io/badge/HACS-custom-41bdf5?logo=homeassistantcommunitystore&logoColor=white" alt="HACS"></a>
<a href="https://buymeacoffee.com/luiz1361"><img src="https://img.shields.io/badge/Buy%20Me%20A%20Coffee-donate-orange.svg?logo=buymeacoffee" alt="Buy Me A Coffee"></a>
</p>

Standalone Home Assistant custom integration dedicated exclusively to the **eufy Omni C20 (`T2280`)** robot vacuum.

Connects directly to Eufy Passport (`algo_ecdh` HTTPS with Captcha and 2FA support) and the Anker AIoT mutual-TLS MQTT broker.

## Stack

- Python, Home Assistant
- `aiohttp` and `cryptography`
- `paho-mqtt`, Anker AIoT MQTT
- Pure-Python protobuf DP codec
- Pytest and Ruff

## Entities

Unreadable work-status reports leave the last valid charging status intact. Unreadable cleaning-statistics sections also leave their last valid counters intact. Unreadable consumable readings leave the affected part’s last valid hours intact.

| Platform | Entities |
| --- | --- |
| `vacuum` | Start (auto-clean / resume), pause, return to base, locate, fan speed (`Quiet`, `Standard`, `Turbo`, `Max`), live activity |
| `button` | Start cleaning, Pause cleaning, Resume cleaning, Return to dock, Locate, Empty dust, Wash mops, Dry mops |
| `switch` | Power (`DP 151`), BoostIQ (`DP 159`) |
| `select` | Suction level (`DP 158`), Cleaning mode, Water flow, Cleaning intensity (`DP 154`, preserving unknown protobuf fields) |
| `sensor` | Battery, Charge state, Dock state, Last trigger, Last/lifetime clean duration & area, Lifetime clean count, Fault code, Wi-Fi signal, Speaker volume, Carpet strategy, Clean passes, Clean strategy version, Consumable hours (dust bag, filter, mop, rolling brush, side brush, scraper, sensors) |
| `binary_sensor` | Has valid map, Mop corner clean, Child lock, Multi-map |

The Fault code sensor keeps its last known reading when a fault report is unreadable. A valid clear report still resets it to `0`.
The Has valid map binary sensor also keeps its last known reading when its map status is unreadable.

## Quick Start

Home Assistant compatibility is declared in [`hacs.json`](hacs.json).

### Home Assistant (HACS / Marketplace)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=jae-labs&repository=ha-eufy-omni-c20&category=integration)

1. Add `https://github.com/jae-labs/ha-eufy-omni-c20` as a custom **Integration** repository in HACS / Marketplace.
2. Install **Eufy Omni C20** and restart Home Assistant.
3. Go to **Settings → Devices & Services → Add Integration → Eufy Omni C20** and sign in with your Eufy account.

### Local Development

Python requirements are in [`pyproject.toml`](pyproject.toml) and the development version is in
[`.python-version`](.python-version). Use [`uv`](https://docs.astral.sh/uv/) with [`uv.lock`](uv.lock).

1. Run the test suite.

   ```bash
   uv run --locked --no-build pytest -v
   ```

2. Run the linter.

   ```bash
   uv run --locked --no-build ruff check .
   ```

Common commands:

| Command | Purpose |
| --- | --- |
| `uv run --locked --no-build pytest -v` | Run unit tests |
| `uv run --locked --no-build ruff check .` | Run Ruff lint checks |
| `python3 -m py_compile custom_components/eufy_omni_c20/*.py custom_components/eufy_omni_c20/api/*.py` | Verify syntax |

## Project Structure

```text
custom_components/eufy_omni_c20/
  __init__.py                  integration setup and unload
  const.py                     domain, T2280 model constant, and DP IDs
  config_flow.py               credentials, Captcha, 2FA, and reauth flow
  coordinator.py               cloud snapshot polling, MQTT push, and command dispatch
  entity.py                    shared DeviceInfo base entity
  vacuum.py                    StateVacuumEntity
  button.py                    robot and Omni dock one-shot actions
  switch.py                    Power and BoostIQ switches
  select.py                    suction level and DP 154 cleaning setting selects
  sensor.py                    battery, stats, diagnostics, and consumable hours
  binary_sensor.py             map and device flag binary sensors
  api/crypto.py                P-256 ECDH, AES-128-CBC, HMAC-SHA256, password encryption
  api/cloud.py                 Eufy Passport auth, T2280 discovery, MQTT credentials
  api/codec.py                 protobuf DP encoder/decoder and DP 154 preserve logic
  api/mqtt.py                  mutual-TLS Anker AIoT MQTT client
  manifest.json                Home Assistant integration manifest
  strings.json                 UI strings
  translations/en.json         English translations
tests/                         unit tests for crypto, cloud recovery, and DP codecs
hacs.json                      HACS metadata
pyproject.toml                 test dependency declarations and pytest/Ruff configuration
uv.lock                        locked development and CI dependencies
```

## Contributing

See [CONTRIBUTING.md](https://github.com/jae-labs/ha-eufy-omni-c20?tab=contributing-ov-file).

## Agent Notes

See [AGENTS.md](AGENTS.md).

## License

See [LICENSE](LICENSE).

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=jae-labs/ha-eufy-omni-c20&type=date&legend=top-left)](https://www.star-history.com/#jae-labs/ha-eufy-omni-c20&type=date&legend=top-left)
