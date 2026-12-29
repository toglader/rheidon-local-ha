"""Binary sensor platform for the Rheidon local (OCPP) integration."""

from __future__ import annotations

from typing import Any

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


def _to_bool(value: Any) -> bool:
    """Coerce a Rheidon value to bool (the charger reports "True"/"False" strings)."""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in ("true", "1", "yes", "on", "t")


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
            RheidonLocalAc500Status(coordinator),
            RheidonLocalAc500Pair(coordinator),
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


class RheidonLocalAc500Status(RheidonLocalEntity, BinarySensorEntity):
    """Whether the paired AC500 battery/inverter is active."""

    _attr_translation_key = "ac500_status"

    def __init__(self, coordinator: RheidonLocalCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = "rheidon_local_ac500_status"

    @property
    def is_on(self) -> bool:
        # Prefer the dynamic ReportAC500Status value; fall back to the snapshot.
        value = self.data.get("ac500_status")
        if value is None:
            value = (self.data.get("snapshot") or {}).get("ac500Status")
        return _to_bool(value)


class RheidonLocalAc500Pair(RheidonLocalEntity, BinarySensorEntity):
    """Whether an AC500 battery/inverter is paired to the charger."""

    _attr_translation_key = "ac500_pair"

    def __init__(self, coordinator: RheidonLocalCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = "rheidon_local_ac500_pair"

    @property
    def is_on(self) -> bool:
        return _to_bool((self.data.get("snapshot") or {}).get("ac500PairStatus"))
