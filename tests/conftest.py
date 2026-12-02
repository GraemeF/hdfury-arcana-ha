"""Global test fixtures for the HDFury Arcana integration."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass, field
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from serialx import SerialException

from custom_components.hdfury_arcana.const import DOMAIN


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations for all tests."""
    yield


class FakeArcana:
    """Answer commands the way an Arcana does on the far end of its port."""

    def __init__(self, serial_number: str, firmware_version: str) -> None:
        self.reader = asyncio.StreamReader()
        self._serial_number = serial_number
        self._firmware_version = firmware_version

    def write(self, data: bytes) -> None:
        args = data.decode().removeprefix("#arcana get ").split()
        if args == ["ver"]:
            reply = f"ARCANA VER: {self._firmware_version}"
        elif args == ["serial"]:
            reply = f"serial {self._serial_number}"
        elif args[0] == "status":
            reply = f"{args[1].upper()}: none"
        else:
            reply = f"{args[0]} off"
        self.reader.feed_data(f"{reply}\r\n".encode())

    def close(self) -> None:
        """Close the connection."""

    async def wait_closed(self) -> None:
        """Wait for the connection to close."""


@dataclass
class ArcanaOnEveryPort:
    """An Arcana that answers on whichever port the integration opens."""

    serial_number: str = "ARCSN001"
    firmware_version: str = "0.88"
    opened_urls: list[str] = field(default_factory=list)
    other_arcanas: dict[str, str] = field(default_factory=dict)
    """The serial number of a different Arcana on each port named here."""
    dead_ports: set[str] = field(default_factory=set)
    """Ports that fail to open."""


@pytest.fixture
def arcana_on_every_port() -> Iterator[ArcanaOnEveryPort]:
    """Put a fake Arcana on the far end of every port the integration opens."""
    arcana = ArcanaOnEveryPort()

    async def open_arcana(*, url, **settings):
        arcana.opened_urls.append(url)
        if url in arcana.dead_ports:
            raise SerialException(f"Could not open port {url}")
        connection = FakeArcana(
            serial_number=arcana.other_arcanas.get(url, arcana.serial_number),
            firmware_version=arcana.firmware_version,
        )
        return connection.reader, connection

    with patch(
        "custom_components.hdfury_arcana.serial_client.open_serial_connection",
        side_effect=open_arcana,
    ):
        yield arcana


@pytest.fixture
def mock_config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Create a mock config entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"serial_port": "/dev/ttyUSB0"},
        unique_id="ABC123",
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def mock_client():
    """Create a mock serial client."""
    client = AsyncMock()
    client.connected = True
    return client
