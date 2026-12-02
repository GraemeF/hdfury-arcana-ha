"""Tests for the HDFury Arcana integration lifecycle."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.hdfury_arcana.const import DOMAIN
from custom_components.hdfury_arcana.coordinator import POLLED_PARAMS

from .conftest import ARCANA_SETTINGS, ArcanaOnEveryPort

STATIC_ANSWERS = {"ver": "0.88", "serial": "ABC123"}


def _mock_client_with_data():
    """Create a mock client that returns data for all params."""
    client = AsyncMock()
    client.connected = True
    get_responses = ARCANA_SETTINGS | STATIC_ANSWERS
    client.get = AsyncMock(side_effect=lambda p: get_responses[p])
    client.get_status = AsyncMock(side_effect=lambda p: f"{p}_status")
    return client


@pytest.fixture
def mock_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Create a mock config entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"serial_port": "/dev/ttyUSB0"},
        unique_id="ABC123",
    )
    entry.add_to_hass(hass)
    return entry


class TestUpgrade:
    """Test that entries made by earlier releases still load."""

    @pytest.mark.parametrize(
        "serial_port",
        [
            "/dev/ttyUSB0",
            "esphome://aux-2.local:6053?port_name=RS232",
            "esphome-hass://esphome/01JAUX2ENTRY?port_name=RS232",
        ],
    )
    async def test_an_entry_made_by_v0_5_0_beta_1_still_loads(
        self,
        hass: HomeAssistant,
        arcana_on_every_port: ArcanaOnEveryPort,
        serial_port: str,
    ):
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=1,
            data={
                "serial_port": serial_port,
                "firmware_version": "0.88",
                "serial_number": arcana_on_every_port.serial_number,
            },
            unique_id=arcana_on_every_port.serial_number,
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        assert arcana_on_every_port.opened_urls == [serial_port]


class TestUnloadOrdering:
    """Test that unload disconnects after platform teardown."""

    async def test_disconnect_called_after_platform_unload(
        self, hass: HomeAssistant, mock_entry: MockConfigEntry
    ):
        call_order = []
        mock_client = _mock_client_with_data()

        with patch(
            "custom_components.hdfury_arcana.coordinator.ArcanaSerialClient",
            return_value=mock_client,
        ):
            await hass.config_entries.async_setup(mock_entry.entry_id)
            await hass.async_block_till_done()

        coordinator = mock_entry.runtime_data.coordinator
        original_disconnect = coordinator.async_disconnect

        async def tracking_disconnect():
            call_order.append("disconnect")
            await original_disconnect()

        coordinator.async_disconnect = tracking_disconnect

        original_unload_platforms = hass.config_entries.async_unload_platforms

        async def tracking_unload_platforms(entry, platforms):
            call_order.append("unload_platforms")
            return await original_unload_platforms(entry, platforms)

        hass.config_entries.async_unload_platforms = tracking_unload_platforms

        await hass.config_entries.async_unload(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert call_order == ["unload_platforms", "disconnect"]


class TestSignalCoordinatorFailure:
    """Test that setup succeeds even when signal commands fail."""

    async def test_setup_succeeds_when_signal_commands_fail(
        self, hass: HomeAssistant, mock_entry: MockConfigEntry
    ):
        mock_client = _mock_client_with_data()
        mock_client.get_status = AsyncMock(side_effect=TimeoutError("no response"))

        with patch(
            "custom_components.hdfury_arcana.coordinator.ArcanaSerialClient",
            return_value=mock_client,
        ):
            await hass.config_entries.async_setup(mock_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_entry.state.value == "loaded"

    async def test_setup_succeeds_when_signal_get_fails(
        self, hass: HomeAssistant, mock_entry: MockConfigEntry
    ):
        mock_client = _mock_client_with_data()
        # Settings get works, but signal params fail
        settings_responses = {
            p: ARCANA_SETTINGS[p] for p in POLLED_PARAMS
        } | STATIC_ANSWERS

        def selective_get(p):
            if p in settings_responses:
                return settings_responses[p]
            raise TimeoutError("no response")

        mock_client.get = AsyncMock(side_effect=selective_get)
        mock_client.get_status = AsyncMock(side_effect=TimeoutError("no response"))

        with patch(
            "custom_components.hdfury_arcana.coordinator.ArcanaSerialClient",
            return_value=mock_client,
        ):
            await hass.config_entries.async_setup(mock_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_entry.state.value == "loaded"


class TestSetupThatFailsAfterOpeningThePort:
    """Test that a setup that fails lets go of the port, so a retry can open it."""

    async def test_retries_once_the_arcana_that_was_off_answers(
        self,
        hass: HomeAssistant,
        arcana_on_every_port: ArcanaOnEveryPort,
        mock_config_entry: MockConfigEntry,
        caplog: pytest.LogCaptureFixture,
    ):
        arcana_on_every_port.powered = False

        with patch(
            "custom_components.hdfury_arcana.serial_client.COMMAND_TIMEOUT", 0.001
        ):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
        assert "All params timed out" in caplog.text
        assert arcana_on_every_port.open_connections() == 0

        arcana_on_every_port.powered = True
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=1))
        await hass.async_block_till_done(wait_background_tasks=True)

        assert mock_config_entry.state is ConfigEntryState.LOADED
        assert arcana_on_every_port.open_connections() == 1

    @pytest.mark.parametrize(
        "failure",
        [RuntimeError, asyncio.CancelledError],
        ids=["error", "cancellation"],
    )
    @pytest.mark.parametrize(
        "failing_step",
        [
            "custom_components.hdfury_arcana.ArcanaSignalCoordinator.async_refresh",
            "homeassistant.config_entries.ConfigEntries.async_forward_entry_setups",
        ],
        ids=["signal poll", "platform forward"],
    )
    async def test_reloads_after_a_later_step_fails(
        self,
        hass: HomeAssistant,
        arcana_on_every_port: ArcanaOnEveryPort,
        mock_config_entry: MockConfigEntry,
        caplog: pytest.LogCaptureFixture,
        failing_step: str,
        failure: type[BaseException],
    ):
        with patch(failing_step, side_effect=failure):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
        assert "Error setting up entry" in caplog.text
        caplog.clear()
        assert arcana_on_every_port.open_connections() == 0

        await hass.config_entries.async_reload(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_config_entry.state is ConfigEntryState.LOADED
        assert arcana_on_every_port.open_connections() == 1


class TestSetupOnAPortThatWillNotOpen:
    """Test that a port that will not open leaves the entry to retry quietly."""

    @pytest.mark.parametrize(
        "unopenable_ports",
        ["dead_ports", "missing_ports"],
        ids=["port refuses to open", "device is missing"],
    )
    async def test_retries_quietly_until_the_port_opens(
        self,
        hass: HomeAssistant,
        arcana_on_every_port: ArcanaOnEveryPort,
        mock_config_entry: MockConfigEntry,
        caplog: pytest.LogCaptureFixture,
        unopenable_ports: str,
    ):
        port = mock_config_entry.data["serial_port"]
        getattr(arcana_on_every_port, unopenable_ports).add(port)

        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
        assert not [
            record
            for record in caplog.records
            if record.exc_info and record.levelno > logging.DEBUG
        ]

        getattr(arcana_on_every_port, unopenable_ports).remove(port)
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=1))
        await hass.async_block_till_done(wait_background_tasks=True)

        assert mock_config_entry.state is ConfigEntryState.LOADED
