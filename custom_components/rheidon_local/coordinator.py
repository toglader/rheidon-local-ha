"""DataUpdateCoordinator for the Rheidon local (OCPP) integration."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import CONF_ID_TAG, POLL_INTERVAL

_LOGGER = logging.getLogger(__name__)


def flatten_meter_values(payload: Any) -> dict[str, Any]:
    """Flatten an OCPP MeterValues payload into per-phase <measurand>_<phase> keys."""
    out: dict[str, Any] = {}
    if not isinstance(payload, dict):
        return out
    for mv in payload.get("meterValue") or []:
        if not isinstance(mv, dict):
            continue
        for sv in mv.get("sampledValue") or []:
            if not isinstance(sv, dict):
                continue
            measurand = sv.get("measurand")
            phase = sv.get("phase")
            value = sv.get("value")
            if measurand and phase:
                key = f"{str(measurand).lower()}_{str(phase).lower()}"
                try:
                    out[key] = float(value)
                except (TypeError, ValueError):
                    out[key] = value
    return out


class RheidonLocalCoordinator(DataUpdateCoordinator):
    """Poll the CSMS for the latest charge-point state."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, csms: Any) -> None:
        self.csms = csms
        self._entry = entry
        super().__init__(
            hass,
            _LOGGER,
            name="rheidon_local",
            update_interval=timedelta(seconds=POLL_INTERVAL),
        )

    @property
    def cp_id(self) -> str | None:
        # Prefer a live connection; fall back to any charge point we have seen
        # so entities keep their identity while the charger is offline.
        live = self.csms.connected_charge_points()
        if live:
            return live[0]
        known = self.csms.list_charge_points()
        return known[0] if known else None

    @property
    def cards(self) -> list[str]:
        return [str(c) for c in (self.data.get("cards") or [])]

    @property
    def active_id_tag(self) -> str:
        """The configured idTag, or the first card reported by the charger."""
        configured = (self._entry.data.get(CONF_ID_TAG) or "").strip()
        if configured:
            return configured
        cards = self.cards
        return cards[0] if cards else ""

    async def _async_update_data(self) -> dict[str, Any]:
        cp_id = self.cp_id
        if cp_id is None:
            return {"connected": False, "cp_id": None}
        connected = self.csms.is_connected(cp_id)
        state = self.csms.get_state(cp_id)
        meter = flatten_meter_values(state.get("last_meter_values"))

        energies = [meter.get(f"energy_l{i}") for i in (1, 2, 3)]
        total_wh = None
        if all(v is not None for v in energies):
            total_wh = sum(float(v) for v in energies)

        powers = [meter.get(f"power_l{i}") for i in (1, 2, 3)]
        total_power_w = None
        if all(v is not None for v in powers):
            total_power_w = sum(float(v) for v in powers)

        status = None
        statuses = state.get("statuses") or {}
        for cid in ("1", "0"):
            if cid in statuses and statuses[cid].get("status"):
                status = statuses[cid].get("status")
                break

        result: dict[str, Any] = {
            "connected": connected,
            "cp_id": cp_id,
            "boot": state.get("boot") or {},
            "status": status,
            "current": state.get("current"),
            "charging_mode": state.get("charging_mode"),
            "snapshot": state.get("snapshot") or {},
            "cards": state.get("cards") or [],
            "cards_str": ", ".join(str(c) for c in (state.get("cards") or [])),
            "delay": state.get("delay"),
            "total_energy_kwh": (total_wh / 1000.0) if total_wh is not None else None,
            "total_power_w": total_power_w,
        }
        result.update(meter)  # voltage_l1, current_l1, power_l1, energy_l1, ...
        return result
