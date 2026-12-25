"""Shared base entity for the Rheidon local (OCPP) integration."""

from __future__ import annotations

from typing import Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import RheidonLocalCoordinator


class RheidonLocalEntity(CoordinatorEntity):
    """Base entity: ties entities to the coordinator and the charger device."""

    _attr_has_entity_name = True

    @property
    def data(self) -> dict[str, Any]:
        return self.coordinator.data or {}

    async def send_command(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Send an OCPP command to the charger, raising on failure/timeout."""
        cp_id = self.coordinator.cp_id
        if cp_id is None:
            raise HomeAssistantError("charger is not connected")
        result = await self.coordinator.csms.send_command(cp_id, action, payload)
        if isinstance(result, dict) and result.get("error"):
            err = result["error"]
            raise HomeAssistantError(
                f"{action} failed: {err.get('errorCode')} - {err.get('errorDescription')}"
            )
        return result

    @property
    def device_info(self) -> dict[str, Any]:
        data = self.data
        boot = data.get("boot") or {}
        cp_id = data.get("cp_id") or "charger"
        model = boot.get("chargePointModel") or "Rheidon charger"
        return {
            "identifiers": {(DOMAIN, cp_id)},
            "name": model,
            "manufacturer": boot.get("chargePointVendor") or "Rheidon Tech",
            "model": model,
            "sw_version": boot.get("firmwareVersion"),
        }
