# Overkiz (local auth grace period)

A copy of the Home Assistant Core **Overkiz** integration from release
2026.12.0, with one change: on the Local API, a rejected token no longer
starts reauthentication straight away.

## Why

A TaHoma gateway can answer `Not authenticated` for a short while, for example
right after it restarts. The built-in integration treats the first such answer
as a revoked token: it stops polling and asks for a new token. This version
keeps retrying for 5 minutes first, and only starts reauthentication when the
gateway keeps rejecting the token for longer than that.

Cloud accounts behave exactly as in Home Assistant Core.

## Install

1. HACS → ⋮ → **Custom repositories** → add this repository's URL, type
   **Integration**.
2. Install **Overkiz (local auth grace period)** and restart Home Assistant.

This overrides the built-in `overkiz` integration, so Home Assistant logs a
warning about a custom integration replacing a built-in one. Your existing
Overkiz configuration, devices and entities stay as they are.

## Remove

Uninstall it in HACS and restart: Home Assistant uses the built-in Overkiz
integration again. Do so once the change is in Home Assistant Core, or when you
update Home Assistant past 2026.12, since this copy does not receive Overkiz
fixes from Core.

## License

Apache License 2.0, as Home Assistant Core. See `LICENSE`.
