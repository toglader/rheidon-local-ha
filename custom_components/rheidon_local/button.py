"""Button platform for the Rheidon local (OCPP) integration (start/stop)."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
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
            RheidonLocalStartButton(coordinator),
            RheidonLocalStopButton(coordinator),
        ]
    )


class RheidonLocalStartButton(RheidonLocalEntity, ButtonEntity):
    """Start charging."""

    _attr_translation_key = "start_charging"

    def __init__(self, coordinator: RheidonLocalCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = "rheidon_local_start_charging"

    async def async_press(self) -> None:
        try:
            await self.send_command(
                "RemoteStartTransaction",
                {"connectorId": 1, "idTag": self.coordinator.active_id_tag},
            )
        except HomeAssistantError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HomeAssistantError(f"failed to start: {exc}") from exc
        await self.coordinator.async_request_refresh()


class RheidonLocalStopButton(RheidonLocalEntity, ButtonEntity):
    """Stop charging."""

    _attr_translation_key = "stop_charging"

    def __init__(self, coordinator: RheidonLocalCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = "rheidon_local_stop_charging"

    async def async_press(self) -> None:
        cp_id = self.coordinator.cp_id
        if cp_id is None:
            raise HomeAssistantError("charger is not connected")
        try:
            transactions = self.coordinator.csms.get_state(cp_id).get("transactions") or []
            stopped = {
                t.get("transactionId")
                for t in transactions
                if t.get("event") == "StopTransaction"
            }
            txid = None
            for t in reversed(transactions):
                if t.get("event") == "StartTransaction" and t.get("transactionId") not in stopped:
                    txid = t.get("transactionId")
                    break
            if txid is None:
                raise HomeAssistantError("no active transaction to stop")
            await self.send_command(
                "RemoteStopTransaction", {"transactionId": int(txid)}
            )
        except HomeAssistantError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise HomeAssistantError(f"failed to stop: {exc}") from exc
        await self.coordinator.async_request_refresh()
