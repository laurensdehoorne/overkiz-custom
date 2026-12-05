# Tests

`test_local_token.py` covers the token renewal and the Somfy login in the
setup form. It uses the Overkiz test fixtures of Home Assistant Core, so it
runs inside a Home Assistant Core checkout:

1. Check out Home Assistant Core at the release this copy is based on
   (`2026.12.0`) and set up its dev environment (`script/setup`).
2. Replace `homeassistant/components/overkiz` with
   `custom_components/overkiz` from this repository (drop `version` and
   `issue_tracker` from `manifest.json`), and run
   `python -m script.translations develop --integration overkiz`.
3. Copy `test_local_token.py` into `tests/components/overkiz/` and run
   `pytest tests/components/overkiz`.
