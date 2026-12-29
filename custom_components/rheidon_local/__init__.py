"""Rheidon local (OCPP) integration — runs a local CSMS the charger connects to."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import (
    CONF_CHARGER_IP,
    CONF_PORT,
    CONF_RELAY,
    CONF_RELAY_URL,
    DEFAULT_RELAY_URL,
    DOMAIN,
)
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

    relay_enabled = bool(entry.options.get(CONF_RELAY, False))
    relay_url = (entry.options.get(CONF_RELAY_URL) or "").strip() or DEFAULT_RELAY_URL
    allowed_ip = (entry.data.get(CONF_CHARGER_IP) or "").strip() or None

    csms = OcppProbeServer(
        host="0.0.0.0",
        port=port,
        log=lambda msg: _LOGGER.debug("%s", msg),
        relay_url=relay_url if relay_enabled else None,
        allowed_ip=allowed_ip,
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


async def async_update_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Restart the CSMS only when the listen port or cloud-relay settings change."""
    data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if not data:
        return

    port = int(entry.data[CONF_PORT])
    relay_enabled = bool(entry.options.get(CONF_RELAY, False))
    relay_url = (entry.options.get(CONF_RELAY_URL) or "").strip() or DEFAULT_RELAY_URL
    new_relay = relay_url if relay_enabled else None
    allowed_ip = (entry.data.get(CONF_CHARGER_IP) or "").strip() or None

    csms = data["csms"]
    if port == csms.port and new_relay == csms.relay_url and allowed_ip == csms.allowed_ip:
        return

    _LOGGER.debug(
        "CSMS settings changed; restarting listener (relay=%r, allowed_ip=%r)",
        new_relay, allowed_ip,
    )
    await csms.stop()
    new_csms = OcppProbeServer(
        host="0.0.0.0",
        port=port,
        log=lambda msg: _LOGGER.debug("%s", msg),
        relay_url=new_relay,
        allowed_ip=allowed_ip,
    )
    await new_csms.start()
    data["csms"] = new_csms
    data["coordinator"].csms = new_csms


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        data = hass.data[DOMAIN].pop(entry.entry_id, None)
        if data:
            if data.get("scheduler_task"):
                data["scheduler_task"].cancel()
            await data["csms"].stop()
    return unload_ok
