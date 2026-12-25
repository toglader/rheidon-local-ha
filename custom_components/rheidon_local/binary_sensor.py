"""Binary sensor platform for the Rheidon local (OCPP) integration."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import RheidonLocalCoordinator
from .entity import RheidonLocalEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: RheidonLocalCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities(
        [
            RheidonLocalConnected(coordinator),
            RheidonLocalCharging(coordinator),
        ]
    )


class RheidonLocalConnected(RheidonLocalEntity, BinarySensorEntity):
    """Whether the charger is connected to the local CSMS."""

    _attr_translation_key = "connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: RheidonLocalCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = "rheidon_local_connected"

    @property
    def is_on(self) -> bool:
        return bool(self.data.get("connected"))


class RheidonLocalCharging(RheidonLocalEntity, BinarySensorEntity):
    """Whether the charger is actively charging."""

    _attr_translation_key = "charging"
    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING

    def __init__(self, coordinator: RheidonLocalCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = "rheidon_local_charging"

    @property
    def is_on(self) -> bool:
        return self.data.get("status") == "Charging"
