"""Global test fixtures for the HDFury Arcana integration."""

from __future__ import annotations

import asyncio
import logging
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


@pytest.fixture(autouse=True)
def no_unexpected_error_logs(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """Fail a test that logs an error it does not assert on.

    A test that expects an error asserts on it through caplog and then calls
    caplog.clear(), which tells this check the error was expected.
    """
    yield
    errors = [
        record
        for phase in ("setup", "call")
        for record in caplog.get_records(phase)
        if record.levelno >= logging.ERROR
    ]
    if errors:
        pytest.fail(
            "Logged errors the test does not assert on:\n"
            + "\n".join(f"{r.name}: {r.getMessage()}" for r in errors),
            pytrace=False,
        )


ARCANA_SETTINGS: dict[str, str] = {
    "scalemode": "auto",
    "audiomode": "auto",
    "hdrmode": "auto",
    "hdrcustomvalue": "1000",
    "hdrboostvalue": "0",
    "lldvtohdrmode": "off",
    "lldvtohdrprimmode": "bt2020",
    "lldvtohdrminlumvalue": "0",
    "lldvtohdrmaxlumvalue": "1000",
    "earcsel": "on",
    "arcsel": "off",
    "audsource": "hdmi",
    "earcdelaymode": "off",
    "earcdelayvalue": "0",
    "osdcolorvalue": "0",
    "osdmode": "on",
    "osdfade": "0",
    "rxin5v": "on",
    "txhpd": "on",
    "txtmds": "on",
    "audiochtx": "2",
    "audiopcm": "on",
}
"""A value of the kind a real Arcana answers for each parameter it is asked for."""


class FakeConnection:
    """One client's connection to a fake port."""

    def __init__(self, port: FakePort) -> None:
        self.reader = asyncio.StreamReader()
        self._port = port

    def write(self, data: bytes) -> None:
        self._port.answer(data)

    def close(self) -> None:
        """Close the connection."""
        self._port.clients.remove(self)

    async def wait_closed(self) -> None:
        """Wait for the connection to close."""


class FakePort:
    """A port with an Arcana on its far end, which sends each reply to every client."""

    def __init__(self, arcana: ArcanaOnEveryPort, name: str) -> None:
        self.clients: list[FakeConnection] = []
        self._arcana = arcana
        self._name = name

    def answer(self, data: bytes) -> None:
        if not self._arcana.powered:
            return
        if (link_drop := self._arcana.link_drop) is not None:
            asyncio.get_running_loop().call_soon(self._drop, link_drop)
            return
        args = data.decode().removeprefix("#arcana get ").split()
        if args == ["ver"]:
            reply = f"ARCANA VER: {self._arcana.firmware_version}"
        elif args == ["serial"]:
            serial_number = self._arcana.other_arcanas.get(
                self._name, self._arcana.serial_number
            )
            reply = f"serial {serial_number}"
        elif args[0] == "status":
            reply = f"{args[1].upper()}: none"
        else:
            reply = f"{args[0]} {ARCANA_SETTINGS[args[0]]}"
        # The reply arrives after the command has crossed the wire, so a client
        # waiting on it lets other clients send in the meantime.
        asyncio.get_running_loop().call_soon(self._send, reply)

    def _drop(self, error: BaseException) -> None:
        for client in self.clients:
            client.reader.set_exception(error)

    def _send(self, reply: str) -> None:
        for client in self.clients:
            client.reader.feed_data(f"{reply}\r\n".encode())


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
    missing_ports: set[str] = field(default_factory=set)
    """Ports whose device is not there, such as an unplugged USB adapter."""
    other_names: dict[str, str] = field(default_factory=dict)
    """The port that each name here is another name for."""
    shares_stream: bool = False
    """Whether a port open to one client lets another open it too, rather than
    refusing it. The clients then share one byte stream."""
    powered: bool = True
    """Whether the Arcana answers commands. A port to an Arcana that is off
    still opens."""
    link_drop: BaseException | None = None
    """The error that a command's reply raises instead of arriving, as when the
    link drops mid-command. The connection that saw it stays open until its
    client closes it."""
    ports: dict[str, FakePort] = field(default_factory=dict)

    def open_connections(self) -> int:
        """Count the connections that clients hold open, across every port."""
        return sum(len(port.clients) for port in self.ports.values())


@pytest.fixture
def arcana_on_every_port() -> Iterator[ArcanaOnEveryPort]:
    """Put a fake Arcana on the far end of every port the integration opens."""
    arcana = ArcanaOnEveryPort()

    async def open_arcana(*, url, **settings):
        arcana.opened_urls.append(url)
        name = arcana.other_names.get(url, url)
        if name in arcana.dead_ports:
            raise SerialException(f"Could not open port {url}")
        if name in arcana.missing_ports:
            raise FileNotFoundError(f"No such file or directory: {url!r}")
        port = arcana.ports.setdefault(name, FakePort(arcana, name))
        if port.clients and not arcana.shares_stream:
            raise SerialException(f"Port {url} is already open")
        connection = FakeConnection(port)
        port.clients.append(connection)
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
