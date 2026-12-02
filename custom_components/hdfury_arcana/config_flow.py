"""Config flow for the HDFury Arcana integration."""

from __future__ import annotations

import asyncio
import logging
from contextlib import AbstractAsyncContextManager, nullcontext

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.selector import SerialPortSelector

from .const import DOMAIN
from .coordinator import DEFAULT_SIGNAL_POLL_INTERVAL
from .serial_client import ArcanaSerialClient

_LOGGER = logging.getLogger(__name__)

PORT_SCHEMA = vol.Schema({vol.Required("serial_port"): SerialPortSelector()})


def _port_released_by(
    entry: config_entries.ConfigEntry,
) -> AbstractAsyncContextManager[None]:
    """Have a loaded entry let go of its port, which the new port may be."""
    if entry.state is not ConfigEntryState.LOADED:
        return nullcontext()
    return entry.runtime_data.coordinator.port_released()


class ArcanaOptionsFlow(config_entries.OptionsFlow):
    """Handle options for HDFury Arcana."""

    async def async_step_init(
        self, user_input: dict[str, int] | None = None
    ) -> FlowResult:
        """Handle the options form."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = self.config_entry.options.get(
            "signal_poll_interval", DEFAULT_SIGNAL_POLL_INTERVAL
        )
        schema = vol.Schema(
            {
                vol.Required("signal_poll_interval", default=current): vol.All(
                    int, vol.Range(min=5, max=300)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)


class ArcanaConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for HDFury Arcana."""

    VERSION = 1

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> ArcanaOptionsFlow:
        """Get the options flow handler."""
        return ArcanaOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, str] | None = None
    ) -> FlowResult:
        """Handle the port step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            serial_port = user_input["serial_port"]
            info = await self._identify_arcana(serial_port, errors)
            if info is not None:
                await self.async_set_unique_id(info["serial_number"])
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="HDFury Arcana",
                    data={
                        "serial_port": serial_port,
                        "firmware_version": info["firmware_version"],
                        "serial_number": info["serial_number"],
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                PORT_SCHEMA, user_input or {}
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, str] | None = None
    ) -> FlowResult:
        """Move an existing entry onto another serial port."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            serial_port = user_input["serial_port"]
            async with _port_released_by(entry):
                info = await self._identify_arcana(serial_port, errors)
            if info is not None:
                await self.async_set_unique_id(info["serial_number"])
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        "serial_port": serial_port,
                        "firmware_version": info["firmware_version"],
                    },
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                PORT_SCHEMA, user_input or entry.data
            ),
            errors=errors,
        )

    async def _identify_arcana(
        self, serial_port: str, errors: dict[str, str]
    ) -> dict[str, str] | None:
        """Identify the Arcana on the port, or record in errors why it could not."""
        try:
            return await self._validate_connection(serial_port)
        except TimeoutError, ConnectionError, asyncio.IncompleteReadError, OSError:
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error while identifying the Arcana")
            errors["base"] = "unknown"
        return None

    async def _validate_connection(self, serial_port: str) -> dict[str, str]:
        """Validate the serial connection by querying version and serial."""
        client = ArcanaSerialClient(serial_port)
        try:
            await client.connect()
            firmware = await client.get("ver")
            serial = await client.get("serial")
            return {"firmware_version": firmware, "serial_number": serial}
        finally:
            await client.disconnect()
