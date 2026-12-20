# Overkiz (local token renewal)

A copy of the Home Assistant Core **Overkiz** integration from release
2026.12.0 that keeps the Local API working when a Somfy TaHoma gateway rejects
or loses its token.

## What it changes

Only the **Local API** behaves differently; cloud accounts work exactly as in
Home Assistant Core.

1. **Grace period.** When the gateway rejects the token (for example while it
   restarts or installs a firmware update), the integration keeps retrying for
   15 minutes instead of asking for a new token right away. If the gateway
   accepts the token again, nothing else happens.
2. **Automatic token renewal.** If the gateway still rejects the token after
   15 minutes and you entered your Somfy login, the integration signs in to the
   Somfy cloud, creates a new Local API token for the gateway, checks the
   gateway accepts it, stores it and reloads. Tokens it created earlier (label
   `Home Assistant/local`) are deleted first, so they do not pile up. Tokens you
   created in the TaHoma app are left alone.
3. **Reauthentication** is only asked for when there is no Somfy login, the
   login is invalid, or the gateway also rejects the renewed token. A renewal
   runs at most once an hour; while the Somfy cloud is unreachable, the
   integration keeps polling and tries again an hour later.

During the grace period the entities of the gateway show as unavailable.

## Install

1. HACS → ⋮ → **Custom repositories** → add
   `https://github.com/laurensdehoorne/overkiz-custom`, type **Integration**.
2. Install **Overkiz (local token renewal)** and restart Home Assistant.

This overrides the built-in `overkiz` integration, so Home Assistant logs a
warning about a custom integration replacing a built-in one. Your existing
Overkiz configuration, devices and entities stay as they are.

## Add your Somfy login

Settings → Devices & services → Overkiz → ⋮ → **Reconfigure**, choose the
Local API, and fill in **Username** and **Password** with your Somfy account
(the one you use in the TaHoma app).

- Leave **API token** empty to let the integration create a token now, or keep
  your current token: the login is then only used when the token stops working.
- On a later reconfigure or reauth, leave **Password** empty to keep the stored
  password.
- Clear **Username** to remove the login.

Token renewal is available for Somfy gateways (Somfy Europe, America, Oceania
and the Somfy multi-account login).

### Where the password is stored

Like every Home Assistant integration that signs in with a password, the
password is stored in the config entry in `.storage/core.config_entries`,
unencrypted. Anyone with access to your Home Assistant configuration or its
backups can read it.

## Logs

The integration logs a warning when the gateway starts rejecting the token,
when it renews the token, and when a renewal fails. For details, enable debug
logging on the Overkiz integration page.

## Remove

Uninstall it in HACS and restart: Home Assistant uses the built-in Overkiz
integration again, and the stored Somfy login is no longer used. This copy does
not receive Overkiz fixes from Home Assistant Core, so remove it once you no
longer need it.

## Tests

See [`tests/README.md`](tests/README.md).

## Following Home Assistant Core

The `core` branch holds the Overkiz integration exactly as a Home Assistant
Core release ships it (without `quality_scale.yaml`), one commit per release.
`main` merges `core`, so Git combines the changes of a new release with the
changes of this repository and only stops where both touch the same lines.

To see what changed in Core:

- Commits: <https://github.com/home-assistant/core/commits/dev/homeassistant/components/overkiz>
  (also as an Atom feed: append `.atom`).
- Merged pull requests:
  `gh pr list --repo home-assistant/core --state merged --label "integration: overkiz"`.

Once, on a clone without a local `core` branch (it must share history with
`main`): `git fetch origin core && git branch core origin/core`. If `origin` has
no `core` either, create it at the Core 2026.12.0 commit:
`git branch core 8018582 && git push origin core`.

The workflow `.github/workflows/sync-core.yml` does the first two steps below
for you: every Monday it looks for a new Core release, commits it to `core`,
merges it into a branch `sync/core-<release>` and opens a draft pull request that
also sets `version` and `homeassistant`. If the merge conflicts, it opens an
issue instead. You still regenerate the translations, check the pyoverkiz
version and run the tests. It needs Settings → Actions → General → "Allow GitHub
Actions to create and approve pull requests". Checks do not start on a pull
request the workflow opens; close and reopen it. Run it at once with
Actions → Sync Core → Run workflow.

When the pull request is merged, `.github/workflows/release.yml` sees the new
`version` in `manifest.json` and creates a GitHub release with that tag, which
HACS offers as an update. It does nothing when a release for that version
exists. Raise `version` yourself for changes of your own, then merge.

By hand, for each Core release (the first Wednesday of the month), with a Home
Assistant Core checkout in `../ha-core`:

1. `python3 tools/sync_core.py update 2027.1.0` commits the integration of
   that release to `core`. It fetches the tag from GitHub when needed and
   leaves your checkout alone.
2. On `main`: `git merge core`, and resolve any conflicts.
3. `python3 tools/sync_core.py translations 2027.1.0` regenerates
   `translations/en.json` from `strings.json` (needs the `.venv` of the Core
   checkout).
4. Raise the minimum pyoverkiz version if Core did, set `version` in
   `manifest.json` (e.g. `2027.1.0.1`) and `homeassistant` in `hacs.json`, and
   run the tests.

Use `--core-repo PATH` when the Core checkout is somewhere else.

## License

Apache License 2.0, as Home Assistant Core. See `LICENSE`.
