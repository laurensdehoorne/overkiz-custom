"""Tests for renewing the Local API token through the Somfy cloud."""

from datetime import timedelta
from unittest.mock import AsyncMock, Mock, patch

import attrs
from freezegun.api import FrozenDateTimeFactory
from pyoverkiz.enums import APIType
from pyoverkiz.exceptions import (
    BadCredentialsError,
    NotAuthenticatedError,
    ServiceUnavailableError,
    UnsupportedOperationError,
)
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant import config_entries
from homeassistant.components.overkiz import local_token
from homeassistant.components.overkiz.const import (
    DOMAIN,
    LOCAL_AUTH_GRACE_PERIOD,
    LOCAL_TOKEN_LABEL,
    LOCAL_TOKEN_RENEW_INTERVAL,
    UPDATE_INTERVAL_LOCAL,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import MockOverkizClient
from .test_config_flow import (
    MOCK_GATEWAY_RESPONSE,
    TEST_EMAIL,
    TEST_GATEWAY_ID,
    TEST_HOST,
    TEST_PASSWORD,
    TEST_SERVER,
    TEST_TOKEN,
)

SENSOR_FIXTURE = "setup/cloud_nexity_rail_din_europe.json"
SENSOR = (
    "sensor.maple_residence_garden_radiator_bathroom_temperature_sensor_temperature"
)
NEW_TOKEN = "5678567856785678"
CLOUD_LOGIN = {"cloud_username": TEST_EMAIL, "cloud_password": TEST_PASSWORD}
CREATE_TOKEN = "homeassistant.components.overkiz.local_token.async_create_local_token"


def _local_entry(**extra: str) -> MockConfigEntry:
    """Return a Local API entry, with extra data such as a Somfy login."""
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=TEST_GATEWAY_ID,
        data={
            "host": TEST_HOST,
            "token": TEST_TOKEN,
            "verify_ssl": True,
            "hub": TEST_SERVER,
            "api_type": "local",
            **extra,
        },
    )


@pytest.fixture
def local_client(mock_client: MockOverkizClient) -> MockOverkizClient:
    """Return the mock client, set up to talk to the Local API."""
    mock_client.set_setup_fixture(SENSOR_FIXTURE)
    mock_client.server_config = attrs.evolve(
        mock_client.server_config, api_type=APIType.LOCAL
    )
    return mock_client


@pytest.fixture
def patch_local_client(local_client: MockOverkizClient):
    """Make every (re)load of the integration use the mock client."""
    with patch(
        "homeassistant.components.overkiz.create_local_client",
        return_value=local_client,
    ):
        yield


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Add and set up the entry."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta) -> None:
    """Move time forward and run the poll that falls due."""
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _renews_token(client: MockOverkizClient) -> AsyncMock:
    """Return a token renewal the gateway accepts from then on."""

    async def renew(*args, **kwargs) -> tuple[str, str]:
        client.fetch_events.side_effect = None
        client.fetch_events.return_value = []
        return TEST_GATEWAY_ID, NEW_TOKEN

    return AsyncMock(side_effect=renew)


def _reauth_flows(hass: HomeAssistant) -> list:
    """Return the reauth flows in progress."""
    return [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["context"]["source"] == config_entries.SOURCE_REAUTH
    ]


async def _reject_for_grace_period(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, client: MockOverkizClient
) -> None:
    """Let the gateway reject the token until the grace period has passed."""
    client.fetch_events.side_effect = NotAuthenticatedError("Not authenticated")
    await _poll(hass, freezer, UPDATE_INTERVAL_LOCAL)
    assert hass.states.get(SENSOR).state == STATE_UNAVAILABLE
    assert not _reauth_flows(hass)
    await _poll(hass, freezer, LOCAL_AUTH_GRACE_PERIOD)


@pytest.mark.usefixtures("patch_local_client")
async def test_rejection_within_grace_period_recovers(
    hass: HomeAssistant,
    local_client: MockOverkizClient,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A token rejected for less than the grace period recovers by itself."""
    await _setup(hass, _local_entry())
    initial = hass.states.get(SENSOR).state

    local_client.fetch_events.side_effect = NotAuthenticatedError("Not authenticated")
    await _poll(hass, freezer, UPDATE_INTERVAL_LOCAL)
    await _poll(hass, freezer, LOCAL_AUTH_GRACE_PERIOD - timedelta(seconds=10))

    assert hass.states.get(SENSOR).state == STATE_UNAVAILABLE
    assert not _reauth_flows(hass)

    local_client.fetch_events.side_effect = None
    local_client.fetch_events.return_value = []
    await _poll(hass, freezer, UPDATE_INTERVAL_LOCAL)

    assert hass.states.get(SENSOR).state == initial
    assert not _reauth_flows(hass)


@pytest.mark.usefixtures("patch_local_client")
async def test_rejection_without_login_starts_reauth(
    hass: HomeAssistant,
    local_client: MockOverkizClient,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Without a Somfy login, reauth starts once the grace period has passed."""
    await _setup(hass, _local_entry())

    with patch(CREATE_TOKEN) as create_token:
        await _reject_for_grace_period(hass, freezer, local_client)

    create_token.assert_not_called()
    assert len(_reauth_flows(hass)) == 1


@pytest.mark.usefixtures("patch_local_client")
async def test_rejection_with_login_renews_token(
    hass: HomeAssistant,
    local_client: MockOverkizClient,
    freezer: FrozenDateTimeFactory,
) -> None:
    """With a Somfy login, a new token is created and the entry reloaded."""
    entry = _local_entry(**CLOUD_LOGIN)
    await _setup(hass, entry)

    with patch(CREATE_TOKEN, _renews_token(local_client)) as create_token:
        await _reject_for_grace_period(hass, freezer, local_client)

    create_token.assert_awaited_once()
    assert create_token.await_args.kwargs == {
        "server": TEST_SERVER,
        "username": TEST_EMAIL,
        "password": TEST_PASSWORD,
        "host": TEST_HOST,
        "verify_ssl": True,
        "gateway_id": TEST_GATEWAY_ID,
    }
    assert entry.data["token"] == NEW_TOKEN
    assert entry.data["cloud_password"] == TEST_PASSWORD
    assert entry.state is ConfigEntryState.LOADED
    assert not _reauth_flows(hass)


@pytest.mark.usefixtures("patch_local_client")
async def test_renewed_token_also_rejected_starts_reauth(
    hass: HomeAssistant,
    local_client: MockOverkizClient,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A token is renewed at most once per interval; then reauth starts."""
    entry = _local_entry(**CLOUD_LOGIN)
    await _setup(hass, entry)

    with patch(CREATE_TOKEN, _renews_token(local_client)) as create_token:
        await _reject_for_grace_period(hass, freezer, local_client)
        assert entry.state is ConfigEntryState.LOADED
        # The gateway rejects the renewed token as well.
        await _reject_for_grace_period(hass, freezer, local_client)

    create_token.assert_awaited_once()
    assert len(_reauth_flows(hass)) == 1


@pytest.mark.usefixtures("patch_local_client")
async def test_invalid_login_starts_reauth(
    hass: HomeAssistant,
    local_client: MockOverkizClient,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A Somfy login the cloud rejects starts reauth."""
    entry = _local_entry(**CLOUD_LOGIN)
    await _setup(hass, entry)

    with patch(CREATE_TOKEN, AsyncMock(side_effect=BadCredentialsError("Bad"))):
        await _reject_for_grace_period(hass, freezer, local_client)

    assert entry.data["token"] == TEST_TOKEN
    assert len(_reauth_flows(hass)) == 1


@pytest.mark.usefixtures("patch_local_client")
async def test_cloud_outage_keeps_retrying(
    hass: HomeAssistant,
    local_client: MockOverkizClient,
    freezer: FrozenDateTimeFactory,
) -> None:
    """When the cloud cannot renew the token, polling goes on without reauth."""
    entry = _local_entry(**CLOUD_LOGIN)
    await _setup(hass, entry)

    with patch(
        CREATE_TOKEN, AsyncMock(side_effect=ServiceUnavailableError("Down"))
    ) as create_token:
        await _reject_for_grace_period(hass, freezer, local_client)
        await _poll(hass, freezer, UPDATE_INTERVAL_LOCAL)

    create_token.assert_awaited_once()
    assert entry.data["token"] == TEST_TOKEN
    assert entry.state is ConfigEntryState.LOADED
    assert not _reauth_flows(hass)

    # Once the renew interval has passed, the renewal is tried again.
    with patch(CREATE_TOKEN, _renews_token(local_client)) as create_token:
        await _poll(hass, freezer, LOCAL_TOKEN_RENEW_INTERVAL)

    create_token.assert_awaited_once()
    assert entry.data["token"] == NEW_TOKEN
    assert entry.state is ConfigEntryState.LOADED
    assert not _reauth_flows(hass)


@pytest.mark.usefixtures("patch_local_client")
async def test_setup_rejection_retries_setup(
    hass: HomeAssistant, local_client: MockOverkizClient
) -> None:
    """A token rejected during setup retries setup instead of starting reauth."""
    entry = _local_entry()
    entry.add_to_hass(hass)
    local_client.login.side_effect = NotAuthenticatedError("Not authenticated")

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not _reauth_flows(hass)


async def test_create_local_token(hass: HomeAssistant) -> None:
    """A token is created and activated after removing the previous ones."""
    old_ha_token = Mock(label=LOCAL_TOKEN_LABEL, uuid="old-uuid")
    app_token = Mock(label="6b13562d8f4f1d2df10b", uuid="app-uuid")
    cloud = Mock(
        login=AsyncMock(),
        get_gateways=AsyncMock(return_value=MOCK_GATEWAY_RESPONSE),
        get_local_tokens=AsyncMock(return_value=[old_ha_token, app_token]),
        delete_local_token=AsyncMock(),
        generate_local_token=AsyncMock(return_value=NEW_TOKEN),
        activate_local_token=AsyncMock(return_value="request-id"),
    )
    type(cloud).selected_gateway = property(
        Mock(side_effect=UnsupportedOperationError("No gateway selection"))
    )
    local = Mock(login=AsyncMock(side_effect=[NotAuthenticatedError("Wait"), True]))

    with (
        patch.object(local_token, "OverkizClient", side_effect=[cloud, local]),
        patch.object(local_token, "VERIFY_DELAY", 0),
    ):
        result = await local_token.async_create_local_token(
            hass,
            server=TEST_SERVER,
            username=TEST_EMAIL,
            password=TEST_PASSWORD,
            host=TEST_HOST,
            verify_ssl=True,
        )

    assert result == (TEST_GATEWAY_ID, NEW_TOKEN)
    cloud.delete_local_token.assert_awaited_once_with(TEST_GATEWAY_ID, "old-uuid")
    cloud.activate_local_token.assert_awaited_once_with(
        TEST_GATEWAY_ID, NEW_TOKEN, LOCAL_TOKEN_LABEL
    )
    assert local.login.await_count == 2


async def _local_form(hass: HomeAssistant, flow_id: str) -> dict:
    """Move a flow from the hub choice to the local form."""
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"hub": TEST_SERVER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_type": "local"}
    )
    assert result["step_id"] == "local"
    return result


@pytest.mark.usefixtures("mock_setup_entry")
async def test_form_local_creates_token_with_login(hass: HomeAssistant) -> None:
    """With only a Somfy login, the flow creates the token itself."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await _local_form(hass, result["flow_id"])

    with (
        patch(
            "homeassistant.components.overkiz.config_flow.async_create_local_token",
            AsyncMock(return_value=(TEST_GATEWAY_ID, NEW_TOKEN)),
        ) as create_token,
        patch.multiple(
            "homeassistant.components.overkiz.config_flow.OverkizClient",
            login=AsyncMock(return_value=True),
            get_gateways=AsyncMock(return_value=MOCK_GATEWAY_RESPONSE),
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"host": TEST_HOST, "verify_ssl": True, **CLOUD_LOGIN},
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        "host": TEST_HOST,
        "token": NEW_TOKEN,
        "verify_ssl": True,
        "hub": TEST_SERVER,
        "api_type": "local",
        **CLOUD_LOGIN,
    }
    assert result["result"].unique_id == TEST_GATEWAY_ID
    assert create_token.await_args.kwargs["gateway_id"] is None


@pytest.mark.parametrize(
    ("user_input", "error"),
    [
        ({}, "token_or_login_required"),
        ({"cloud_username": TEST_EMAIL}, "cloud_login_incomplete"),
        ({"cloud_password": TEST_PASSWORD}, "cloud_login_incomplete"),
    ],
)
async def test_form_local_login_errors(
    hass: HomeAssistant, user_input: dict, error: str
) -> None:
    """The local form needs a token or a complete Somfy login."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await _local_form(hass, result["flow_id"])

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": TEST_HOST, "verify_ssl": True, **user_input}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}


async def test_form_local_invalid_login(hass: HomeAssistant) -> None:
    """A Somfy login the cloud rejects is reported on the form."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await _local_form(hass, result["flow_id"])

    with patch(
        "homeassistant.components.overkiz.config_flow.async_validate_cloud_login",
        AsyncMock(side_effect=BadCredentialsError("Bad credentials")),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"host": TEST_HOST, "token": TEST_TOKEN, "verify_ssl": True, **CLOUD_LOGIN},
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_cloud_auth"}


async def test_reauth_keeps_stored_password(hass: HomeAssistant) -> None:
    """Reauth with the same Somfy username keeps the stored password."""
    entry = _local_entry(**CLOUD_LOGIN)
    entry.add_to_hass(hass)

    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_type": "local"}
    )
    assert result["step_id"] == "local"

    with (
        patch(
            "homeassistant.components.overkiz.config_flow.async_validate_cloud_login",
            AsyncMock(),
        ),
        patch.multiple(
            "homeassistant.components.overkiz.config_flow.OverkizClient",
            login=AsyncMock(return_value=True),
            get_gateways=AsyncMock(return_value=MOCK_GATEWAY_RESPONSE),
        ),
        patch("homeassistant.components.overkiz.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "host": TEST_HOST,
                "token": NEW_TOKEN,
                "verify_ssl": True,
                "cloud_username": TEST_EMAIL,
            },
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["token"] == NEW_TOKEN
    assert entry.data["cloud_password"] == TEST_PASSWORD
