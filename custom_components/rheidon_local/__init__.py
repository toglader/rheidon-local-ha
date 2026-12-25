"""Rheidon local (OCPP) integration — runs a local CSMS the charger connects to."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import CONF_PORT, DOMAIN
from .coordinator import RheidonLocalCoordinator
from .csms import OcppProbeServer
from .scheduler import run_scheduler

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.BUTTON,
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    port = int(entry.data[CONF_PORT])

    csms = OcppProbeServer(
        host="0.0.0.0",
        port=port,
        log=lambda msg: _LOGGER.debug("%s", msg),
    )
    await csms.start()

    coordinator = RheidonLocalCoordinator(hass, entry, csms)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "csms": csms,
        "coordinator": coordinator,
    }
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Start the charging scheduler as a background task.
    hass.data[DOMAIN][entry.entry_id]["scheduler_task"] = hass.loop.create_task(
        run_scheduler(hass, entry)
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        data = hass.data[DOMAIN].pop(entry.entry_id, None)
        if data:
            if data.get("scheduler_task"):
                data["scheduler_task"].cancel()
            await data["csms"].stop()
    return unload_ok
