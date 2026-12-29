"""Sensor platform for the Rheidon local (OCPP) integration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import RheidonLocalCoordinator
from .entity import RheidonLocalEntity


@dataclass(frozen=True)
class RheidonLocalSensorDescription(SensorEntityDescription):
    field: str | None = None


SENSOR_TYPES: tuple[RheidonLocalSensorDescription, ...] = (
    RheidonLocalSensorDescription(key="voltage_l1", translation_key="voltage_l1", field="voltage_l1",
        device_class=SensorDeviceClass.VOLTAGE, native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="voltage_l2", translation_key="voltage_l2", field="voltage_l2",
        device_class=SensorDeviceClass.VOLTAGE, native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="voltage_l3", translation_key="voltage_l3", field="voltage_l3",
        device_class=SensorDeviceClass.VOLTAGE, native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="current_l1", translation_key="current_l1", field="current_l1",
        device_class=SensorDeviceClass.CURRENT, native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="current_l2", translation_key="current_l2", field="current_l2",
        device_class=SensorDeviceClass.CURRENT, native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="current_l3", translation_key="current_l3", field="current_l3",
        device_class=SensorDeviceClass.CURRENT, native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="power_l1", translation_key="power_l1", field="power_l1",
        device_class=SensorDeviceClass.POWER, native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="power_l2", translation_key="power_l2", field="power_l2",
        device_class=SensorDeviceClass.POWER, native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="power_l3", translation_key="power_l3", field="power_l3",
        device_class=SensorDeviceClass.POWER, native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="power", translation_key="power", field="total_power_w",
        device_class=SensorDeviceClass.POWER, native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="energy", translation_key="energy", field="total_energy_kwh",
        device_class=SensorDeviceClass.ENERGY, native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.TOTAL_INCREASING),
    RheidonLocalSensorDescription(key="status", translation_key="status", field="status"),
    RheidonLocalSensorDescription(key="charging_current", translation_key="charging_current", field="current",
        device_class=SensorDeviceClass.CURRENT, native_unit_of_measurement=UnitOfElectricCurrent.AMPERE),
    RheidonLocalSensorDescription(key="cards", translation_key="cards", field="cards_str",
        entity_category=EntityCategory.DIAGNOSTIC),
    # AC500 battery/inverter (reported via the custom AC500MeterValues action)
    RheidonLocalSensorDescription(key="ac500_voltage_l1", translation_key="ac500_voltage_l1", field="ac500_voltage_l1",
        device_class=SensorDeviceClass.VOLTAGE, native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="ac500_voltage_l2", translation_key="ac500_voltage_l2", field="ac500_voltage_l2",
        device_class=SensorDeviceClass.VOLTAGE, native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="ac500_voltage_l3", translation_key="ac500_voltage_l3", field="ac500_voltage_l3",
        device_class=SensorDeviceClass.VOLTAGE, native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="ac500_current_l1", translation_key="ac500_current_l1", field="ac500_current_l1",
        device_class=SensorDeviceClass.CURRENT, native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="ac500_current_l2", translation_key="ac500_current_l2", field="ac500_current_l2",
        device_class=SensorDeviceClass.CURRENT, native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="ac500_current_l3", translation_key="ac500_current_l3", field="ac500_current_l3",
        device_class=SensorDeviceClass.CURRENT, native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="ac500_power_l1", translation_key="ac500_power_l1", field="ac500_power_l1",
        device_class=SensorDeviceClass.POWER, native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="ac500_power_l2", translation_key="ac500_power_l2", field="ac500_power_l2",
        device_class=SensorDeviceClass.POWER, native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="ac500_power_l3", translation_key="ac500_power_l3", field="ac500_power_l3",
        device_class=SensorDeviceClass.POWER, native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="ac500_power", translation_key="ac500_power", field="ac500_total_power_w",
        device_class=SensorDeviceClass.POWER, native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT),
    RheidonLocalSensorDescription(key="ac500_pwm", translation_key="ac500_pwm", field="ac500_pwm",
        entity_category=EntityCategory.DIAGNOSTIC),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: RheidonLocalCoordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    async_add_entities(RheidonLocalSensor(coordinator, desc) for desc in SENSOR_TYPES)


class RheidonLocalSensor(RheidonLocalEntity, SensorEntity):
    entity_description: RheidonLocalSensorDescription

    def __init__(self, coordinator: RheidonLocalCoordinator, description: RheidonLocalSensorDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"rheidon_local_{description.key}"

    @property
    def native_value(self) -> Any:
        field = self.entity_description.field or self.entity_description.key
        value = self.data.get(field)
        if value is None:
            return None
        if self.entity_description.device_class in (
            SensorDeviceClass.VOLTAGE,
            SensorDeviceClass.CURRENT,
            SensorDeviceClass.POWER,
            SensorDeviceClass.ENERGY,
        ):
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
        return value
