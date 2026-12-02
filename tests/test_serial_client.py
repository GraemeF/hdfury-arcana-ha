"""Tests for the HDFury Arcana serial client."""

from __future__ import annotations

import asyncio
import os
import socket
from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from serialx import SerialException

from custom_components.hdfury_arcana.serial_client import (
    ArcanaSerialClient,
    DisconnectedByOwner,
)

from .conftest import ARCANA_SETTINGS, ArcanaOnEveryPort


@pytest.fixture
def mock_serial_connection():
    """Create mock reader/writer pair simulating a serial connection."""
    reader = AsyncMock()
    writer = MagicMock()
    writer.write = MagicMock()
    writer.close = MagicMock()
    writer.wait_closed = AsyncMock()
    return reader, writer


@pytest.fixture
def client():
    """Create a serial client instance."""
    return ArcanaSerialClient("/dev/ttyUSB0")


class TestCommandFormatting:
    """Test that commands are formatted correctly for the wire."""

    async def test_get_command_sends_correct_bytes(
        self, client, mock_serial_connection
    ):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(return_value=b"auto\r\n")

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
        ):
            await client.get("scalemode")

        writer.write.assert_called_once_with(b"#arcana get scalemode\r")

    async def test_set_command_sends_correct_bytes(
        self, client, mock_serial_connection
    ):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(return_value=b"ok\r\n")

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
        ):
            await client.set("scalemode", "auto")

        writer.write.assert_called_once_with(b"#arcana set scalemode auto\r")

    async def test_set_command_without_value(self, client, mock_serial_connection):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(return_value=b"ok\r\n")

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
        ):
            await client.set("hotplug")

        writer.write.assert_called_once_with(b"#arcana set hotplug\r")


class TestResponseParsing:
    """Test that responses are parsed correctly."""

    async def test_strips_param_name_from_response(
        self, client, mock_serial_connection
    ):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(return_value=b"scalemode auto\r\n")

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
        ):
            result = await client.get("scalemode")

        assert result == "auto"

    async def test_handles_response_with_no_param_prefix(
        self, client, mock_serial_connection
    ):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(return_value=b"ok\r\n")

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
        ):
            result = await client.get("hotplug")

        assert result == "ok"

    async def test_parses_ver_response_with_arcana_prefix(
        self, client, mock_serial_connection
    ):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(return_value=b"ARCANA VER: 0.88\r\n")

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
        ):
            result = await client.get("ver")

        assert result == "0.88"

    async def test_get_status_sends_correct_command(
        self, client, mock_serial_connection
    ):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(
            return_value=b"RX: 4K23.97 297MHz 444 BT709 8b\r\n"
        )

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
        ):
            result = await client.get_status("rx")

        writer.write.assert_called_once_with(b"#arcana get status rx\r")
        assert result == "4K23.97 297MHz 444 BT709 8b"

    async def test_get_status_strips_prefix(self, client, mock_serial_connection):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(return_value=b"TXCAPS: LG TV: 4K60 444 BT2020\r\n")

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
        ):
            result = await client.get_status("txcaps")

        assert result == "LG TV: 4K60 444 BT2020"

    async def test_get_status_eaud_prefix(self, client, mock_serial_connection):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(return_value=b"EAUD: LPCM 44.1kHz 2.0ch 24bit\r\n")

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
        ):
            result = await client.get_status("earc")

        assert result == "LPCM 44.1kHz 2.0ch 24bit"

    async def test_get_status_empty_response(self, client, mock_serial_connection):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(return_value=b"SPD:\r\n")

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
        ):
            result = await client.get_status("spd")

        assert result == ""

    async def test_handles_negative_values(self, client, mock_serial_connection):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(return_value=b"hdrboostvalue -500\r\n")

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
        ):
            result = await client.get("hdrboostvalue")

        assert result == "-500"


class TestTimeout:
    """Test command timeout behaviour."""

    async def test_raises_on_read_timeout(self, client, mock_serial_connection):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(side_effect=asyncio.TimeoutError)

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
            pytest.raises(asyncio.TimeoutError),
        ):
            await client.get("scalemode")


class TestTimeoutDoesNotDisconnect:
    """Test that a command timeout doesn't mark the connection as dead."""

    async def test_timeout_keeps_connection_alive(self, client, mock_serial_connection):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(side_effect=asyncio.TimeoutError)

        client._reader = reader
        client._writer = writer
        client._connected = True

        with pytest.raises(asyncio.TimeoutError):
            await client.get("osd")

        assert client.connected


class TestLocking:
    """Test that serial access is serialised through the lock."""

    async def test_concurrent_commands_are_serialised(
        self, client, mock_serial_connection
    ):
        reader, writer = mock_serial_connection
        call_order = []

        async def slow_read(*args, **kwargs):
            call_order.append("read_start")
            await asyncio.sleep(0.05)
            call_order.append("read_end")
            return b"ok\r\n"

        reader.readuntil = slow_read

        with (
            patch.object(client, "_reader", reader),
            patch.object(client, "_writer", writer),
            patch.object(client, "_connected", True),
        ):
            await asyncio.gather(
                client.get("scalemode"),
                client.get("audiomode"),
            )

        # If serialised, reads never overlap
        assert call_order == [
            "read_start",
            "read_end",
            "read_start",
            "read_end",
        ]


class TestConnection:
    """Test connect and disconnect behaviour."""

    async def test_connect_opens_serial_port(self, client):
        mock_reader = AsyncMock()
        mock_writer = AsyncMock()

        with patch(
            "custom_components.hdfury_arcana.serial_client.open_serial_connection",
            new_callable=AsyncMock,
            return_value=(mock_reader, mock_writer),
        ) as mock_open:
            await client.connect()

        mock_open.assert_called_once_with(
            url="/dev/ttyUSB0", baudrate=19200, byte_size=8, parity="N", stopbits=1
        )
        assert client.connected

    async def test_serial_error_on_open_is_a_connection_error(self, client):
        with (
            patch(
                "custom_components.hdfury_arcana.serial_client.open_serial_connection",
                new_callable=AsyncMock,
                side_effect=SerialException("port busy"),
            ),
            pytest.raises(ConnectionError, match="port busy"),
        ):
            await client.connect()

        assert not client.connected

    async def test_unknown_network_port_name_is_a_connection_error(self, client):
        with (
            patch(
                "custom_components.hdfury_arcana.serial_client.open_serial_connection",
                new_callable=AsyncMock,
                side_effect=ValueError(
                    "Serial proxy with name 'Port 9' does not exist"
                ),
            ),
            pytest.raises(ConnectionError, match="Port 9"),
        ):
            await client.connect()

        assert not client.connected

    async def test_disconnect_closes_writer(self, client):
        mock_writer = MagicMock()
        mock_writer.close = MagicMock()
        mock_writer.wait_closed = AsyncMock()

        with (
            patch.object(client, "_writer", mock_writer),
            patch.object(client, "_connected", True),
        ):
            await client.disconnect()

        mock_writer.close.assert_called_once()
        assert not client.connected

    async def test_disconnect_clears_reader_writer_refs(self, client):
        mock_writer = MagicMock()
        mock_writer.close = MagicMock()
        mock_writer.wait_closed = AsyncMock()

        client._writer = mock_writer
        client._reader = AsyncMock()
        client._connected = True

        await client.disconnect()

        assert client._reader is None
        assert client._writer is None

    async def test_double_disconnect_is_safe(self, client):
        mock_writer = MagicMock()
        mock_writer.close = MagicMock()
        mock_writer.wait_closed = AsyncMock()

        client._writer = mock_writer
        client._connected = True

        await client.disconnect()
        await client.disconnect()

    async def test_disconnect_handles_oserror_on_close(self, client):
        mock_writer = MagicMock()
        mock_writer.close = MagicMock()
        mock_writer.wait_closed = AsyncMock(side_effect=OSError("already dead"))

        client._writer = mock_writer
        client._connected = True

        await client.disconnect()

        assert not client.connected
        assert client._writer is None

    async def test_not_connected_by_default(self, client):
        assert not client.connected


class TestReconnect:
    """Test automatic reconnection with exponential backoff."""

    async def test_reconnects_on_send_when_disconnected(self, client):
        mock_reader = AsyncMock()
        mock_reader.readuntil = AsyncMock(return_value=b"ok\r\n")
        mock_writer = MagicMock()
        mock_writer.write = MagicMock()

        with patch(
            "custom_components.hdfury_arcana.serial_client.open_serial_connection",
            new_callable=AsyncMock,
            return_value=(mock_reader, mock_writer),
        ) as mock_open:
            result = await client.get("ver")

        mock_open.assert_called_once()
        assert result == "ok"

    async def test_backoff_increases_on_repeated_failures(self, client):
        attempt_times = []

        async def failing_connect(*args, **kwargs):
            attempt_times.append(asyncio.get_event_loop().time())
            raise ConnectionError("nope")

        with (
            patch(
                "custom_components.hdfury_arcana.serial_client.open_serial_connection",
                new_callable=AsyncMock,
                side_effect=failing_connect,
            ),
            pytest.raises(ConnectionError),
        ):
            await client.get("ver")

        # Should have attempted multiple times
        assert len(attempt_times) > 1
        # Gaps between attempts should increase
        gaps = [
            attempt_times[i + 1] - attempt_times[i]
            for i in range(len(attempt_times) - 1)
        ]
        assert gaps[-1] > gaps[0]

    async def test_retries_after_serial_error_on_open(self, client):
        mock_reader = AsyncMock()
        mock_reader.readuntil = AsyncMock(return_value=b"ok\r\n")
        mock_writer = MagicMock()
        mock_writer.write = MagicMock()

        client._backoff_delay = 0

        with patch(
            "custom_components.hdfury_arcana.serial_client.open_serial_connection",
            new_callable=AsyncMock,
            side_effect=[SerialException("port busy"), (mock_reader, mock_writer)],
        ):
            result = await client.get("ver")

        assert result == "ok"

    async def test_backoff_resets_after_successful_reconnect(self, client):
        call_count = 0
        mock_reader = AsyncMock()
        mock_reader.readuntil = AsyncMock(return_value=b"ok\r\n")
        mock_writer = MagicMock()
        mock_writer.write = MagicMock()

        async def flaky_connect(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise ConnectionError("nope")
            return mock_reader, mock_writer

        with patch(
            "custom_components.hdfury_arcana.serial_client.open_serial_connection",
            new_callable=AsyncMock,
            side_effect=flaky_connect,
        ):
            await client.get("ver")

        assert client.connected
        assert client._backoff_delay == client.INITIAL_BACKOFF


class TestReleasingThePort:
    """Test letting another client have the port for a while."""

    @pytest.fixture
    def opened_port(self, mock_serial_connection):
        """Make every open of the port succeed, and count the opens."""
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(return_value=b"ok\r\n")
        with patch(
            "custom_components.hdfury_arcana.serial_client.open_serial_connection",
            new_callable=AsyncMock,
            return_value=(reader, writer),
        ) as mock_open:
            yield mock_open, writer

    async def test_closes_the_port_until_the_next_command(self, client, opened_port):
        mock_open, writer = opened_port
        await client.connect()

        async with client.port_released():
            writer.close.assert_called_once()
            assert not client.connected

        assert await client.get("ver") == "ok"
        assert mock_open.call_count == 2

    async def test_commands_wait_until_the_port_is_back(self, client, opened_port):
        mock_open, _ = opened_port
        await client.connect()

        async with client.port_released():
            command = asyncio.create_task(client.get("ver"))
            await asyncio.sleep(0)
            assert not command.done()
            assert mock_open.call_count == 1

        assert await command == "ok"
        assert mock_open.call_count == 2


class TestDisconnectIsFinal:
    """Test that a client its owner disconnected stays off the port."""

    async def test_a_command_after_disconnect_does_not_reopen_the_port(
        self, client, mock_serial_connection
    ):
        with patch(
            "custom_components.hdfury_arcana.serial_client.open_serial_connection",
            new_callable=AsyncMock,
            return_value=mock_serial_connection,
        ) as mock_open:
            await client.connect()
            await client.disconnect()

            with pytest.raises(DisconnectedByOwner):
                await client.get("ver")

        mock_open.assert_called_once()

    async def test_connect_after_disconnect_opens_the_port_again(
        self, client, mock_serial_connection
    ):
        reader, _ = mock_serial_connection
        reader.readuntil = AsyncMock(return_value=b"ok\r\n")
        with patch(
            "custom_components.hdfury_arcana.serial_client.open_serial_connection",
            new_callable=AsyncMock,
            return_value=mock_serial_connection,
        ):
            await client.connect()
            await client.disconnect()
            await client.connect()

            assert await client.get("ver") == "ok"

    async def test_disconnect_waits_for_the_command_in_flight(
        self, client, mock_serial_connection
    ):
        reader, writer = mock_serial_connection
        events = []

        async def slow_read(*args, **kwargs):
            await asyncio.sleep(0.05)
            events.append("reply read")
            return b"ok\r\n"

        reader.readuntil = slow_read
        writer.close = MagicMock(side_effect=lambda: events.append("port closed"))
        with patch(
            "custom_components.hdfury_arcana.serial_client.open_serial_connection",
            new_callable=AsyncMock,
            return_value=mock_serial_connection,
        ):
            await client.connect()
            command = asyncio.create_task(client.get("ver"))
            await asyncio.sleep(0)
            await client.disconnect()

        assert await command == "ok"
        assert events == ["reply read", "port closed"]


class TestTransportErrorMarksDisconnected:
    """Test that transport errors during commands mark connection as failed."""

    async def test_oserror_marks_disconnected(self, client, mock_serial_connection):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(side_effect=OSError("device unplugged"))

        client._reader = reader
        client._writer = writer
        client._connected = True

        with pytest.raises(OSError):
            await client.get("scalemode")

        assert not client.connected

    async def test_incomplete_read_marks_disconnected(
        self, client, mock_serial_connection
    ):
        reader, writer = mock_serial_connection
        reader.readuntil = AsyncMock(
            side_effect=asyncio.IncompleteReadError(b"partial", 100)
        )

        client._reader = reader
        client._writer = writer
        client._connected = True

        with pytest.raises(asyncio.IncompleteReadError):
            await client.get("scalemode")

        assert not client.connected


class TestTransportErrorClosesTheConnection:
    """Test that a command that fails mid-connection lets go of the port."""

    @pytest.mark.parametrize(
        "link_drop",
        [
            lambda: OSError("device unplugged"),
            lambda: asyncio.IncompleteReadError(b"scalemode", None),
        ],
        ids=["OSError", "incomplete read"],
    )
    async def test_the_next_command_reconnects_on_a_port_that_admits_one_client(
        self,
        arcana_on_every_port: ArcanaOnEveryPort,
        link_drop: Callable[[], BaseException],
    ):
        client = ArcanaSerialClient("/dev/ttyUSB0")
        await client.connect()
        error = link_drop()
        arcana_on_every_port.link_drop = error

        with pytest.raises(type(error)):
            await client.get("scalemode")
        arcana_on_every_port.link_drop = None

        assert await client.get("scalemode") == ARCANA_SETTINGS["scalemode"]
        assert arcana_on_every_port.open_connections() == 1
        await client.disconnect()


class TestRealSerialDevice:
    """Talk to a fake Arcana on the far side of a pseudo-terminal."""

    @pytest.fixture
    def arcana_pty(self):
        """Open a pseudo-terminal whose far end answers like an Arcana."""
        controller, device = os.openpty()
        yield controller, os.ttyname(device)
        os.close(device)
        os.close(controller)

    async def test_get_round_trip_over_a_tty_device_path(self, arcana_pty):
        controller, device_path = arcana_pty
        received = bytearray()
        loop = asyncio.get_running_loop()

        def answer_like_an_arcana():
            received.extend(os.read(controller, 1024))
            if received.endswith(b"\r"):
                os.write(controller, b"ARCANA VER: 0.88\r\n")

        loop.add_reader(controller, answer_like_an_arcana)
        client = ArcanaSerialClient(device_path)
        try:
            version = await client.get("ver")
        finally:
            await client.disconnect()
            loop.remove_reader(controller)

        assert version == "0.88"
        assert bytes(received) == b"#arcana get ver\r"


@pytest.mark.usefixtures("socket_enabled")
class TestNetworkPort:
    """Reach a serial port that an ESPHome device shares over the network."""

    @pytest.fixture
    def refused_port(self):
        """Return a localhost TCP port that nothing listens on."""
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    async def test_esphome_url_reaches_the_network(self, refused_port):
        client = ArcanaSerialClient(
            f"esphome://127.0.0.1:{refused_port}?port_name=arcana"
        )

        with pytest.raises(ConnectionError) as exc_info:
            await client.connect()

        causes = []
        cause = exc_info.value
        while cause is not None:
            causes.append(cause)
            cause = cause.__cause__
        assert any(isinstance(c, ConnectionRefusedError) for c in causes)
