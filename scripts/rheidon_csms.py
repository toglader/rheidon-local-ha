#!/usr/bin/env python3
"""Provision the Rheidon WB500 OCPP CSMS server URL via the Rheidon cloud API.

The WB500-11K charge point dials the vendor CSMS at ``ws://8.211.24.170:7073``
(path ``/ws/CentralSystemService/<deviceNo>``) by default.  For fully local
control you can instead point it at your own OCPP CSMS (for example the Rheidon
Local Home Assistant integration).  This script does that repoint through the
official cloud, and can restore the vendor default.

Not every charger revision persists a cloud-side OCPP server URL: if ``set``
finishes with ``saved serverUrl: None`` (or empty), the cloud did not accept the
change and you must use a router DNAT/DNS redirect instead.

Usage:
    python3 scripts/rheidon_csms.py status
    python3 scripts/rheidon_csms.py set --host 192.168.1.10 [--port 7073]
    python3 scripts/rheidon_csms.py reset

The charger must be online for a change to take effect; it picks up the new
server URL on its next (re)connect.  ``reset`` restores the vendor cloud CSMS.

Credentials come from ``RHEIDON_EMAIL`` / ``RHEIDON_PASSWORD`` env vars; the
password is prompted for (hidden, via /dev/tty) when not set.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import termios
import time
import urllib.parse
import urllib.request

API_BASE = os.environ.get("RHEIDON_API_BASE", "https://api.rheidon-tech.com").rstrip("/")

VENDOR_CSMS_HOST = "8.211.24.170"
VENDOR_CSMS_PORT = 7073
CSMS_PATH = "/ws/CentralSystemService"

PATH_LOGIN = "/app-api/user/login"
PATH_LIST = "/app-api/rt/rt-device-bind-user/list2"
PATH_DETAIL = "/app-api/rt/rt-device-bind-user/detail"
PATH_OCPP_GET_CONFIG = "/app-api/rt/rt-device/ocpp/getConfig"
PATH_OCPP_SET_URL = "/app-api/rt/rt-device/ocpp/setServerUrl"
PATH_OCPP_SET_ENABLE = "/app-api/rt/rt-device/ocpp/setEnable"

_OK_CODES = {"200", "20001"}


class RheidonError(Exception):
    """The cloud API rejected a request."""


def read_password() -> str:
    """Return the password from env, or prompt for it (hidden) on /dev/tty."""
    if os.environ.get("RHEIDON_PASSWORD"):
        return os.environ["RHEIDON_PASSWORD"]

    try:
        fd = os.open("/dev/tty", os.O_RDWR)
    except OSError as exc:
        raise SystemExit(
            "RHEIDON_PASSWORD is not set and /dev/tty is unavailable (running "
            "non-interactively?). Set RHEIDON_PASSWORD and retry."
        ) from exc

    old = termios.tcgetattr(fd)
    new = termios.tcgetattr(fd)
    new[3] &= ~termios.ECHO
    sys.stderr.write("Rheidon+ password (not echoed): ")
    sys.stderr.flush()
    buf = b""
    try:
        termios.tcsetattr(fd, termios.TCSADRAIN, new)
        while True:
            ch = os.read(fd, 1)
            if not ch or ch in (b"\r", b"\n"):
                break
            if ch in (b"\x7f", b"\b"):
                buf = buf[:-1] if buf else b""
            else:
                buf += ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        sys.stderr.write("\n")
        sys.stderr.flush()
        os.close(fd)
    return buf.decode("utf-8", "replace")


def read_email(args) -> str:
    if args.email:
        return args.email
    if os.environ.get("RHEIDON_EMAIL"):
        return os.environ["RHEIDON_EMAIL"]
    sys.stderr.write("Rheidon+ email: ")
    sys.stderr.flush()
    return sys.stdin.readline().strip()


def request(method: str, path: str, body=None, token: str | None = None, params=None):
    """Call the Rheidon cloud API and return the ``data`` payload."""
    url = API_BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    headers = {
        "Accept": "application/json",
        "Accept-Language": "en",
        "User-Agent": "rheidon-local-ha/0.5",
    }
    if body is not None:
        headers["Content-Type"] = "application/json;charset=utf-8"
    if token:
        headers["Authorization"] = "Bearer " + token

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            envelope = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        raise RheidonError(f"HTTP {exc.code} from {path}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RheidonError(f"network error contacting {API_BASE}: {exc}") from exc

    if not isinstance(envelope, dict):
        envelope = {"code": "200", "data": envelope}
    ok = envelope.get("success") is True or str(envelope.get("code")) in _OK_CODES
    if not ok:
        msg = envelope.get("msg") or envelope.get("message") or f"code {envelope.get('code')}"
        raise RheidonError(f"{path}: {msg}")
    return envelope.get("data")


def login(email: str, password: str) -> str:
    data = request(
        "POST",
        PATH_LOGIN,
        {"loginType": "PHONE_EMAIL", "password": password, "userName": email},
    )
    if not isinstance(data, dict) or not data.get("token"):
        raise RheidonError("login succeeded but returned no token")
    return data["token"]


def list_devices(token: str) -> list[dict]:
    data = request("GET", PATH_LIST, token=token)
    if isinstance(data, dict):
        data = next(
            (data[k] for k in ("records", "list", "rows", "data") if isinstance(data.get(k), list)),
            [],
        )
    return [d for d in (data or []) if isinstance(d, dict)]


def pick_device(devices: list[dict], args) -> dict:
    if args.dev_id:
        for d in devices:
            if str(d.get("devId")) == str(args.dev_id):
                return d
        raise SystemExit(f"--dev-id {args.dev_id} not found in your account")
    if args.device_no:
        for d in devices:
            if str(d.get("deviceNo")) == args.device_no:
                return d
        raise SystemExit(f"--device-no {args.device_no} not found in your account")

    wb = [d for d in devices if "WB500" in str(d.get("deviceModel", ""))]
    pool = wb or devices
    if len(pool) == 1:
        return pool[0]
    if not pool:
        raise SystemExit("no devices found in your Rheidon+ account")

    print("Multiple devices; pick one with --dev-id (or --device-no):", file=sys.stderr)
    for d in devices:
        print(
            f"  {d.get('deviceModel')} | {d.get('devName')} | "
            f"devId={d.get('devId')} | deviceNo={d.get('deviceNo')}",
            file=sys.stderr,
        )
    raise SystemExit(1)


def device_detail(token: str, bind_id: str) -> dict:
    data = request("GET", PATH_DETAIL, token=token, params={"id": bind_id})
    return data if isinstance(data, dict) else {}


def get_config(token: str, dev_id: str) -> dict:
    data = request("POST", PATH_OCPP_GET_CONFIG, {"devId": dev_id}, token=token)
    return data if isinstance(data, dict) else {}


def set_server_url(token: str, dev_id: str, url: str) -> None:
    request(
        "POST",
        PATH_OCPP_SET_URL,
        {"devId": dev_id, "serverUrl": url, "userAccount": "", "loginPassword": ""},
        token=token,
    )


def set_enable(token: str, dev_id: str, enable: bool) -> None:
    request("POST", PATH_OCPP_SET_ENABLE, {"devId": dev_id, "ocppEnable": enable}, token=token)


def vendor_url(device_no: str) -> str:
    return f"ws://{VENDOR_CSMS_HOST}:{VENDOR_CSMS_PORT}{CSMS_PATH}/{device_no}"


def build_url(args, device_no: str) -> str:
    if args.url:
        return args.url.rstrip("/")
    if not args.host:
        raise SystemExit("set requires --host (or --url for a full explicit URL)")
    scheme = args.scheme or "ws"
    return f"{scheme}://{args.host}:{args.port}{CSMS_PATH}/{device_no}"


def connect(args) -> tuple[str, dict, dict]:
    """Log in, pick the device, and return (token, device, detail)."""
    email = read_email(args)
    password = read_password()
    token = login(email, password)

    devices = list_devices(token)
    dev = pick_device(devices, args)
    dev_id = str(dev.get("devId") or "")
    bind_id = str(dev.get("id") or "")
    if not dev_id and bind_id:
        detail = device_detail(token, bind_id)
        dev_id = str(detail.get("devId") or "")

    detail = device_detail(token, bind_id) if bind_id else dev
    return token, dev, detail


def print_device(dev: dict, detail: dict) -> None:
    print(
        f"device: {dev.get('deviceModel')} | {dev.get('devName')} | "
        f"devId={dev.get('devId')} | deviceNo={detail.get('deviceNo') or dev.get('deviceNo')}"
    )
    online = detail.get("online")
    if online is not None:
        state = "online" if online else "OFFLINE"
        if not online:
            state += f" (last report {detail.get('lastReportTime')})"
        print(f"  state: {state}")


def cmd_status(args) -> int:
    token, dev, detail = connect(args)
    dev_id = str(detail.get("devId") or dev.get("devId") or "")
    print_device(dev, detail)
    if not dev_id:
        raise SystemExit("could not determine devId for this device")

    cfg = get_config(token, dev_id)
    print("OCPP config:")
    for key in (
        "ocppServerUrl",
        "ocppEnable",
        "ocppConnectionState",
        "ocppLastError",
        "ocppFreeChargingEnable",
    ):
        print(f"  {key}: {cfg.get(key)}")
    return 0


def cmd_set(args) -> int:
    token, dev, detail = connect(args)
    dev_id = str(detail.get("devId") or dev.get("devId") or "")
    device_no = str(detail.get("deviceNo") or dev.get("deviceNo") or "")
    if not dev_id:
        raise SystemExit("could not determine devId for this device")
    if not device_no:
        raise SystemExit("could not determine deviceNo (charge point id) for this device")

    print_device(dev, detail)
    if detail.get("online") is False:
        print(
            "  ⚠ charger is OFFLINE — the config is saved in the cloud but will only be "
            "applied once the charger reconnects.",
            file=sys.stderr,
        )

    url = build_url(args, device_no)
    print(f"  current serverUrl: {get_config(token, dev_id).get('ocppServerUrl')}")
    print(f"  new     serverUrl: {url}")

    if not args.dry_run:
        set_server_url(token, dev_id, url)
        set_enable(token, dev_id, True)
        time.sleep(1.0)
        cfg = get_config(token, dev_id)
        saved = cfg.get("ocppServerUrl")
        print(f"  saved   serverUrl: {saved}")
        print(f"  ocppEnable: {cfg.get('ocppEnable')}")
        if not saved or not str(saved).strip():
            print(
                "  ⚠ the cloud did NOT persist the server URL (ocppServerUrl is still empty).",
                file=sys.stderr,
            )
            print(
                "  ⚠ your charger model may not support cloud-side CSMS repointing; "
                "use the router DNAT/DNS redirect method instead.",
                file=sys.stderr,
            )
        else:
            print(
                "  ✔ done — power-cycle the charger (or wait for it to reconnect) and it will "
                "dial your CSMS instead of the vendor."
            )
    else:
        print("  (dry run — nothing changed)")
    return 0


def cmd_reset(args) -> int:
    token, dev, detail = connect(args)
    dev_id = str(detail.get("devId") or dev.get("devId") or "")
    device_no = str(detail.get("deviceNo") or dev.get("deviceNo") or "")
    if not dev_id:
        raise SystemExit("could not determine devId for this device")

    print_device(dev, detail)
    if detail.get("online") is False:
        print(
            "  ⚠ charger is OFFLINE — the config is saved in the cloud but will only be "
            "applied once the charger reconnects.",
            file=sys.stderr,
        )

    url = vendor_url(device_no) if device_no else None
    print(f"  current serverUrl: {get_config(token, dev_id).get('ocppServerUrl')}")
    print(f"  restoring serverUrl: {url} (vendor default)")

    if not args.dry_run:
        if url:
            set_server_url(token, dev_id, url)
        set_enable(token, dev_id, False)
        cfg = get_config(token, dev_id)
        print(f"  saved   serverUrl: {cfg.get('ocppServerUrl')}")
        print(f"  ocppEnable: {cfg.get('ocppEnable')}")
        print("  ✔ done — charger is back on the vendor cloud CSMS.")
    else:
        print("  (dry run — nothing changed)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rheidon_csms.py",
        description="Repoint the Rheidon WB500 OCPP CSMS server URL via the cloud.",
    )
    p.add_argument("--email", help="Rheidon+ account email (default: $RHEIDON_EMAIL, else prompt)")
    p.add_argument("--dev-id", help="Select device by devId")
    p.add_argument("--device-no", help="Select device by deviceNo")

    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("status", help="show the current OCPP CSMS config")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("set", help="point the charger at your own CSMS")
    sp.add_argument("--host", help="CSMS host (your Home Assistant IP/hostname)")
    sp.add_argument("--port", type=int, default=7073, help="CSMS port (default 7073)")
    sp.add_argument("--scheme", choices=("ws", "wss"), default="ws", help="ws (default) or wss")
    sp.add_argument("--url", help="full explicit URL, e.g. ws://10.0.0.5:7073/ws/CentralSystemService/xxx")
    sp.add_argument("--dry-run", action="store_true", help="print what would change, do nothing")
    sp.set_defaults(func=cmd_set)

    sp = sub.add_parser("reset", help="restore the vendor cloud CSMS")
    sp.add_argument("--dry-run", action="store_true", help="print what would change, do nothing")
    sp.set_defaults(func=cmd_reset)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except RheidonError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
