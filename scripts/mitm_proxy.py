#!/usr/bin/env python3
"""Man-in-the-middle OCPP 1.6J WebSocket proxy for the Rheidon WB500-11K.

The charger is a standard OCPP 1.6J charge point (ESP32) that dials the vendor
CSMS at ``ws://8.211.24.170:7073``.  On top of the standard OCPP actions it also
speaks several *custom, non-standard* actions.  Those were reverse-engineered by
putting a proxy between the charger and the cloud and watching the frames.

This tool does exactly that: it listens for the charger's WebSocket connection,
dials the real CSMS, forwards every frame unchanged (so charging and billing keep
working), and decodes each OCPP JSON frame to stdout and/or a JSONL capture file.

The custom actions it was built to reveal (and which the local integration uses):

    charger -> CSMS   SetCurrent                  {connectorId, current}
                      SetChargingModeRequest      {connectorId, chargingMode}
    CSMS -> charger   SetChargingModeRequest (ack/report)
    charger -> CSMS   ReportCurrent               {current}
                      ReportChargingModeRequest   {chargingMode}
                      ReportInitSnapshot          {chargingMode, setCurrent, plugNow, cableMaxCurrent, ...}
                      ReportChargeDelay           {delayInTime}
                      UploadCardInfo              {cardList}
                      AC500MeterValues            {meterValue: [{sampledValue: [...V/A/W per phase], CP_PWM}]}
                      ReportAC500Status           {connectorId, status}

Usage
-----
    python3 scripts/mitm_proxy.py
    python3 scripts/mitm_proxy.py --listen 0.0.0.0:7073 --target ws://8.211.24.170:7073
    python3 scripts/mitm_proxy.py --log capture.jsonl --verbose

Point the charger at this proxy either by redirecting the CSMS address (router
DNAT of 8.211.24.170:7073 to this host) or by repointing its CSMS URL with the
companion script::

    python3 scripts/rheidon_csms.py set --host <proxy-ip> --port 7073

The proxy preserves the charger's request path (e.g.
``/ws/CentralSystemService/<deviceNo>``), so the cloud still sees the charger's
identity and the charger stays online in the Rheidon+ app.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import ssl
import struct
import sys
from datetime import datetime
from typing import Any, Callable
from urllib.parse import unquote, urlsplit

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_FRAME = 4 * 1024 * 1024  # OCPP frames are tiny; refuse absurd lengths


# --------------------------------------------------------------------------- #
# Minimal RFC 6455 WebSocket (text frames), stdlib only.
# --------------------------------------------------------------------------- #

def _ws_accept(key: str) -> str:
    digest = hashlib.sha1((key.strip() + WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _build_frame(opcode: int, payload: bytes, masked: bool) -> bytes:
    b1 = 0x80 | (opcode & 0x0F)
    n = len(payload)
    mask_bit = 0x80 if masked else 0
    if n < 126:
        head = bytes([b1, mask_bit | n])
    elif n < 65536:
        head = bytes([b1, mask_bit | 126]) + struct.pack("!H", n)
    else:
        head = bytes([b1, mask_bit | 127]) + struct.pack("!Q", n)
    if not masked:
        return head + payload
    key = os.urandom(4)
    return head + key + bytes(b ^ key[i % 4] for i, b in enumerate(payload))


class WebSocket:
    """A tiny RFC 6455 connection (text frames; ping/pong handled internally)."""

    def __init__(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *, client: bool = False
    ) -> None:
        self.reader = reader
        self.writer = writer
        self.client = client  # client frames MUST be masked
        self.closed = False
        self._wlock = asyncio.Lock()

    async def send_text(self, text: str) -> None:
        await self._send(0x1, text.encode("utf-8"))

    async def _send(self, opcode: int, payload: bytes) -> None:
        if self.closed:
            return
        async with self._wlock:
            self.writer.write(_build_frame(opcode, payload, masked=self.client))
            await self.writer.drain()

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if self.closed:
            return
        self.closed = True
        try:
            await self._send(0x8, struct.pack("!H", code) + reason.encode("utf-8")[:123])
        except Exception:  # noqa: BLE001
            pass
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass

    async def _read_exact(self, n: int) -> bytes | None:
        try:
            return await self.reader.readexactly(n)
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            return None

    async def recv_text(self) -> str | None:
        """Return the next complete text message, or None on close/EOF."""
        while True:
            head = await self._read_exact(2)
            if head is None:
                return None
            b1, b2 = head[0], head[1]
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                ext = await self._read_exact(2)
                if ext is None:
                    return None
                length = struct.unpack("!H", ext)[0]
            elif length == 127:
                ext = await self._read_exact(8)
                if ext is None:
                    return None
                length = struct.unpack("!Q", ext)[0]
            if length > MAX_FRAME:
                await self.close(1009, "message too big")
                return None
            key = b""
            if masked:
                key = await self._read_exact(4)
                if key is None:
                    return None
            payload = await self._read_exact(length) if length else b""
            if payload is None:
                return None
            if masked and payload:
                payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))

            if opcode == 0x8:  # close
                await self.close()
                return None
            if opcode == 0x9:  # ping -> pong
                await self._send(0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x1:  # text
                return payload.decode("utf-8", errors="replace")
            # OCPP uses only unfragmented text frames; ignore everything else.


async def accept_ws(reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                    timeout: float = 10.0) -> tuple[WebSocket, str, str] | None:
    """Accept a WebSocket upgrade; return (ws, path, peer) or None."""
    try:
        raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
    except Exception:  # noqa: BLE001
        writer.close()
        return None
    lines = raw.decode("utf-8", errors="replace").split("\r\n")
    req = lines[0].split(" ") if lines else []
    if len(req) < 2:
        writer.close()
        return None
    target = req[1]
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    key = headers.get("sec-websocket-key")
    if not key:
        writer.close()
        return None
    offered = headers.get("sec-websocket-protocol", "")
    chosen = ""
    for proto in ("ocpp1.6", "ocpp1.6j", "ocpp2.0.1", "ocpp2.0"):
        if proto in offered:
            chosen = proto
            break
    response = [
        "HTTP/1.1 101 Switching Protocols",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Accept: {_ws_accept(key)}",
    ]
    if chosen:
        response.append(f"Sec-WebSocket-Protocol: {chosen}")
    response += ["", ""]
    writer.write("\r\n".join(response).encode("ascii"))
    await writer.drain()
    peer_info = writer.get_extra_info("peername")
    peer = f"{peer_info[0]}:{peer_info[1]}" if peer_info else "unknown"
    path = urlsplit(target).path or "/"
    return WebSocket(reader, writer), path, peer


async def connect_ws(url: str, timeout: float = 10.0) -> WebSocket | None:
    """Open a client WebSocket to ``url`` (ws:// or wss://)."""
    parts = urlsplit(url)
    if parts.scheme not in ("ws", "wss"):
        return None
    host = parts.hostname or "127.0.0.1"
    port = parts.port or (443 if parts.scheme == "wss" else 80)
    path_and_query = (parts.path or "/") + (("?" + parts.query) if parts.query else "")
    ssl_ctx = ssl.create_default_context() if parts.scheme == "wss" else None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=ssl_ctx, server_hostname=host if ssl_ctx else None),
            timeout,
        )
    except Exception:  # noqa: BLE001
        return None
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    request = "\r\n".join(
        [
            f"GET {path_and_query} HTTP/1.1",
            f"Host: {host}:{port}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
            "Sec-WebSocket-Protocol: ocpp1.6",
            "",
            "",
        ]
    )
    try:
        writer.write(request.encode("ascii"))
        await writer.drain()
        raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
    except Exception:  # noqa: BLE001
        writer.close()
        return None
    status_line = raw.decode("utf-8", errors="replace").split("\r\n", 1)[0]
    if " 101 " not in f" {status_line} ":
        writer.close()
        return None
    return WebSocket(reader, writer, client=True)


def charge_point_id_from_path(path: str) -> str:
    """Use the final non-empty path segment as the charge point identity."""
    segments = [s for s in path.split("/") if s]
    return unquote(segments[-1]) if segments else "unknown"


# --------------------------------------------------------------------------- #
# OCPP frame decoding / logging
# --------------------------------------------------------------------------- #

def decode_frame(text: str) -> dict[str, Any]:
    """Decode an OCPP 1.6J JSON frame (Call / CallResult / CallError)."""
    try:
        msg = json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text[:2000]}
    if not isinstance(msg, list) or len(msg) < 3:
        return {"raw": text[:2000]}
    mtype, unique_id = msg[0], str(msg[1])
    if mtype == 2 and len(msg) >= 4:
        payload = msg[3] if isinstance(msg[3], dict) else {"_": msg[3]}
        return {"type": "call", "unique_id": unique_id, "action": str(msg[2]), "payload": payload}
    if mtype == 3:
        return {"type": "callresult", "unique_id": unique_id, "payload": msg[2]}
    if mtype == 4:
        return {
            "type": "callerror",
            "unique_id": unique_id,
            "errorCode": msg[2],
            "errorDescription": msg[3] if len(msg) > 3 else "",
            "errorDetails": msg[4] if len(msg) > 4 else {},
        }
    return {"raw": text[:2000]}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class Recorder:
    """Logs decoded frames to stdout (optional) and a JSONL file (optional)."""

    def __init__(self, path: str | None, verbose: bool) -> None:
        self.verbose = verbose
        self._fh = open(path, "a", encoding="utf-8") if path else None

    def record(self, direction: str, cp_id: str, text: str) -> None:
        frame = decode_frame(text)
        entry = {"ts": _now(), "dir": direction, "cp_id": cp_id, **frame}
        if self._fh is not None:
            self._fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self._fh.flush()
        if self.verbose:
            action = frame.get("action") or frame.get("type") or frame.get("raw", "")[:40]
            payload = frame.get("payload")
            detail = ""
            if isinstance(payload, dict):
                detail = json.dumps(payload, ensure_ascii=False)[:300]
            print(f"{entry['ts']} {direction:4} cp={cp_id:20} {action} {detail}", flush=True)

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()


# --------------------------------------------------------------------------- #
# Proxy
# --------------------------------------------------------------------------- #

async def pump(src: WebSocket, dst: WebSocket, direction: str, cp_id: str,
               recorder: Recorder) -> None:
    """Forward text frames from ``src`` to ``dst``, logging each one."""
    try:
        while True:
            text = await src.recv_text()
            if text is None:
                break
            recorder.record(direction, cp_id, text)
            await dst.send_text(text)
    except (asyncio.CancelledError, ConnectionError, OSError):
        pass
    finally:
        await dst.close(1001, "peer closed")


async def handle_connection(charger: WebSocket, path: str, peer: str,
                            target: str, recorder: Recorder, log: Callable[[str], None]) -> None:
    cp_id = charge_point_id_from_path(path)
    onward = f"{target.rstrip('/')}/{path.lstrip('/')}"
    log(f"[mitm] connect cp={cp_id} peer={peer} path={path} -> {onward}")

    cloud = await connect_ws(onward)
    if cloud is None:
        log(f"[mitm] could not reach CSMS {target}; closing cp={cp_id}")
        await charger.close(1011, "upstream unavailable")
        return

    up = asyncio.create_task(pump(charger, cloud, "c->s", cp_id, recorder))
    down = asyncio.create_task(pump(cloud, charger, "s->c", cp_id, recorder))
    try:
        done, pending = await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await asyncio.gather(*done, return_exceptions=True)
    finally:
        await charger.close(1001, "bye")
        await cloud.close(1001, "bye")
        log(f"[mitm] disconnect cp={cp_id}")


async def main() -> None:
    parser = argparse.ArgumentParser(
        description="MITM OCPP 1.6J proxy for the Rheidon WB500-11K charger.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--listen", default="0.0.0.0:7073",
                        help="local listen address host:port (default 0.0.0.0:7073)")
    parser.add_argument("--target", default="ws://8.211.24.170:7073",
                        help="upstream CSMS base URL (default ws://8.211.24.170:7073)")
    parser.add_argument("--log", default=None,
                        help="append decoded frames as JSONL to this file")
    parser.add_argument("--verbose", action="store_true",
                        help="also print decoded frames to stdout")
    args = parser.parse_args()

    host, _, port_s = args.listen.rpartition(":")
    if not host or not port_s:
        host, port_s = "0.0.0.0", args.listen
    port = int(port_s)

    def log(msg: str) -> None:
        print(f"{_now()} {msg}", flush=True)

    recorder = Recorder(args.log, args.verbose)

    async def on_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        accepted = await accept_ws(reader, writer)
        if accepted is None:
            return
        ws, path, peer = accepted
        await handle_connection(ws, path, peer, args.target, recorder, log)

    server = await asyncio.start_server(on_client, host, port)
    sockets = server.sockets or []
    bound = sockets[0].getsockname() if sockets else (host, port)
    log(f"[mitm] listening on ws://{bound[0]}:{bound[1]} forwarding to {args.target}")
    try:
        await server.serve_forever()
    except asyncio.CancelledError:
        pass
    finally:
        server.close()
        await server.wait_closed()
        recorder.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
