"""Serial client for communicating with the HDFury Arcana over RS-232."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from serialx import SerialException, open_serial_connection

_LOGGER = logging.getLogger(__name__)

BAUD_RATE = 19200
COMMAND_TIMEOUT = 2.0


class DisconnectedByOwner(ConnectionError):
    """The client's owner disconnected it, so it no longer talks to the port."""


class ArcanaSerialClient:
    """Async serial client for the HDFury Arcana."""

    INITIAL_BACKOFF = 1.0
    MAX_BACKOFF = 60.0
    MAX_RETRIES = 3

    def __init__(self, port: str) -> None:
        self._port = port
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._connected = False
        self._disconnected_by_owner = False
        self._lock = asyncio.Lock()
        self._backoff_delay = self.INITIAL_BACKOFF

    @property
    def connected(self) -> bool:
        """Return whether the client is connected."""
        return self._connected

    async def connect(self) -> None:
        """Open the serial connection."""
        self._disconnected_by_owner = False
        try:
            self._reader, self._writer = await open_serial_connection(
                url=self._port, baudrate=BAUD_RATE, byte_size=8, parity="N", stopbits=1
            )
        # serialx raises ValueError when a network device has no port by that name
        except (SerialException, ValueError) as err:
            raise ConnectionError(str(err)) from err
        self._connected = True
        self._backoff_delay = self.INITIAL_BACKOFF

    async def disconnect(self) -> None:
        """Close the serial connection once the command in flight has its reply.

        No later command reopens the port. Only connect does.
        """
        async with self._lock:
            self._disconnected_by_owner = True
            await self._close()

    @asynccontextmanager
    async def port_released(self) -> AsyncIterator[None]:
        """Close the port for the duration, so that another client can open it.

        Commands wait until the duration ends, and the first of them reopens the
        port.
        """
        async with self._lock:
            await self._close()
            yield

    async def _close(self) -> None:
        if self._writer is not None:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except OSError:
                pass
        self._reader = None
        self._writer = None
        self._connected = False

    async def get(self, param: str) -> str:
        """Send a get command and return the response value."""
        response = await self._send_command(f"#arcana get {param}\r")
        # ver returns "ARCANA VER: 0.88" instead of "ver value"
        if response.startswith("ARCANA VER:"):
            return response.split(":")[-1].strip()
        parts = response.split(None, 1)
        if len(parts) > 1:
            return parts[1]
        return response

    async def get_status(self, sub: str) -> str:
        """Send a get status subcommand and return the value after the prefix."""
        response = await self._send_command(f"#arcana get status {sub}\r")
        # Response is "PREFIX: value" — strip everything up to and including first ":"
        if ":" in response:
            return response.split(":", 1)[1].strip()
        return response

    async def set(self, param: str, value: str | None = None) -> str:
        """Send a set command and return the response."""
        if value is not None:
            cmd = f"#arcana set {param} {value}\r"
        else:
            cmd = f"#arcana set {param}\r"
        return await self._send_command(cmd)

    async def _ensure_connected(self) -> None:
        """Reconnect with exponential backoff if not connected."""
        if self._connected:
            return
        if self._disconnected_by_owner:
            raise DisconnectedByOwner(f"{self._port} was disconnected")

        for attempt in range(self.MAX_RETRIES):
            try:
                await self.connect()
                return
            except ConnectionError, OSError:
                if attempt == self.MAX_RETRIES - 1:
                    raise
                _LOGGER.debug(
                    "Connection attempt %d failed, retrying in %.1fs",
                    attempt + 1,
                    self._backoff_delay,
                )
                await asyncio.sleep(self._backoff_delay)
                self._backoff_delay = min(self._backoff_delay * 2, self.MAX_BACKOFF)

    async def _send_command(self, cmd: str) -> str:
        """Send a command under lock with timeout, return stripped response."""
        async with self._lock:
            await self._ensure_connected()
            try:
                self._writer.write(cmd.encode())
                raw = await asyncio.wait_for(
                    self._reader.readuntil(b"\r\n"), timeout=COMMAND_TIMEOUT
                )
                return raw.decode().strip()
            except TimeoutError:
                raise
            except OSError, asyncio.IncompleteReadError:
                self._connected = False
                raise
