"""Tests for the HDFury Arcana DataUpdateCoordinator."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hdfury_arcana.coordinator import (
    POLLED_PARAMS,
    SIGNAL_POLLED_PARAMS,
    STATIC_PARAMS,
    STATUS_PARAMS,
    ArcanaCoordinator,
    ArcanaSignalCoordinator,
)
from custom_components.hdfury_arcana.serial_client import DisconnectedByOwner


@pytest.fixture
def coordinator(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_client
) -> ArcanaCoordinator:
    """Create a coordinator with a mock client."""
    coord = ArcanaCoordinator(hass, mock_config_entry)
    coord._client = mock_client
    return coord


class TestFirstPoll:
    """Test that the first poll fetches static and polled params."""

    async def test_first_poll_fetches_static_params(self, coordinator, mock_client):
        responses = {p: f"{p}_val" for p in POLLED_PARAMS + STATIC_PARAMS}
        mock_client.get = AsyncMock(side_effect=lambda p: responses[p])

        data = await coordinator._async_update_data()

        for param in STATIC_PARAMS:
            mock_client.get.assert_any_call(param)
            assert data[param] == f"{param}_val"

    async def test_first_poll_fetches_polled_params(self, coordinator, mock_client):
        responses = {p: f"{p}_val" for p in POLLED_PARAMS + STATIC_PARAMS}
        mock_client.get = AsyncMock(side_effect=lambda p: responses[p])

        data = await coordinator._async_update_data()

        for param in POLLED_PARAMS:
            mock_client.get.assert_any_call(param)
            assert data[param] == f"{param}_val"


class TestSubsequentPolls:
    """Test that subsequent polls only fetch polled params."""

    async def test_does_not_refetch_static_params(self, coordinator, mock_client):
        all_responses = {p: f"{p}_val" for p in POLLED_PARAMS + STATIC_PARAMS}
        mock_client.get = AsyncMock(side_effect=lambda p: all_responses[p])

        # First poll
        await coordinator._async_update_data()
        mock_client.get.reset_mock()

        # Second poll - only polled params
        polled_responses = {p: f"{p}_val2" for p in POLLED_PARAMS}
        mock_client.get = AsyncMock(side_effect=lambda p: polled_responses[p])

        data = await coordinator._async_update_data()

        # Static params should retain first poll values
        for param in STATIC_PARAMS:
            assert data[param] == f"{param}_val"

        # Polled params should have new values
        for param in POLLED_PARAMS:
            assert data[param] == f"{param}_val2"

    async def test_static_params_not_called_on_second_poll(
        self, coordinator, mock_client
    ):
        all_responses = {p: f"{p}_val" for p in POLLED_PARAMS + STATIC_PARAMS}
        mock_client.get = AsyncMock(side_effect=lambda p: all_responses[p])

        await coordinator._async_update_data()
        mock_client.get.reset_mock()

        polled_responses = {p: f"{p}_val2" for p in POLLED_PARAMS}
        mock_client.get = AsyncMock(side_effect=lambda p: polled_responses[p])

        await coordinator._async_update_data()

        called_params = [call.args[0] for call in mock_client.get.call_args_list]
        for param in STATIC_PARAMS:
            assert param not in called_params


class TestErrorHandling:
    """Test coordinator error handling."""

    async def test_connection_error_raises_update_failed(
        self, coordinator, mock_client
    ):
        mock_client.get = AsyncMock(side_effect=ConnectionError("port gone"))

        with pytest.raises(UpdateFailed, match="port gone"):
            await coordinator._async_update_data()

    async def test_oserror_raises_update_failed(self, coordinator, mock_client):
        mock_client.get = AsyncMock(side_effect=OSError("device gone"))

        with pytest.raises(UpdateFailed, match="device gone"):
            await coordinator._async_update_data()

    async def test_incomplete_read_raises_update_failed(self, coordinator, mock_client):
        mock_client.get = AsyncMock(
            side_effect=asyncio.IncompleteReadError(b"partial", 100)
        )

        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()

    async def test_a_poll_its_owner_disconnects_keeps_the_data_it_had(
        self, coordinator, mock_client
    ):
        responses = {p: f"{p}_val" for p in POLLED_PARAMS + STATIC_PARAMS}
        mock_client.get = AsyncMock(side_effect=lambda p: responses[p])
        await coordinator.async_refresh()
        data_before = coordinator.data
        mock_client.get = AsyncMock(side_effect=DisconnectedByOwner("/dev/ttyUSB0"))

        await coordinator.async_refresh()

        assert coordinator.last_update_success
        assert coordinator.data == data_before

    async def test_single_param_timeout_skips_param(self, coordinator, mock_client):
        responses = {p: f"{p}_val" for p in POLLED_PARAMS + STATIC_PARAMS}

        def get_with_timeout(p):
            if p == "osd":
                raise TimeoutError()
            return responses[p]

        mock_client.get = AsyncMock(side_effect=get_with_timeout)

        data = await coordinator._async_update_data()

        assert "osd" not in data
        assert data["scalemode"] == "scalemode_val"

    async def test_all_params_timeout_raises_update_failed(
        self, coordinator, mock_client
    ):
        mock_client.get = AsyncMock(side_effect=asyncio.TimeoutError)

        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()


class TestConnection:
    """Test coordinator manages client connection."""

    async def test_setup_connects_client(self, coordinator, mock_client):
        mock_client.connected = False
        all_responses = {p: f"{p}_val" for p in POLLED_PARAMS + STATIC_PARAMS}
        mock_client.get = AsyncMock(side_effect=lambda p: all_responses[p])

        await coordinator._async_setup()
        await coordinator._async_update_data()

        mock_client.connect.assert_called_once()

    async def test_disconnect_closes_client(self, coordinator, mock_client):
        await coordinator.async_disconnect()

        mock_client.disconnect.assert_called_once()


class TestSendCommand:
    """Test the public send_command API."""

    async def test_delegates_set_to_client(self, coordinator, mock_client):
        mock_client.set = AsyncMock()

        await coordinator.async_set("scalemode", "auto")

        mock_client.set.assert_called_once_with("scalemode", "auto")

    async def test_delegates_set_without_value(self, coordinator, mock_client):
        mock_client.set = AsyncMock()

        await coordinator.async_set("hotplug")

        mock_client.set.assert_called_once_with("hotplug", None)

    async def test_transport_error_raises_homeassistant_error(
        self, coordinator, mock_client
    ):
        from homeassistant.exceptions import HomeAssistantError

        mock_client.set = AsyncMock(side_effect=OSError("port dead"))

        with pytest.raises(HomeAssistantError, match="port dead"):
            await coordinator.async_set("scalemode", "auto")

    async def test_timeout_raises_homeassistant_error(self, coordinator, mock_client):
        from homeassistant.exceptions import HomeAssistantError

        mock_client.set = AsyncMock(side_effect=asyncio.TimeoutError)

        with pytest.raises(HomeAssistantError):
            await coordinator.async_set("scalemode", "auto")


class TestSignalCoordinator:
    """Test the signal status coordinator."""

    @pytest.fixture
    def signal_coordinator(
        self, hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_client
    ) -> ArcanaSignalCoordinator:
        coord = ArcanaSignalCoordinator(
            hass,
            mock_config_entry,
            mock_client,
            static_data={"ver": "1.0", "serial": "SN001"},
        )
        return coord

    async def test_polls_signal_params(self, signal_coordinator, mock_client):
        get_responses = {p: f"{p}_val" for p in SIGNAL_POLLED_PARAMS}
        mock_client.get = AsyncMock(side_effect=lambda p: get_responses[p])
        status_responses = {p: f"{p}_status" for p in STATUS_PARAMS}
        mock_client.get_status = AsyncMock(side_effect=lambda p: status_responses[p])

        data = await signal_coordinator._async_update_data()

        for param in SIGNAL_POLLED_PARAMS:
            mock_client.get.assert_any_call(param)
            assert data[param] == f"{param}_val"
        for param in STATUS_PARAMS:
            mock_client.get_status.assert_any_call(param)
            assert data[param] == f"{param}_status"

    async def test_a_poll_its_owner_disconnects_keeps_the_data_it_had(
        self, signal_coordinator, mock_client
    ):
        mock_client.get = AsyncMock(return_value="on")
        mock_client.get_status = AsyncMock(return_value="none")
        await signal_coordinator.async_refresh()
        data_before = signal_coordinator.data
        mock_client.get = AsyncMock(side_effect=DisconnectedByOwner("/dev/ttyUSB0"))

        await signal_coordinator.async_refresh()

        assert signal_coordinator.last_update_success
        assert signal_coordinator.data == data_before

    async def test_includes_static_data(self, signal_coordinator, mock_client):
        get_responses = {p: f"{p}_val" for p in SIGNAL_POLLED_PARAMS}
        mock_client.get = AsyncMock(side_effect=lambda p: get_responses[p])
        mock_client.get_status = AsyncMock(return_value="ok")

        data = await signal_coordinator._async_update_data()

        assert data["ver"] == "1.0"
        assert data["serial"] == "SN001"

    async def test_default_interval_is_30_seconds(self, signal_coordinator):
        assert signal_coordinator.update_interval == timedelta(seconds=30)

    async def test_custom_interval(self, hass, mock_config_entry, mock_client):
        coord = ArcanaSignalCoordinator(
            hass,
            mock_config_entry,
            mock_client,
            static_data={"ver": "1.0", "serial": "SN001"},
            poll_interval=60,
        )
        assert coord.update_interval == timedelta(seconds=60)

    async def test_does_not_poll_settings_params(self, signal_coordinator, mock_client):
        get_responses = {p: f"{p}_val" for p in SIGNAL_POLLED_PARAMS}
        mock_client.get = AsyncMock(side_effect=lambda p: get_responses[p])
        mock_client.get_status = AsyncMock(return_value="ok")

        await signal_coordinator._async_update_data()

        called_params = [call.args[0] for call in mock_client.get.call_args_list]
        assert "scalemode" not in called_params
        assert "hdrmode" not in called_params


class TestSignalParamThatNeverAnswers:
    """Test the signal coordinator's handling of params that never answer."""

    @pytest.fixture
    def signal_coordinator(
        self, hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_client
    ) -> ArcanaSignalCoordinator:
        mock_client.get_status = AsyncMock(return_value="ok")
        return ArcanaSignalCoordinator(
            hass,
            mock_config_entry,
            mock_client,
            static_data={"ver": "1.0", "serial": "SN001"},
        )

    @staticmethod
    def get_with_silent(silent: set[str]):
        def get(param: str) -> str:
            if param in silent:
                raise TimeoutError()
            return f"{param}_val"

        return AsyncMock(side_effect=get)

    @staticmethod
    def polled(mock_client) -> list[str]:
        return [call.args[0] for call in mock_client.get.call_args_list]

    async def poll(self, signal_coordinator, times: int) -> dict[str, str]:
        data: dict[str, str] = {}
        for _ in range(times):
            data = await signal_coordinator._async_update_data()
        return data

    async def test_unanswered_param_is_absent_from_data(
        self, signal_coordinator, mock_client
    ):
        mock_client.get = self.get_with_silent({"txtmds"})

        data = await signal_coordinator._async_update_data()

        assert "txtmds" not in data
        assert data["audiopcm"] == "audiopcm_val"

    async def test_keeps_polling_unanswered_param_until_it_has_timed_out_three_times(
        self, signal_coordinator, mock_client
    ):
        mock_client.get = self.get_with_silent({"txtmds"})

        await self.poll(signal_coordinator, 3)

        assert self.polled(mock_client).count("txtmds") == 3

    async def test_stops_polling_param_that_never_answered(
        self, signal_coordinator, mock_client
    ):
        mock_client.get = self.get_with_silent({"txtmds"})

        await self.poll(signal_coordinator, 5)

        assert self.polled(mock_client).count("txtmds") == 3

    async def test_keeps_polling_params_that_answer(
        self, signal_coordinator, mock_client
    ):
        mock_client.get = self.get_with_silent({"txtmds"})

        await self.poll(signal_coordinator, 5)

        for param in SIGNAL_POLLED_PARAMS:
            if param != "txtmds":
                assert self.polled(mock_client).count(param) == 5

    async def test_keeps_polling_param_that_answered_before_timing_out(
        self, signal_coordinator, mock_client
    ):
        mock_client.get = self.get_with_silent(set())
        await signal_coordinator._async_update_data()

        mock_client.get = self.get_with_silent({"txtmds"})
        await self.poll(signal_coordinator, 5)

        assert self.polled(mock_client).count("txtmds") == 5

    async def test_param_that_answers_within_three_polls_keeps_polling(
        self, signal_coordinator, mock_client
    ):
        mock_client.get = self.get_with_silent({"txtmds"})
        await self.poll(signal_coordinator, 2)

        mock_client.get = self.get_with_silent(set())
        data = await self.poll(signal_coordinator, 1)
        assert data["txtmds"] == "txtmds_val"

        mock_client.get = self.get_with_silent({"txtmds"})
        await self.poll(signal_coordinator, 5)

        assert self.polled(mock_client).count("txtmds") == 5
