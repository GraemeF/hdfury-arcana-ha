"""Tests for the HDFury Arcana config flow."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.components.usb import (
    SerialDevice,
    async_register_serial_port_scanner,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import SerialPortSelector
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import WebSocketGenerator

from custom_components.hdfury_arcana.const import DOMAIN

from .conftest import ArcanaOnEveryPort

PROXY_PORT = "esphome-hass://esphome/01JAUX2ENTRY?port_name=RS232"


def _make_client_mock(ver="1.0", serial="SN001"):
    """Create a mock ArcanaSerialClient that returns given ver/serial."""
    mock_client = AsyncMock()
    mock_client.get = AsyncMock(side_effect=lambda p: {"ver": ver, "serial": serial}[p])
    mock_client.disconnect = AsyncMock()
    return mock_client


async def _start_flow(hass: HomeAssistant):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )


async def _choose_port(hass: HomeAssistant, port: str):
    result = await _start_flow(hass)
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"serial_port": port}
    )


class TestUserStep:
    """Test the port step."""

    async def test_offers_the_ports_in_home_assistants_port_list(
        self, hass: HomeAssistant, hass_ws_client: WebSocketGenerator
    ):
        result = await _start_flow(hass)

        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "user"
        (port_field,) = result["data_schema"].schema.values()
        assert isinstance(port_field, SerialPortSelector)

        async_register_serial_port_scanner(
            hass,
            lambda hass: [
                SerialDevice(
                    device=PROXY_PORT,
                    serial_number=None,
                    manufacturer="ESPHome",
                    description="AUX-2 (RS232)",
                )
            ],
        )
        client = await hass_ws_client(hass)
        await client.send_json_auto_id({"type": "usb/list_serial_ports"})
        response = await client.receive_json()

        assert PROXY_PORT in [port["device"] for port in response["result"]]

    async def test_picking_a_proxy_port_sets_it_up_as_the_entrys_port(
        self, hass: HomeAssistant, arcana_on_every_port: ArcanaOnEveryPort
    ):
        result = await _choose_port(hass, PROXY_PORT)
        await hass.async_block_till_done()

        assert result["type"] == FlowResultType.CREATE_ENTRY
        entry = result["result"]
        assert entry.data["serial_port"] == PROXY_PORT
        assert entry.unique_id == arcana_on_every_port.serial_number
        assert entry.state is ConfigEntryState.LOADED
        assert arcana_on_every_port.opened_urls == [PROXY_PORT, PROXY_PORT]

    async def test_picking_a_local_port_sets_it_up_as_the_entrys_port(
        self, hass: HomeAssistant
    ):
        with patch(
            "custom_components.hdfury_arcana.config_flow.ArcanaSerialClient"
        ) as mock_cls:
            mock_cls.return_value = _make_client_mock(ver="2.5", serial="XYZ789")
            result = await _choose_port(hass, "/dev/ttyUSB0")

        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["data"]["serial_port"] == "/dev/ttyUSB0"
        assert result["data"]["firmware_version"] == "2.5"
        assert result["data"]["serial_number"] == "XYZ789"
        assert result["result"].unique_id == "XYZ789"

    async def test_a_url_entered_by_hand_sets_it_up_as_the_entrys_port(
        self, hass: HomeAssistant, arcana_on_every_port: ArcanaOnEveryPort
    ):
        url = "esphome://aux-2.local:6053?port_name=Port%201"

        result = await _choose_port(hass, url)
        await hass.async_block_till_done()

        assert result["type"] == FlowResultType.CREATE_ENTRY
        entry = result["result"]
        assert entry.data["serial_port"] == url
        assert entry.state is ConfigEntryState.LOADED
        assert arcana_on_every_port.opened_urls == [url, url]


class TestOptionsFlow:
    """Test the options flow for configuring poll interval."""

    async def test_shows_current_interval(self, hass: HomeAssistant):
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={"serial_port": "/dev/ttyUSB0"},
            unique_id="OPT1",
        )
        entry.add_to_hass(hass)

        result = await hass.config_entries.options.async_init(entry.entry_id)

        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "init"

    async def test_saves_new_interval(self, hass: HomeAssistant):
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={"serial_port": "/dev/ttyUSB0"},
            unique_id="OPT2",
        )
        entry.add_to_hass(hass)

        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={"signal_poll_interval": 60},
        )

        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert entry.options["signal_poll_interval"] == 60


OLD_PORT = "/dev/ttyUSB0"
OLD_PORT_BY_ID = "/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_A10K1ABC-if00-port0"
NEW_PORT = "esphome-hass://esphome/01JAUX2ENTRY?port_name=RS232"
NEW_PORT_BY_URL = "esphome://aux-2.local:6053?port_name=RS232"


async def _set_up_entry_on_old_port(
    hass: HomeAssistant, arcana: ArcanaOnEveryPort, port: str = OLD_PORT
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "serial_port": port,
            "firmware_version": arcana.firmware_version,
            "serial_number": arcana.serial_number,
        },
        unique_id=arcana.serial_number,
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _reconfigure_onto(hass: HomeAssistant, entry: MockConfigEntry, port: str):
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"serial_port": port}
    )
    await hass.async_block_till_done()
    return result


async def _reconfigure_while_polling(
    hass: HomeAssistant, entry: MockConfigEntry, port: str
):
    """Reconfigure the entry while its signal poll runs."""
    signal_coordinator = entry.runtime_data.signal_coordinator
    result, _ = await asyncio.gather(
        _reconfigure_onto(hass, entry, port), signal_coordinator.async_refresh()
    )
    await hass.async_block_till_done()
    return result


async def _poll_signals(entry: MockConfigEntry) -> bool:
    """Poll the entry's signals, and say whether the poll succeeded."""
    signal_coordinator = entry.runtime_data.signal_coordinator
    await signal_coordinator.async_refresh()
    return signal_coordinator.last_update_success


def _entity_ids_of(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    registry = er.async_get(hass)
    return {
        entity.entity_id
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
    }


class TestReconfigureStep:
    """Test moving an existing entry onto another serial port."""

    async def test_offers_the_port_selector_filled_with_the_entrys_port(
        self, hass: HomeAssistant, arcana_on_every_port: ArcanaOnEveryPort
    ):
        entry = await _set_up_entry_on_old_port(hass, arcana_on_every_port)

        result = await entry.start_reconfigure_flow(hass)

        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "reconfigure"
        ((port_key, port_field),) = result["data_schema"].schema.items()
        assert isinstance(port_field, SerialPortSelector)
        assert port_key.description == {"suggested_value": OLD_PORT}

    async def test_moves_the_entry_onto_the_new_port_and_keeps_its_entities(
        self, hass: HomeAssistant, arcana_on_every_port: ArcanaOnEveryPort
    ):
        entry = await _set_up_entry_on_old_port(hass, arcana_on_every_port)
        entities_before = _entity_ids_of(hass, entry)
        arcana_on_every_port.firmware_version = "0.90"

        result = await _reconfigure_onto(hass, entry, NEW_PORT)

        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"
        assert entry.data["serial_port"] == NEW_PORT
        assert entry.data["firmware_version"] == "0.90"
        assert entry.unique_id == arcana_on_every_port.serial_number
        assert entry.state is ConfigEntryState.LOADED
        assert arcana_on_every_port.opened_urls == [OLD_PORT, NEW_PORT, NEW_PORT]
        assert entities_before
        assert _entity_ids_of(hass, entry) == entities_before

    @pytest.mark.parametrize(
        "shares_stream",
        [False, True],
        ids=["port admits one client", "port shares its stream"],
    )
    @pytest.mark.parametrize(
        ("held_port", "new_port", "other_names"),
        [
            pytest.param(OLD_PORT, OLD_PORT, {}, id="same name"),
            pytest.param(
                OLD_PORT, OLD_PORT_BY_ID, {OLD_PORT_BY_ID: OLD_PORT}, id="by-id path"
            ),
            pytest.param(
                NEW_PORT_BY_URL,
                NEW_PORT,
                {NEW_PORT_BY_URL: NEW_PORT},
                id="proxy for the same url",
            ),
        ],
    )
    async def test_moves_the_entry_onto_the_port_it_already_holds(
        self,
        hass: HomeAssistant,
        arcana_on_every_port: ArcanaOnEveryPort,
        shares_stream: bool,
        held_port: str,
        new_port: str,
        other_names: dict[str, str],
    ):
        arcana_on_every_port.shares_stream = shares_stream
        arcana_on_every_port.other_names.update(other_names)
        entry = await _set_up_entry_on_old_port(hass, arcana_on_every_port, held_port)
        arcana_on_every_port.firmware_version = "0.90"

        result = await _reconfigure_while_polling(hass, entry, new_port)

        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "reconfigure_successful"
        assert entry.data["serial_port"] == new_port
        assert entry.data["firmware_version"] == "0.90"
        assert entry.state is ConfigEntryState.LOADED
        assert arcana_on_every_port.opened_urls[-1] == new_port
        assert entry.runtime_data.coordinator.data["serial"] == (
            arcana_on_every_port.serial_number
        )
        assert await _poll_signals(entry)

    async def test_refuses_a_port_that_reaches_a_different_arcana(
        self, hass: HomeAssistant, arcana_on_every_port: ArcanaOnEveryPort
    ):
        entry = await _set_up_entry_on_old_port(hass, arcana_on_every_port)
        arcana_on_every_port.other_arcanas[NEW_PORT] = "OTHERSN"

        result = await _reconfigure_onto(hass, entry, NEW_PORT)

        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "wrong_device"
        assert entry.data["serial_port"] == OLD_PORT
        assert entry.unique_id == arcana_on_every_port.serial_number
        assert entry.state is ConfigEntryState.LOADED
        assert await _poll_signals(entry)

    async def test_shows_cannot_connect_for_a_port_that_fails(
        self, hass: HomeAssistant, arcana_on_every_port: ArcanaOnEveryPort
    ):
        entry = await _set_up_entry_on_old_port(hass, arcana_on_every_port)
        arcana_on_every_port.dead_ports.add(NEW_PORT)

        result = await _reconfigure_onto(hass, entry, NEW_PORT)

        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "reconfigure"
        assert result["errors"]["base"] == "cannot_connect"
        (port_key,) = result["data_schema"].schema.keys()
        assert port_key.description == {"suggested_value": NEW_PORT}
        assert entry.data["serial_port"] == OLD_PORT
        assert entry.state is ConfigEntryState.LOADED
        assert await _poll_signals(entry)


async def _choose_port_that_fails(
    hass: HomeAssistant, port: str, *, connect=None, get=None
):
    """Choose a port whose client fails as the given side effects say."""
    with patch(
        "custom_components.hdfury_arcana.config_flow.ArcanaSerialClient"
    ) as mock_cls:
        mock_client = AsyncMock()
        mock_client.connect = AsyncMock(side_effect=connect)
        mock_client.get = AsyncMock(side_effect=get)
        mock_cls.return_value = mock_client
        return await _choose_port(hass, port)


class TestConnectionErrors:
    """Test error handling during connection verification."""

    async def test_shows_error_on_connection_failure(self, hass: HomeAssistant):
        result = await _choose_port_that_fails(
            hass, "/dev/ttyUSB0", connect=ConnectionError("nope")
        )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"]["base"] == "cannot_connect"

    async def test_shows_error_on_timeout(self, hass: HomeAssistant):
        result = await _choose_port_that_fails(
            hass, "/dev/ttyUSB0", connect=asyncio.TimeoutError
        )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"]["base"] == "cannot_connect"

    async def test_shows_error_on_incomplete_read(self, hass: HomeAssistant):
        result = await _choose_port_that_fails(
            hass, "/dev/ttyUSB0", get=asyncio.IncompleteReadError(b"partial", 100)
        )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"]["base"] == "cannot_connect"

    async def test_keeps_the_port_entered_when_it_fails(self, hass: HomeAssistant):
        result = await _choose_port_that_fails(
            hass, "/dev/ttyACM0", connect=ConnectionError("nope")
        )

        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "user"
        assert result["errors"]["base"] == "cannot_connect"
        (port_key,) = result["data_schema"].schema.keys()
        assert port_key.description == {"suggested_value": "/dev/ttyACM0"}
