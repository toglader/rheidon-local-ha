"""Charging scheduler for the Rheidon local (OCPP) integration.

Checks once a minute and, for each enabled schedule, sends
RemoteStartTransaction / RemoteStopTransaction when the current wall-clock time
and weekday match.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_ID_TAG, CONF_SCHEDULES, DOMAIN

_LOGGER = logging.getLogger(__name__)


def _norm_hhmm(value: Any) -> str:
    """Normalise a time ("HH:MM:SS" or "HH:MM") to "HH:MM"; empty -> ''."""
    if not value:
        return ""
    return str(value)[:5]


def _first_card(csms: Any, cp_id: str) -> str:
    """Return the first RFID card reported by the charger, or ''."""
    cards = csms.get_state(cp_id).get("cards") or []
    return cards[0] if cards else ""


def _mark_fired(hass: HomeAssistant, entry: ConfigEntry, idx: int, schedules: list[dict]) -> None:
    """If a schedule is one-time (not weekly), disable it after it fires."""
    if schedules[idx].get("repeat"):
        return
    updated = [dict(s) for s in schedules]
    updated[idx]["enabled"] = False
    new_options = {**entry.options, CONF_SCHEDULES: updated}
    hass.config_entries.async_update_entry(entry, options=new_options)
    _LOGGER.info("one-time schedule %d fired and disabled", idx)


async def _do_start(
    csms: Any, cp_id: str, schedule: dict[str, Any], idx: int, entry: ConfigEntry
) -> None:
    """Send the start-time commands for a schedule."""
    try:
        mode = schedule.get("mode") or ""
        if mode:
            await csms.send_command(
                cp_id, "SetChargingModeRequest",
                {"connectorId": 1, "chargingMode": mode},
            )
        current = schedule.get("current")
        if current is not None:
            await csms.send_command(
                cp_id, "SetCurrent",
                {"connectorId": 1, "current": int(current)},
            )
        start_id_tag = (entry.data.get(CONF_ID_TAG) or "").strip()
        start_id_tag = start_id_tag or _first_card(csms, cp_id)
        await csms.send_command(
            cp_id, "RemoteStartTransaction",
            {"connectorId": 1, "idTag": start_id_tag},
        )
        _LOGGER.info(
            "schedule %d: started charging (mode=%r, current=%r)",
            idx, mode or "-", current,
        )
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("schedule %d: start failed: %s", idx, exc)


async def _do_stop(csms: Any, cp_id: str, idx: int) -> None:
    """Send the stop-time command for a schedule."""
    try:
        transactions = csms.get_state(cp_id).get("transactions") or []
        stopped = {
            t.get("transactionId")
            for t in transactions
            if t.get("event") == "StopTransaction"
        }
        txid = None
        for t in reversed(transactions):
            if (
                t.get("event") == "StartTransaction"
                and t.get("transactionId") not in stopped
            ):
                txid = t.get("transactionId")
                break
        if txid is not None:
            await csms.send_command(
                cp_id, "RemoteStopTransaction", {"transactionId": int(txid)}
            )
            _LOGGER.info("schedule %d: stopped charging", idx)
        else:
            _LOGGER.debug("schedule %d: stop due but no active transaction", idx)
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("schedule %d: stop failed: %s", idx, exc)


async def run_scheduler(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Run until cancelled (the entry unload cancels this task)."""
    last_minute: tuple[int, str] | None = None

    while True:
        await asyncio.sleep(15)

        data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
        if not data:
            continue
        csms = data["csms"]
        cp_id = data["coordinator"].cp_id
        if cp_id is None:
            continue

        now = datetime.now()
        minute_key = (now.weekday(), now.strftime("%H:%M"))
        if minute_key == last_minute:
            continue
        last_minute = minute_key

        weekday, hhmm = minute_key
        schedules = entry.options.get(CONF_SCHEDULES, [])

        for idx, schedule in enumerate(schedules):
            if not schedule.get("enabled"):
                continue
            start = _norm_hhmm(schedule.get("start"))
            stop = _norm_hhmm(schedule.get("stop"))
            days = schedule.get("days", [])
            repeat = bool(schedule.get("repeat", True))

            # START fires on a configured day at the start time.
            start_due = bool(start) and weekday in days and start == hhmm

            # STOP fires on the configured day, or the following day when the
            # schedule crosses midnight (stop <= start).
            stop_due = False
            if stop:
                if start and stop <= start:
                    stop_due = (weekday - 1) % 7 in days and stop == hhmm
                else:
                    stop_due = weekday in days and stop == hhmm

            if start_due:
                await _do_start(csms, cp_id, schedule, idx, entry)
            if stop_due:
                await _do_stop(csms, cp_id, idx)

            # A one-time schedule is disabled only after its last action has
            # fired (the stop, when both a start and stop are configured).
            if not repeat and (start_due or stop_due):
                if start and stop:
                    if stop_due:
                        _mark_fired(hass, entry, idx, schedules)
                else:
                    _mark_fired(hass, entry, idx, schedules)
