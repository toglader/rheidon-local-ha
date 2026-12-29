"""Select platform for the Rheidon local (OCPP) integration (charge mode)."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CHARGE_MODES, CONF_ID_TAG, DOMAIN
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
            RheidonLocalChargeModeSelect(coordinator),
            RheidonLocalTagSelect(coordinator, entry),
        ]
    )


class RheidonLocalChargeModeSelect(RheidonLocalEntity, SelectEntity):
    """Charge mode (ECO / MAX / Manual / Plug Now)."""

    _attr_translation_key = "charge_mode"
    _attr_options = list(CHARGE_MODES)

    def __init__(self, coordinator: RheidonLocalCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = "rheidon_local_charge_mode"

    @property
    def current_option(self) -> str | None:
        mode = self.data.get("charging_mode")
        return mode if mode in self._attr_options else None

    async def async_select_option(self, option: str) -> None:
        try:
            await self.send_command(
                "SetChargingModeRequest",
                {"connectorId": 1, "chargingMode": option},
            )
            if option == "MAX":
                # Mirror the app: selecting MAX also sets current to the cable max,
                # but only when the charger actually reported cableMaxCurrent.
                snapshot = self.data.get("snapshot") or {}
                raw_max = snapshot.get("cableMaxCurrent")
                if raw_max is not None:
                    await self.send_command(
                        "SetCurrent", {"connectorId": 1, "current": int(raw_max)}
                    )
        except HomeAssistantError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HomeAssistantError(f"failed to set mode: {exc}") from exc
        await self.coordinator.async_request_refresh()


class RheidonLocalTagSelect(RheidonLocalEntity, SelectEntity):
    """Active RFID tag (from the charger's reported cards)."""

    _attr_translation_key = "rfid_tag"

    def __init__(self, coordinator: RheidonLocalCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = "rheidon_local_rfid_tag"

    @property
    def options(self) -> list[str]:
        cards = self.coordinator.cards
        configured = (self._entry.data.get(CONF_ID_TAG) or "").strip()
        if configured and configured not in cards:
            cards = [configured] + cards
        return cards

    @property
    def current_option(self) -> str | None:
        return self.coordinator.active_id_tag or None

    async def async_select_option(self, option: str) -> None:
        new_data = {**self._entry.data, CONF_ID_TAG: option}
        self.hass.config_entries.async_update_entry(self._entry, data=new_data)
        await self.coordinator.async_request_refresh()
