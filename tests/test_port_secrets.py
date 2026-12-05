"""The secrets in a port address stay out of the integration's messages."""

from __future__ import annotations

import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry
from serialx import SerialException

from custom_components.hdfury_arcana.const import DOMAIN
from custom_components.hdfury_arcana.coordinator import (
    ArcanaCoordinator,
    ArcanaSignalCoordinator,
)

from .conftest import ArcanaOnEveryPort

KEY = "bm9pc2U+a2V5/c2VjcmV0"
PASSWORD = "hunter two"
TYPED_KEY = "bm9pc2U%2Ba2V5%2Fc2VjcmV0"
TYPED_PASSWORD = "hunter+two"
PORT = (
    "esphome://proxy.local:6053/?port_name=arcana"
    f"&key={TYPED_KEY}&password={TYPED_PASSWORD}"
)
SECRETS = [KEY, PASSWORD, TYPED_KEY, TYPED_PASSWORD]

# serialx and the ESPHome client under it raise any of these, and their text can
# quote the address, or a value from it as typed or as decoded
CONNECT_ERROR_TYPES = [SerialException, ValueError, ConnectionError, TimeoutError]
CONNECT_ERROR_TEXT = f"Could not open {PORT}: bad key {KEY} or password {PASSWORD}"


@pytest.fixture
def coordinator(hass: HomeAssistant) -> ArcanaCoordinator:
    """Create a coordinator for a port whose address carries secrets."""
    entry = MockConfigEntry(domain=DOMAIN, data={"serial_port": PORT})
    entry.add_to_hass(hass)
    coordinator = ArcanaCoordinator(hass, entry)
    coordinator._client.INITIAL_BACKOFF = 0
    coordinator._client._backoff_delay = 0
    return coordinator


@contextmanager
def port_failing_with(error: Exception) -> Iterator[None]:
    with patch(
        "custom_components.hdfury_arcana.serial_client.open_serial_connection",
        side_effect=error,
    ):
        yield


def assert_no_secrets(error: BaseException) -> None:
    """Check the message and everything a logged traceback would show."""
    shown = "".join(traceback.format_exception(error))
    for secret in SECRETS:
        assert secret not in str(error)
        assert secret not in shown


async def test_disconnect_error_leaves_out_secrets(
    coordinator: ArcanaCoordinator, arcana_on_every_port: ArcanaOnEveryPort
):
    await coordinator.async_disconnect()

    with pytest.raises(HomeAssistantError, match="was disconnected") as raised:
        await coordinator.async_set("scalemode", "auto")

    assert_no_secrets(raised.value)


@pytest.mark.parametrize("error_type", CONNECT_ERROR_TYPES)
async def test_connect_failure_at_setup_leaves_out_secrets(
    coordinator: ArcanaCoordinator, error_type: type[Exception]
):
    with (
        port_failing_with(error_type(CONNECT_ERROR_TEXT)),
        pytest.raises(UpdateFailed, match="Could not open") as raised,
    ):
        await coordinator._async_setup()

    assert_no_secrets(raised.value)


# A poll skips a timeout rather than reporting it
@pytest.mark.parametrize(
    "error_type", [SerialException, ValueError, ConnectionError, OSError]
)
async def test_connect_failure_while_polling_leaves_out_secrets(
    hass: HomeAssistant,
    coordinator: ArcanaCoordinator,
    error_type: type[Exception],
):
    signal_coordinator = ArcanaSignalCoordinator(
        hass, coordinator.config_entry, coordinator._client, static_data={}
    )

    with port_failing_with(error_type(CONNECT_ERROR_TEXT)):
        for polling in (coordinator, signal_coordinator):
            with pytest.raises(UpdateFailed, match="Could not open") as raised:
                await polling._async_update_data()

            assert_no_secrets(raised.value)


async def test_link_failure_mid_command_leaves_out_secrets(
    coordinator: ArcanaCoordinator, arcana_on_every_port: ArcanaOnEveryPort
):
    arcana_on_every_port.link_drop = ConnectionResetError(f"Lost {PORT}")

    with pytest.raises(HomeAssistantError, match="Lost") as raised:
        await coordinator.async_set("scalemode", "auto")

    assert_no_secrets(raised.value)


async def test_password_that_serialx_cuts_short_at_a_hash_is_left_out(
    hass: HomeAssistant,
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"serial_port": "esphome://proxy.local/?password=correct#horse"},
    )
    entry.add_to_hass(hass)

    with (
        port_failing_with(SerialException("Bad password correct")),
        pytest.raises(UpdateFailed, match="Bad password") as raised,
    ):
        await ArcanaCoordinator(hass, entry)._async_setup()

    assert "correct" not in "".join(traceback.format_exception(raised.value))
