"""Renew the Local API token of a Somfy gateway through the Somfy cloud.

The gateway can lose its Local API tokens, for example after a firmware update,
while developer mode stays on. When the entry holds a Somfy login, the token is
renewed through the cloud instead of asking the user for a new one.
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from aiohttp import ClientError
from pyoverkiz.auth.credentials import (
    LocalTokenCredentials,
    UsernamePasswordCredentials,
)
from pyoverkiz.client import OverkizClient
from pyoverkiz.enums import Server
from pyoverkiz.exceptions import (
    BadCredentialsError,
    BaseOverkizError,
    UnsupportedOperationError,
)
from pyoverkiz.obfuscate import obfuscate_id
from pyoverkiz.utils import create_local_server_config, is_overkiz_gateway

from homeassistant.const import CONF_HOST, CONF_TOKEN, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CLOUD_PASSWORD,
    CONF_CLOUD_USERNAME,
    CONF_HUB,
    DOMAIN,
    LOCAL_AUTH_GRACE_PERIOD,
    LOCAL_TOKEN_LABEL,
    LOCAL_TOKEN_RENEW_INTERVAL,
    LOGGER,
)

if TYPE_CHECKING:
    from . import OverkizDataConfigEntry

# Somfy cloud servers that can create Local API tokens for their gateways.
SERVERS_WITH_LOCAL_TOKENS = (
    Server.SOMFY,
    Server.SOMFY_EUROPE,
    Server.SOMFY_AMERICA,
    Server.SOMFY_OCEANIA,
)

# A token the cloud just activated can take a moment to reach the gateway.
VERIFY_ATTEMPTS = 3
VERIFY_DELAY = 5

DATA_LOCAL_AUTH = f"{DOMAIN}_local_auth"


class NoGatewayError(Exception):
    """Raised when the Somfy account has no gateway to create a token for."""


@dataclass
class LocalAuthState:
    """Rejections of the Local API token of one config entry.

    Kept outside the coordinator, which is recreated on every reload.
    """

    failed_since: datetime | None = None
    # Last renewal the cloud completed.
    renewed_at: datetime | None = None
    # Last renewal attempt the cloud could not complete, e.g. during an outage.
    renew_failed_at: datetime | None = None


def has_cloud_login(data: Mapping[str, Any]) -> bool:
    """Return whether the entry data holds a Somfy login to renew tokens with."""
    return (
        bool(data.get(CONF_CLOUD_USERNAME))
        and bool(data.get(CONF_CLOUD_PASSWORD))
        and data.get(CONF_HUB) in SERVERS_WITH_LOCAL_TOKENS
    )


async def async_validate_cloud_login(
    hass: HomeAssistant, *, server: str, username: str, password: str
) -> None:
    """Sign in to the Somfy cloud to check the login."""
    cloud = OverkizClient(
        server=server,
        credentials=UsernamePasswordCredentials(username, password),
        session=async_create_clientsession(hass),
    )
    await cloud.login(register_event_listener=False)


async def async_create_local_token(
    hass: HomeAssistant,
    *,
    server: str,
    username: str,
    password: str,
    host: str,
    verify_ssl: bool,
    gateway_id: str | None = None,
) -> tuple[str, str]:
    """Create a Local API token through the cloud and check the gateway accepts it.

    Return the gateway id and the token. Tokens this integration created before
    for the gateway are deleted first, so they do not pile up.
    """
    cloud = OverkizClient(
        server=server,
        credentials=UsernamePasswordCredentials(username, password),
        session=async_create_clientsession(hass),
    )
    await cloud.login(register_event_listener=False)

    if gateway_id is None:
        gateway_id = next(
            (
                gateway.id
                for gateway in await cloud.get_gateways()
                if is_overkiz_gateway(gateway.id)
            ),
            None,
        )
        if gateway_id is None:
            raise NoGatewayError("No gateway found for this Somfy account")

    _select_gateway(cloud, gateway_id)

    for old_token in await cloud.get_local_tokens(gateway_id):
        if old_token.label == LOCAL_TOKEN_LABEL:
            await cloud.delete_local_token(gateway_id, old_token.uuid)

    token = await cloud.generate_local_token(gateway_id)
    await cloud.activate_local_token(gateway_id, token, LOCAL_TOKEN_LABEL)

    await _async_verify_local_token(hass, host=host, token=token, verify_ssl=verify_ssl)

    return gateway_id, token


def _select_gateway(cloud: OverkizClient, gateway_id: str) -> None:
    """Scope a multi-site Somfy login to the gateway, if the server needs it."""
    try:
        if cloud.selected_gateway is None:
            cloud.select_gateway(gateway_id)
    except UnsupportedOperationError:
        # Single-account servers have no gateway selection.
        return


async def _async_verify_local_token(
    hass: HomeAssistant, *, host: str, token: str, verify_ssl: bool
) -> None:
    """Check the gateway accepts the token, retrying while the token propagates."""
    local = OverkizClient(
        server=create_local_server_config(host=host),
        credentials=LocalTokenCredentials(token),
        session=async_create_clientsession(hass, verify_ssl=verify_ssl),
        verify_ssl=verify_ssl,
    )

    for attempt in range(1, VERIFY_ATTEMPTS + 1):
        try:
            await local.login(register_event_listener=False)
        except BaseOverkizError:
            if attempt == VERIFY_ATTEMPTS:
                raise
            await asyncio.sleep(VERIFY_DELAY)
        else:
            return


def _state(hass: HomeAssistant, entry: OverkizDataConfigEntry) -> LocalAuthState:
    """Return the Local API auth state of an entry."""
    states: dict[str, LocalAuthState] = hass.data.setdefault(DATA_LOCAL_AUTH, {})
    return states.setdefault(entry.entry_id, LocalAuthState())


def local_auth_succeeded(hass: HomeAssistant, entry: OverkizDataConfigEntry) -> None:
    """Record that the gateway accepted the Local API token."""
    _state(hass, entry).failed_since = None


async def async_local_auth_failed(
    hass: HomeAssistant, entry: OverkizDataConfigEntry, *, reload: bool
) -> bool:
    """Handle a rejected Local API token.

    Return True to keep retrying, False when reauth is needed. The token is
    retried for the grace period first. After that, with a Somfy login, a new
    token is created through the cloud and stored in the entry; the entry is
    reloaded when ``reload`` is set (the caller retries setup otherwise).
    """
    state = _state(hass, entry)
    now = dt_util.utcnow()
    gateway = obfuscate_id(entry.unique_id or "")

    if state.failed_since is None:
        state.failed_since = now
        LOGGER.warning(
            "Gateway %s rejected the Local API token, retrying for %s",
            gateway,
            LOCAL_AUTH_GRACE_PERIOD,
        )

    if now - state.failed_since < LOCAL_AUTH_GRACE_PERIOD:
        return True

    if not has_cloud_login(entry.data):
        return False

    if state.renewed_at and now - state.renewed_at < LOCAL_TOKEN_RENEW_INTERVAL:
        LOGGER.warning("Gateway %s also rejects the renewed Local API token", gateway)
        return False

    if (
        state.renew_failed_at
        and now - state.renew_failed_at < LOCAL_TOKEN_RENEW_INTERVAL
    ):
        # The cloud failed the last attempt; keep polling until the next one.
        return True

    LOGGER.warning("Renewing the Local API token of gateway %s", gateway)

    try:
        _, token = await async_create_local_token(
            hass,
            server=entry.data[CONF_HUB],
            username=entry.data[CONF_CLOUD_USERNAME],
            password=entry.data[CONF_CLOUD_PASSWORD],
            host=entry.data[CONF_HOST],
            verify_ssl=entry.data[CONF_VERIFY_SSL],
            gateway_id=entry.unique_id,
        )
    except BadCredentialsError:
        LOGGER.warning("The Somfy login to renew the Local API token is invalid")
        return False
    except (BaseOverkizError, ClientError, TimeoutError) as err:
        # Try again after the renew interval; keep polling meanwhile.
        state.renew_failed_at = now
        LOGGER.warning(
            "Could not renew the Local API token, trying again in %s: %s",
            LOCAL_TOKEN_RENEW_INTERVAL,
            err,
        )
        return True

    state.failed_since = None
    state.renewed_at = now
    state.renew_failed_at = None
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_TOKEN: token}
    )
    LOGGER.warning("Renewed the Local API token of gateway %s", gateway)

    if reload:
        hass.config_entries.async_schedule_reload(entry.entry_id)

    return True
