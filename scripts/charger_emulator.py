#!/usr/bin/env python3
"""Simulated Rheidon WB500-11K charger (OCPP 1.6J) for testing the local integration.

Connects to the Home Assistant local integration's CSMS (``OcppProbeServer``) as a
charge point and lets you drive it: plug/unplug a car, start/stop charging, set
the current/mode/delay, and toggle the AC500 battery/inverter.  It speaks the
same custom actions as the real charger (``ReportInitSnapshot``, ``ReportCurrent``,
``ReportChargingModeRequest``, ``ReportChargeDelay``, ``UploadCardInfo``,
``AC500MeterValues``, ``ReportAC500Status``) so every entity in the integration can
be exercised without a physical charger.

Usage
-----
    python3 scripts/charger_emulator.py
    python3 scripts/charger_emulator.py \
        --url ws://127.0.0.1:7073/ws/CentralSystemService/EMU00001
    python3 scripts/charger_emulator.py --plugged --ac500
    python3 scripts/charger_emulator.py --http-port 8081 --no-console

Interactive commands (stdin, type ``help``):

    plug | unplug             attach/detach the car
    start | stop              local start/stop charging
    current <6-16>            set the charge-current limit
    mode <ECO|MAX|Manual|Plug Now>
    delay <HH:MM[:SS]>        set the charge delay
    ac500 on|off              toggle the paired AC500
    cards <id[,id...]>        set the reported RFID cards
    status                    print the current state
    help | quit

The same actions are exposed over an optional HTTP control API (``--http-port``):

    curl localhost:8081/status
    curl -X POST localhost:8081/plug
    curl -X POST localhost:8081/current/10
    curl -X POST localhost:8081/mode/MAX
    curl -X POST localhost:8081/start
    curl -X POST localhost:8081/unplug
    curl -X POST localhost:8081/command -d 'ac500 off'

Note on the integration's ``charger_ip`` allow-list: if you configured a charger
IP in the integration, either leave it empty or set it to ``127.0.0.1`` so the
emulator's connection is accepted.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mitm_proxy import WebSocket, connect_ws  # noqa: E402  (sibling script)

DEFAULT_URL = "ws://127.0.0.1:7073/ws/CentralSystemService/EMU00001"
DEFAULT_DEVICE_NO = "EMU00001"
CURRENT_MIN = 6
CURRENT_MAX = 16
CHARGE_MODES = ("ECO", "MAX", "Manual", "Plug Now")

HELP_TEXT = """\
Commands:
  plug | unplug             attach/detach the car (StatusNotification)
  start | stop              start/stop a charging transaction
  current <6-16>            set the charge-current limit
  mode <ECO|MAX|Manual|Plug Now>
  delay <HH:MM[:SS]>        set the charge delay
  ac500 on|off              toggle the paired AC500
  cards <id[,id...]>        set the reported RFID cards
  status                    print the current state
  help | quit
"""


def _now_iso() -> str:
    # Same wall-clock style as the charger (local time with a trailing "Z").
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class ChargerEmulator:
    """OCPP 1.6J charge-point emulator with controllable state."""

    def __init__(
        self,
        url: str = DEFAULT_URL,
        *,
        device_no: str = DEFAULT_DEVICE_NO,
        model: str = "WB500-11K-C-EU",
        vendor: str = "Rheidon Tech",
        firmware: str = "2.2.0.2.2.3",
        ip_address: str = "10.0.30.186",
        netmask: str = "255.255.255.0",
        meter_interval: float = 5.0,
        heartbeat_interval: float = 30.0,
        initial_current: int = 16,
        cable_max_current: int = 16,
        ac500: bool = True,
        plugged: bool = False,
        auto_charge: bool = False,
        reconnect: bool = True,
        http_port: int = 0,
        interactive: bool = True,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.url = url
        self.device_no = device_no
        self.model = model
        self.vendor = vendor
        self.firmware = firmware
        self.ip_address = ip_address
        self.netmask = netmask
        self.meter_interval = meter_interval
        self.heartbeat_interval = heartbeat_interval
        self.cable_max_current = cable_max_current
        self.initial_current = max(CURRENT_MIN, min(int(initial_current), int(cable_max_current)))
        self.auto_charge = auto_charge
        self.reconnect = reconnect
        self.http_port = http_port
        self.interactive = interactive
        self.log = log or (lambda msg: print(f"{datetime.now().strftime('%H:%M:%S')} {msg}", flush=True))

        # Controllable state.
        self.plugged = bool(plugged or auto_charge)
        self.charging = False
        self.current = self.initial_current
        self.mode = "Plug Now"
        self.delay = "00:00:00"
        self.cards = ["5739D3B0", "6707B5B0"]
        self.ac500_enabled = bool(ac500)
        self.transaction_id: int | None = None
        self.energy_wh = [0.0, 0.0, 0.0]  # accumulated per phase (L1..L3)
        self.base_voltage = [235.5, 237.6, 238.4]

        # Runtime.
        self._ws: WebSocket | None = None
        self._next_uid = 0
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._closed = False
        self._stop_requested = False
        self._connected = False
        self._last_tick = time.monotonic()
        self._tx_lock = asyncio.Lock()

    # ------------------------------------------------------------------ #
    # State helpers
    # ------------------------------------------------------------------ #
    def _uid(self) -> str:
        self._next_uid += 1
        return f"emu-{self._next_uid}"

    def status(self) -> str:
        if not self.plugged:
            return "Available"
        if self.charging:
            return "Charging"
        return "Preparing"

    def _status_payload(self) -> dict[str, Any]:
        return {
            "connectorId": 1,
            "errorCode": "NoError",
            "status": self.status(),
            "timestamp": _now_iso(),
        }

    def snapshot_payload(self) -> dict[str, Any]:
        ac500 = "True" if self.ac500_enabled else "False"
        return {
            "connectorId": 1,
            "status": self.status(),
            "errorCode": "NoError",
            "chargingMode": self.mode,
            "setCurrent": self.current,
            "plugNow": False,
            "pvMode": "BoostPV",
            "hasLightAccessory": False,
            "lightSensor": True,
            "screenSensor": True,
            "antiTheftStatus": None,
            "ac500PairStatus": ac500,
            "ac500Status": ac500,
            "pvEnabled": False,
            "offGridMode": None,
            "workPhase": None,
            "cableMaxCurrent": self.cable_max_current,
            "inputPhase": "three-phase",
            "homeTotalCurrent": 64,
        }

    def state_dict(self) -> dict[str, Any]:
        return {
            "device_no": self.device_no,
            "connected": self._connected,
            "plugged": self.plugged,
            "charging": self.charging,
            "status": self.status(),
            "current": self.current,
            "mode": self.mode,
            "delay": self.delay,
            "cable_max_current": self.cable_max_current,
            "cards": list(self.cards),
            "transaction_id": self.transaction_id,
            "energy_wh": [round(e, 2) for e in self.energy_wh],
            "ac500_enabled": self.ac500_enabled,
        }

    def status_summary(self) -> str:
        return json.dumps(self.state_dict(), indent=2)

    # ------------------------------------------------------------------ #
    # OCPP wire helpers
    # ------------------------------------------------------------------ #
    async def call(
        self,
        action: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float = 8.0,
    ) -> dict[str, Any]:
        """Send a charger-initiated CALL and wait for the CSMS CallResult."""
        ws = self._ws
        if ws is None:
            raise ConnectionError("not connected to the CSMS")
        uid = self._uid()
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[uid] = fut
        body = payload if payload is not None else {}
        self.log(f"-> {action} {json.dumps(body, ensure_ascii=False)[:300]}")
        try:
            await ws.send_text(json.dumps([2, uid, action, body], ensure_ascii=False))
        except OSError as exc:
            self._pending.pop(uid, None)
            raise ConnectionError(str(exc)) from exc
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            self._pending.pop(uid, None)
            self.log(f"<- {action} timed out")
            return {"error": {"errorCode": "Timeout", "errorDescription": "no reply"}}

    async def _report(self, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            return await self.call(action, payload or {})
        except ConnectionError as exc:
            self.log(f"not sending {action}: {exc}")
            return {}

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # ------------------------------------------------------------------ #
    # Charger -> CSMS messages
    # ------------------------------------------------------------------ #
    async def _send_snapshot(self) -> None:
        await self._report("ReportInitSnapshot", self.snapshot_payload())

    async def _send_meter_values(self) -> None:
        self._update_energy()
        sampled: list[dict[str, Any]] = []
        for idx, phase in enumerate(("L1", "L2", "L3")):
            v, amps, power = self._phase_sample(idx)
            sampled.append({"value": f"{v:.1f}", "measurand": "Voltage", "phase": phase, "unit": "V"})
            sampled.append({"value": f"{amps:.2f}", "measurand": "Current", "phase": phase, "unit": "A"})
            sampled.append({"value": f"{power:.0f}", "measurand": "Power", "phase": phase, "unit": "W"})
            sampled.append({"value": f"{self.energy_wh[idx]:.1f}", "measurand": "Energy", "phase": phase, "unit": "Wh"})
        payload = {
            "connectorId": 1,
            "meterValue": [{"timestamp": _now_iso(), "sampledValue": sampled}],
        }
        await self._report("MeterValues", payload)

    async def _send_ac500_meter_values(self, *, zero: bool = False) -> None:
        if not self.ac500_enabled and not zero:
            return
        if zero or not self.ac500_enabled:
            sampled: list[dict[str, Any]] = []
            for phase in ("L1", "L2", "L3"):
                sampled.append({"value": "0.0", "measurand": "Voltage", "phase": phase, "unit": "V"})
                sampled.append({"value": "0.00", "measurand": "Current", "phase": phase, "unit": "A"})
                sampled.append({"value": "0", "measurand": "Power", "phase": phase, "unit": "W"})
            pwm = "0"
        else:
            sampled, pwm = self._ac500_sample()
        payload = {
            "connectorId": 1,
            "meterValue": [{"timestamp": _now_iso(), "sampledValue": sampled, "CP_PWM": pwm}],
        }
        await self._report("AC500MeterValues", payload)

    def _update_energy(self) -> None:
        now = time.monotonic()
        dt = max(0.0, now - self._last_tick)
        self._last_tick = now
        if not self.charging:
            return
        for idx in range(3):
            power = self.base_voltage[idx] * float(self.current)
            self.energy_wh[idx] += power * dt / 3600.0

    def _phase_sample(self, idx: int) -> tuple[float, float, float]:
        v = self.base_voltage[idx] + random.uniform(-0.8, 0.8)
        if self.charging:
            amps = float(self.current) + random.uniform(-0.05, 0.05)
        else:
            amps = 0.0
        return round(v, 1), round(amps, 2), round(v * amps, 0)

    def _ac500_sample(self) -> tuple[list[dict[str, Any]], str]:
        base_v = (236.6, 237.8, 238.4)
        base_a = (2.70, 1.07, 0.90)
        sampled: list[dict[str, Any]] = []
        for idx, phase in enumerate(("L1", "L2", "L3")):
            v = base_v[idx] + random.uniform(-0.6, 0.6)
            amps = base_a[idx] + random.uniform(-0.05, 0.05)
            sampled.append({"value": f"{v:.1f}", "measurand": "Voltage", "phase": phase, "unit": "V"})
            sampled.append({"value": f"{amps:.2f}", "measurand": "Current", "phase": phase, "unit": "A"})
            sampled.append({"value": f"{v * amps:.0f}", "measurand": "Power", "phase": phase, "unit": "W"})
        return sampled, "36001"

    # ------------------------------------------------------------------ #
    # Control actions (used by CLI, HTTP API and tests)
    # ------------------------------------------------------------------ #
    async def plug_car(self) -> str:
        if self.plugged:
            return "car already plugged in"
        self.plugged = True
        await self._report("StatusNotification", self._status_payload())
        return "car plugged in"

    async def unplug_car(self) -> str:
        if not self.plugged:
            return "car already unplugged"
        if self.charging:
            await self.stop_charging(reason="EVDisconnected")
        self.plugged = False
        await self._report("StatusNotification", self._status_payload())
        return "car unplugged"

    async def start_charging(self, id_tag: str | None = None) -> bool:
        async with self._tx_lock:
            if self.charging:
                return True
            if not self.plugged:
                self.log("cannot start charging: car not plugged in")
                return False
            tag = id_tag or (self.cards[0] if self.cards else "")
            self._update_energy()
            meter_start = int(sum(self.energy_wh))
            try:
                result = await self.call(
                    "StartTransaction",
                    {
                        "connectorId": 1,
                        "idTag": tag,
                        "meterStart": meter_start,
                        "timestamp": _now_iso(),
                        "reservationId": 0,
                    },
                )
            except ConnectionError as exc:
                self.log(f"StartTransaction failed: {exc}")
                return False
            txid = result.get("transactionId")
            if result.get("error") or txid is None:
                self.log(f"StartTransaction rejected: {result}")
                return False
            self.transaction_id = int(txid)
            self.charging = True
            self.log(f"charging started (transaction {self.transaction_id}, idTag={tag})")
            await self._report("StatusNotification", self._status_payload())
            await self._report("ReportCurrent", {"connectorId": 1, "current": self.current})
            return True

    async def stop_charging(self, reason: str = "Local") -> bool:
        async with self._tx_lock:
            if not self.charging or self.transaction_id is None:
                return True
            self._update_energy()
            txid = self.transaction_id
            meter_stop = int(sum(self.energy_wh))
            try:
                await self.call(
                    "StopTransaction",
                    {
                        "transactionId": txid,
                        "meterStop": meter_stop,
                        "timestamp": _now_iso(),
                        "reason": reason,
                    },
                )
            except ConnectionError:
                pass
            self.charging = False
            self.transaction_id = None
            self.log(f"charging stopped (transaction {txid}, reason={reason})")
            await self._report("StatusNotification", self._status_payload())
            return True

    async def set_current(self, amps: int) -> int:
        value = max(CURRENT_MIN, min(int(amps), int(self.cable_max_current)))
        self.current = value
        await self._report("ReportCurrent", {"connectorId": 1, "current": value})
        return value

    async def set_mode(self, mode: str) -> None:
        self.mode = mode
        await self._report("ReportChargingModeRequest", {"connectorId": 1, "chargingMode": mode})

    async def set_delay(self, value: str) -> None:
        parts = str(value).strip().split(":")
        if len(parts) == 2:
            text = f"{int(parts[0]):02d}:{int(parts[1]):02d}:00"
        elif len(parts) == 3:
            text = f"{int(parts[0]):02d}:{int(parts[1]):02d}:{int(parts[2]):02d}"
        else:
            text = str(value).strip()
        self.delay = text
        await self._report("ReportChargeDelay", {"connectorId": 1, "delayInTime": self.delay})

    async def set_cards(self, cards: list[str]) -> None:
        self.cards = list(cards)
        await self._report(
            "UploadCardInfo",
            {
                "connectorId": 1,
                "cardCount": len(self.cards),
                "cardList": list(self.cards),
                "timestamp": _now_iso(),
            },
        )

    async def set_ac500(self, enabled: bool) -> None:
        self.ac500_enabled = bool(enabled)
        status = "True" if self.ac500_enabled else "False"
        await self._report("ReportAC500Status", {"connectorId": 1, "status": status})
        await self._send_snapshot()
        await self._send_ac500_meter_values(zero=not self.ac500_enabled)

    # ------------------------------------------------------------------ #
    # Incoming CSMS commands (server -> charger)
    # ------------------------------------------------------------------ #
    async def _answer_call(
        self, action: str, payload: dict[str, Any]
    ) -> tuple[dict[str, Any], tuple[str, str] | None]:
        # Never block the read loop on a follow-up report/call here: schedule it
        # with _spawn() so the CSMS CallResult for the reply can still be read.
        if action == "SetCurrent":
            try:
                amps = int(payload.get("current"))
            except (TypeError, ValueError):
                return {}, ("PropertyConstraintViolation", "invalid current")
            self._spawn(self.set_current(amps))
            return {"status": "Accepted"}, None
        if action == "SetChargingModeRequest":
            mode = str(payload.get("chargingMode") or "")
            if mode:
                self._spawn(self.set_mode(mode))
            return {"status": "Accepted"}, None
        if action == "RemoteStartTransaction":
            if not self.plugged:
                self.log("RemoteStartTransaction rejected: car not plugged in")
                return {"status": "Rejected"}, None
            if self.charging:
                return {"status": "Accepted"}, None
            id_tag = str(payload.get("idTag") or (self.cards[0] if self.cards else ""))
            self._spawn(self.start_charging(id_tag))
            return {"status": "Accepted"}, None
        if action == "RemoteStopTransaction":
            if not self.charging:
                return {"status": "Rejected"}, None
            txid = payload.get("transactionId")
            if (
                txid is not None
                and self.transaction_id is not None
                and int(txid) != self.transaction_id
            ):
                return {"status": "Rejected"}, None
            self._spawn(self.stop_charging(reason="Remote"))
            return {"status": "Accepted"}, None
        if action == "GetConfiguration":
            keys = payload.get("key") or []
            cfg = {
                "ChargePointModel": self.model,
                "ChargePointVendor": self.vendor,
                "ChargePointSerialNumber": self.device_no,
                "FirmwareVersion": self.firmware,
            }
            items = [
                {"key": key, "readonly": True, "value": cfg[key]}
                for key in keys
                if key in cfg
            ]
            unknown = [key for key in keys if key not in cfg]
            return {"configurationKey": items, "unknownKey": unknown}, None
        if action == "SetChargingProfile":
            return {"status": "Accepted"}, None
        if action in ("TriggerMessage", "Reset", "ChangeAvailability", "UnlockConnector"):
            return {"status": "Accepted"}, None
        return {}, ("NotImplemented", f"Action {action} is not implemented by the emulator")

    async def _handle_ws_text(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except json.JSONDecodeError:
            self.log(f"<- non-JSON frame: {text[:120]!r}")
            return
        if not isinstance(msg, list) or len(msg) < 3:
            return
        mtype = msg[0]
        if mtype == 2 and len(msg) >= 3:  # CALL from CSMS
            uid = str(msg[1])
            action = str(msg[2])
            payload = msg[3] if len(msg) >= 4 and isinstance(msg[3], dict) else {}
            self.log(f"<- CALL {action} {json.dumps(payload, ensure_ascii=False)[:300]}")
            try:
                result, error = await self._answer_call(action, payload)
            except Exception as exc:  # noqa: BLE001
                result, error = {}, ("InternalError", f"{type(exc).__name__}: {exc}")
            ws = self._ws
            if ws is None:
                return
            if error is not None:
                code, description = error
                await ws.send_text(
                    json.dumps([4, uid, code, description, {}], ensure_ascii=False)
                )
            else:
                await ws.send_text(json.dumps([3, uid, result], ensure_ascii=False))
        elif mtype == 3 and len(msg) >= 3:  # CALLRESULT from CSMS
            uid = str(msg[1])
            payload = msg[2] if isinstance(msg[2], dict) else {}
            fut = self._pending.pop(uid, None)
            if fut is not None and not fut.done():
                fut.set_result(payload)
        elif mtype == 4 and len(msg) >= 3:  # CALLERROR from CSMS
            uid = str(msg[1])
            fut = self._pending.pop(uid, None)
            if fut is not None and not fut.done():
                fut.set_result(
                    {
                        "error": {
                            "errorCode": msg[2],
                            "errorDescription": msg[3] if len(msg) > 3 else "",
                        }
                    }
                )

    # ------------------------------------------------------------------ #
    # Loops
    # ------------------------------------------------------------------ #
    async def _read_loop(self) -> None:
        try:
            while not self._closed:
                ws = self._ws
                if ws is None:
                    return
                text = await ws.recv_text()
                if text is None:
                    break
                await self._handle_ws_text(text)
        except asyncio.CancelledError:
            raise
        except (ConnectionError, OSError):
            pass
        if not self._stop_requested:
            self.log("connection closed by CSMS")

    async def _heartbeat_loop(self) -> None:
        while not self._closed:
            await asyncio.sleep(self.heartbeat_interval)
            if self._closed:
                return
            await self._report("Heartbeat", {})

    async def _meter_loop(self) -> None:
        while not self._closed:
            await asyncio.sleep(self.meter_interval)
            if self._closed:
                return
            await self._send_meter_values()
            if self.ac500_enabled:
                await self._send_ac500_meter_values()

    async def _boot(self) -> None:
        result = await self.call(
            "BootNotification",
            {
                "chargePointModel": self.model,
                "chargePointVendor": self.vendor,
                "chargePointSerialNumber": self.device_no,
                "firmwareVersion": self.firmware,
                "IPAddress": self.ip_address,
                "Netmask": self.netmask,
            },
        )
        self.log(f"BootNotification -> {result}")
        await self._report("StatusNotification", self._status_payload())
        await self._send_snapshot()
        await self._report(
            "UploadCardInfo",
            {
                "connectorId": 1,
                "cardCount": len(self.cards),
                "cardList": list(self.cards),
                "timestamp": _now_iso(),
            },
        )
        await self._report(
            "ReportAC500Status",
            {"connectorId": 1, "status": "True" if self.ac500_enabled else "False"},
        )
        await self._report("ReportChargeDelay", {"connectorId": 1, "delayInTime": self.delay})
        await self._report("ReportCurrent", {"connectorId": 1, "current": self.current})
        await self._report(
            "ReportChargingModeRequest",
            {"connectorId": 1, "chargingMode": self.mode},
        )
        await self._send_meter_values()
        if self.ac500_enabled:
            await self._send_ac500_meter_values()
        if self.auto_charge:
            await self.start_charging()

    # ------------------------------------------------------------------ #
    # Interactive console + HTTP control
    # ------------------------------------------------------------------ #
    async def execute(self, command: str) -> str:
        parts = command.strip().split()
        if not parts:
            return ""
        cmd = parts[0].lower()
        args = parts[1:]
        if cmd in ("help", "?"):
            return HELP_TEXT
        if cmd == "plug":
            return await self.plug_car()
        if cmd == "unplug":
            return await self.unplug_car()
        if cmd == "start":
            ok = await self.start_charging(args[0] if args else None)
            return "charging started" if ok else "could not start (is the car plugged in?)"
        if cmd == "stop":
            await self.stop_charging(reason="Local")
            return "charging stopped"
        if cmd == "current":
            if not args:
                return f"current = {self.current} A"
            try:
                value = int(args[0])
            except ValueError:
                return "usage: current <6-16>"
            value = await self.set_current(value)
            return f"current set to {value} A"
        if cmd == "mode":
            if not args:
                return f"mode = {self.mode}"
            wanted = " ".join(args).lower()
            match = next((m for m in CHARGE_MODES if m.lower() == wanted), None)
            if match is None:
                return f"unknown mode (choose: {', '.join(CHARGE_MODES)})"
            await self.set_mode(match)
            return f"mode set to {match}"
        if cmd == "delay":
            if not args:
                return f"delay = {self.delay}"
            await self.set_delay(args[0])
            return f"delay set to {self.delay}"
        if cmd == "ac500":
            if not args:
                return f"ac500 = {'on' if self.ac500_enabled else 'off'}"
            enabled = args[0].lower() in ("on", "true", "1", "yes", "enable")
            await self.set_ac500(enabled)
            return f"ac500 {'enabled' if enabled else 'disabled'}"
        if cmd == "cards":
            cards = [c.strip() for c in args[0].split(",") if c.strip()] if args else []
            await self.set_cards(cards)
            return f"cards set to {cards}"
        if cmd == "status":
            return self.status_summary()
        if cmd in ("quit", "exit"):
            await self.request_stop()
            return "bye"
        return f"unknown command {cmd!r} (type 'help')"

    async def request_stop(self) -> None:
        self._stop_requested = True
        self._closed = True
        ws = self._ws
        if ws is not None:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass

    async def _console_loop(self) -> None:
        try:
            if not sys.stdin.isatty():
                return
            fd = sys.stdin.fileno()
        except (AttributeError, ValueError):
            return
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str] = asyncio.Queue()
        buf = ""

        def _on_readable() -> None:
            nonlocal buf
            try:
                data = os.read(fd, 1024)
            except OSError:
                data = b""
            if not data:
                loop.remove_reader(fd)
                queue.put_nowait("")
                return
            buf += data.decode("utf-8", errors="replace")
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                queue.put_nowait(line)

        loop.add_reader(fd, _on_readable)
        try:
            while not self._stop_requested:
                line = await queue.get()
                if not line:
                    break
                text = await self.execute(line.strip())
                if text:
                    print(text, flush=True)
        finally:
            try:
                loop.remove_reader(fd)
            except Exception:  # noqa: BLE001
                pass

    def _http_command(self, method: str, path: str, body: str) -> str | None:
        if method == "GET":
            return "status" if path in ("/", "/status") else None
        if method != "POST":
            return None
        if path == "/command":
            return body.strip() or None
        seg = [s for s in path.split("/") if s]
        if not seg:
            return None
        cmd = seg[0].lower()
        arg = unquote(seg[1]) if len(seg) > 1 else ""
        if cmd in ("plug", "unplug", "start", "stop"):
            return cmd
        if cmd == "current" and arg:
            return f"current {arg}"
        if cmd == "mode" and arg:
            return f"mode {arg}"
        if cmd == "delay" and arg:
            return f"delay {arg}"
        if cmd == "ac500":
            return f"ac500 {arg or 'on'}"
        if cmd == "cards":
            return f"cards {arg}"
        if cmd == "status":
            return "status"
        return None

    @staticmethod
    def _json_response(status: int, obj: Any) -> bytes:
        reasons = {200: "OK", 400: "Bad Request", 404: "Not Found"}
        body = json.dumps(obj).encode("utf-8")
        head = (
            f"HTTP/1.1 {status} {reasons.get(status, 'OK')}\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n"
        )
        return head.encode("utf-8") + body

    async def _handle_http(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        response = self._json_response(400, {"error": "bad request"})
        try:
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
            lines = raw.decode("utf-8", errors="replace").split("\r\n")
            parts = lines[0].split(" ") if lines else []
            method = parts[0].upper() if parts else ""
            target = parts[1] if len(parts) > 1 else "/"
            headers: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            body = b""
            length = int(headers.get("content-length", "0") or 0)
            if length > 0:
                body = await asyncio.wait_for(reader.readexactly(length), timeout=5.0)
            path = target.split("?", 1)[0]
            command = self._http_command(method, path, body.decode("utf-8", errors="replace"))
            if command is None:
                response = self._json_response(404, {"error": "not found"})
            elif method == "GET":
                response = self._json_response(200, self.state_dict())
            else:
                result = await self.execute(command)
                response = self._json_response(
                    200, {"ok": True, "result": result, "state": self.state_dict()}
                )
        except Exception as exc:  # noqa: BLE001
            response = self._json_response(400, {"error": str(exc)})
        try:
            writer.write(response)
            await writer.drain()
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass

    async def _http_server(self) -> asyncio.AbstractServer | None:
        if not self.http_port:
            return None
        try:
            server = await asyncio.start_server(self._handle_http, "127.0.0.1", self.http_port)
        except OSError as exc:
            self.log(f"HTTP control unavailable on port {self.http_port}: {exc}")
            return None
        self.log(f"HTTP control on http://127.0.0.1:{self.http_port}")
        return server

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #
    async def _run_once(self) -> None:
        ws = await connect_ws(self.url)
        if ws is None:
            raise ConnectionError(f"could not connect to the CSMS at {self.url}")
        self._ws = ws
        self._closed = False
        self._connected = True
        self._last_tick = time.monotonic()
        self.log(f"connected to {self.url}")
        if self.interactive:
            self.log("type 'help' for commands")
        reader = asyncio.create_task(self._read_loop())
        tasks = [
            reader,
            asyncio.create_task(self._heartbeat_loop()),
            asyncio.create_task(self._meter_loop()),
        ]
        try:
            try:
                await self._boot()
            except (ConnectionError, OSError) as exc:
                self.log(f"boot failed: {exc}")
                reader.cancel()
            try:
                await reader
            except (ConnectionError, OSError):
                pass
        except asyncio.CancelledError:
            pass
        finally:
            self._closed = True
            self._connected = False
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for task in list(self._tasks):
                if not task.done():
                    task.cancel()
            if self._tasks:
                await asyncio.gather(*list(self._tasks), return_exceptions=True)
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.cancel()
            self._pending.clear()
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
            self._ws = None
            self.log("disconnected")

    async def run(self) -> None:
        """Connect (and optionally reconnect) until stopped."""
        console_task: asyncio.Task[Any] | None = None
        http_server = await self._http_server()
        if self.interactive:
            console_task = asyncio.create_task(self._console_loop())
        first = True
        try:
            while not self._stop_requested:
                try:
                    await self._run_once()
                except ConnectionError as exc:
                    if first:
                        raise RuntimeError(str(exc)) from exc
                    self.log(str(exc))
                first = False
                if self._stop_requested or not self.reconnect:
                    break
                self.log("reconnecting in 3s ...")
                await asyncio.sleep(3.0)
        finally:
            self._stop_requested = True
            if console_task is not None and not console_task.done():
                console_task.cancel()
                await asyncio.gather(console_task, return_exceptions=True)
            if http_server is not None:
                http_server.close()
                try:
                    await http_server.wait_closed()
                except Exception:  # noqa: BLE001
                    pass


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Simulated Rheidon WB500-11K charger (OCPP 1.6J) for testing the local integration.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--url", default=None,
                        help=f"CSMS WebSocket URL (default {DEFAULT_URL})")
    parser.add_argument("--device-no", default=DEFAULT_DEVICE_NO,
                        help=f"charge point id / deviceNo (default {DEFAULT_DEVICE_NO})")
    parser.add_argument("--host", default="127.0.0.1",
                        help="CSMS host used when --url is not given (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=7073,
                        help="CSMS port used when --url is not given (default 7073)")
    parser.add_argument("--meter-interval", type=float, default=5.0,
                        help="seconds between MeterValues/AC500MeterValues (default 5)")
    parser.add_argument("--heartbeat-interval", type=float, default=30.0,
                        help="seconds between Heartbeats (default 30)")
    parser.add_argument("--current", type=int, default=16,
                        help="initial charge-current limit in A (default 16)")
    parser.add_argument("--cable-max-current", type=int, default=16,
                        help="cableMaxCurrent reported in the snapshot (default 16)")
    parser.add_argument("--ac500", dest="ac500", action="store_true", default=True,
                        help="emulate a paired AC500 (default)")
    parser.add_argument("--no-ac500", dest="ac500", action="store_false",
                        help="do not emulate an AC500")
    parser.add_argument("--plugged", action="store_true", default=False,
                        help="start with the car plugged in")
    parser.add_argument("--charge", action="store_true", default=False,
                        help="start charging after boot (implies --plugged)")
    parser.add_argument("--http-port", type=int, default=0,
                        help="optional HTTP control port (0 = disabled)")
    parser.add_argument("--no-console", action="store_true", default=False,
                        help="disable interactive stdin commands")
    parser.add_argument("--no-reconnect", dest="reconnect", action="store_false", default=True,
                        help="exit instead of reconnecting when the connection drops")
    args = parser.parse_args()

    url = args.url or (
        f"ws://{args.host}:{args.port}/ws/CentralSystemService/{args.device_no}"
    )
    emulator = ChargerEmulator(
        url,
        device_no=args.device_no,
        meter_interval=args.meter_interval,
        heartbeat_interval=args.heartbeat_interval,
        initial_current=args.current,
        cable_max_current=args.cable_max_current,
        ac500=args.ac500,
        plugged=args.plugged,
        auto_charge=args.charge,
        reconnect=args.reconnect,
        http_port=args.http_port,
        interactive=not args.no_console,
    )
    try:
        asyncio.run(emulator.run())
    except KeyboardInterrupt:
        pass
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
