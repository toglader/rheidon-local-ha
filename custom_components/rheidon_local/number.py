"""Number platform for the Rheidon local (OCPP) integration (charge current)."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfElectricCurrent
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CURRENT_MAX, CURRENT_MIN, DOMAIN
from .coordinator import RheidonLocalCoordinator
from .entity import RheidonLocalEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: RheidonLocalCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities([RheidonLocalChargeCurrentNumber(coordinator)])


class RheidonLocalChargeCurrentNumber(RheidonLocalEntity, NumberEntity):
    """Charge current limit (6–16 A)."""

    _attr_translation_key = "charge_current"
    _attr_device_class = NumberDeviceClass.CURRENT
    _attr_native_unit_of_measurement = UnitOfElectricCurrent.AMPERE
    _attr_native_step = 1
    _attr_native_min_value = float(CURRENT_MIN)
    _attr_native_max_value = float(CURRENT_MAX)

    def __init__(self, coordinator: RheidonLocalCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = "rheidon_local_charge_current"

    @property
    def native_value(self) -> float | None:
        raw = self.data.get("current")
        if raw in (None, ""):
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    async def async_set_native_value(self, value: float) -> None:
        try:
            await self.send_command(
                "SetCurrent", {"connectorId": 1, "current": int(value)}
            )
        except HomeAssistantError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HomeAssistantError(f"failed to set current: {exc}") from exc
        await self.coordinator.async_request_refresh()
