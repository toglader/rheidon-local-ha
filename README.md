# Rheidon WB500-11K — Local control via OCPP (Home Assistant)

> **Version 0.5.12**

A **fully local** Home Assistant integration for the Rheidon WB500-11K / WB500-11K-C-EU
wallbox — no Rheidon cloud, no Bluetooth.

> Also available: a **[cloud-based integration](https://github.com/toglader/rheidon-ha)**
> that talks to the official Rheidon cloud (no router changes, but needs internet + an
> account).

The charger is a standard **OCPP 1.6J** charge point (an ESP32). It normally dials the
vendor's cloud CSMS at the public IP `8.211.24.170:7073` (what `api.rheidon-tech.com`
resolves to; plain WebSocket, path `/ws/CentralSystemService/<id>`). This integration runs
a **local CSMS** inside Home Assistant; point the charger at it — either by repointing its
CSMS through the Rheidon cloud, or by redirecting the connection — and you get full local
control.

## What it does

- **Monitor** — per-phase voltage/current/power/energy, total energy (kWh), status.
- **AC500 monitor** — when a Bluetti AC500 (or compatible) battery/inverter is paired,
  its per-phase voltage/current/power, total power, status and PWM are exposed too
  (custom `AC500MeterValues` / `ReportAC500Status` actions).
- **Start / Stop** — `RemoteStartTransaction` / `RemoteStopTransaction`.
- **Set current** — custom `SetCurrent {connectorId, current}` (6–16 A).
- **Set mode** — custom `SetChargingModeRequest {connectorId, chargingMode}`
  (`ECO` / `MAX` / `Manual` / `Plug Now`).

## Requirements

- Home Assistant 2024.1+ (runs a local OCPP CSMS on a TCP port).
- The charger must be able to reach HA on the CSMS port.

## 1. Point the charger at Home Assistant

The charger dials a hard-coded `8.211.24.170:7073` CSMS by default. Make it dial Home
Assistant instead using **one** of these options. You can switch back or change the CSMS
later — see [Change the CSMS later](#change-the-csms-later).

### Option A — repoint the CSMS via the cloud (no router changes)

The Rheidon+ app has an OCPP-settings page; the bundled script does the same from the
command line. It logs into your Rheidon+ account, sets the charger's CSMS URL to
`ws://<host>:<port>/ws/CentralSystemService/<deviceNo>`, and enables the OCPP override:

```bash
python3 scripts/rheidon_csms.py set --host <ha-ip> --port 7073
```

- `<ha-ip>` must be reachable from the charger (same LAN / subnet).
- The charger must be **online with the Rheidon cloud** when you run it; the new address
  applies on its next (re)connect — power-cycle it afterwards if it doesn't pick it up.
- If `set` finishes with `saved serverUrl: None` (or empty), the cloud did not persist the
  override — your charger revision does not support cloud-side repointing, so use
  **Option B** (DNAT) instead.
- With several devices, pass `--dev-id <devId>` or `--device-no <deviceNo>` **before** the
  subcommand, e.g. `python3 scripts/rheidon_csms.py --dev-id <devId> status`.

### Option B — router DNAT (no cloud involved)

Redirect the hard-coded `8.211.24.170:7073` to HA:

```bash
iptables -t nat -A PREROUTING -s <charger-ip> -d 8.211.24.170 -p tcp \
    --dport 7073 -j DNAT --to <ha-ip>:7073
```
(OpenWrt: a port-forward / traffic rule, source = charger, destination `8.211.24.170`,
port 7073, redirect to HA.)

To stop redirecting to HA, remove the rule with `-D` instead of `-A` (or disable the
OpenWrt traffic rule), then power-cycle the charger.

### Change the CSMS later

Only one CSMS is active at a time. If the charger is pointed only at Home Assistant, the
Rheidon cloud shows it as offline and cloud-only features are unavailable — unless you
enable the [cloud relay](#cloud-relay---also-control-from-the-app) below.

Use the script to inspect or change the target (run from the repo root):

```bash
# Show the current CSMS URL, enabled state, connection state and last error
python3 scripts/rheidon_csms.py status

# Point at Home Assistant again, or at a new host / port
python3 scripts/rheidon_csms.py set --host <ha-ip> --port 7073

# Or supply a full custom WebSocket URL
python3 scripts/rheidon_csms.py set --url wss://<host>:<port>/ws/CentralSystemService/<deviceNo>

# Restore the vendor cloud CSMS (needed for the Rheidon+ app / cloud firmware updates)
python3 scripts/rheidon_csms.py reset

# Preview a change without saving it
python3 scripts/rheidon_csms.py set --host <ha-ip> --port 7073 --dry-run
python3 scripts/rheidon_csms.py reset --dry-run
```

- `set` enables the OCPP server override (`ocppEnable: true`); `reset` restores
  `ws://8.211.24.170:7073/ws/CentralSystemService/<deviceNo>` and disables the override.
- The cloud API only queues a change; the charger applies it when it next connects to the
  Rheidon cloud. If it is currently offline to the cloud (for example because of a local
  redirect), revert that redirect and power-cycle the charger so it can pick up the new
  configuration.
- If you used **Option B** (DNAT), `reset` does not remove the router rule — remove that
  too. If you used both options, undo both.
- Credentials come from `RHEIDON_EMAIL` / `RHEIDON_PASSWORD` env vars, or are prompted
  (`--email` is also supported); the password prompt is hidden.
- After switching, check `status` and the integration's **Connected** binary sensor.

### Make the CSMS port reachable

In all cases the CSMS listen port must be reachable from the charger. For **Docker**,
publish it, e.g. `-p 7073:7073`.

> **Charger IP and Docker NAT** — the charger-IP allow-list compares the *peer address of
> the inbound connection*. With HA in Docker bridge networking (`-p 7073:7073`), that peer
> address is the Docker gateway (for example `172.17.0.1`), not the charger's LAN address,
> because the connection is NAT'd. In that case either run HA with `--network host` (so the
> charger's real address is visible), or leave the charger IP empty and rely on your network
> isolation.

## Cloud relay — also control from the app

By default the charger is controlled only by Home Assistant. You can optionally **relay**
its OCPP connection to the Rheidon cloud, so the charger also appears in the Rheidon+ app
and can be started/stopped, current- and mode-set from there — while still connected
locally:

- Home Assistant acts as a transparent OCPP proxy: it opens an outbound WebSocket to the
  vendor CSMS and forwards the charger's frames in both directions.
- The Rheidon cloud stays the authoritative CSMS (it answers the charger and tracks
  sessions/billing). Home Assistant observes the traffic to build its entities and injects
  its own control commands (start/stop, current, mode) directly.
- If the cloud is unreachable when the charger connects, the integration falls back to a
  standalone local CSMS for that session.

Enable it in **Settings → Devices & services → Rheidon Local → ⋮ → Configure → Cloud
relay**: toggle **Relay to cloud** and confirm the **Cloud CSMS URL** (default
`ws://8.211.24.170:7073/ws/CentralSystemService`, the vendor cloud; the charger's device id
is appended automatically). The change applies immediately — the charger reconnects by
itself, or power-cycle it to speed it up.

Notes:

- With relay on, RFID authorization and session tracking are handled by the Rheidon cloud
  (the local "accept all cards" behaviour is bypassed). Register your cards in the app if
  you need specific authorization.
- Local and app commands can both change current/mode; the last one wins. Avoid scheduling
  conflicting changes at the same time.
- Cloud firmware checks/updates need the charger to be reachable by the cloud; the relay
  provides that path (the charger shows online in the app again).

## 2. Install

HACS → ⋮ → Custom repositories → `https://github.com/toglader/rheidon-local-ha`
(category **Integration**) — or copy `custom_components/rheidon_local/` into
`<config>/custom_components/`.

## 3. Configure

Settings → Devices & services → Add integration → **"Rheidon Local (OCPP)"**:

- **Port** — the CSMS listen port (default `7073`).
- **idTag** — an RFID id for start (optional). Leave empty to auto-use the first card
  reported by the charger, or pick one at runtime with the **RFID tag** select entity.
- **Charger IP address** — optional. When set, the CSMS only accepts the OCPP connection
  from this peer and drops everything else, so another host on the network can't impersonate
  the charger and receive your commands (including the RFID tag). Leave empty to accept any
  peer.
- **Relay to cloud** — optional; proxies the connection to the Rheidon cloud so the app can
  also control the charger (see [Cloud relay](#cloud-relay---also-control-from-the-app)).

## Entities

| Domain | Entities |
| --- | --- |
| `binary_sensor` | Connected, Charging, AC500 status, AC500 paired |
| `sensor` | Voltage L1/L2/L3, Current L1/L2/L3, Power L1/L2/L3, Power, Energy (kWh), Status, Charge current, RFID cards, AC500 Voltage L1/L2/L3, AC500 Current L1/L2/L3, AC500 Power L1/L2/L3, AC500 Power, AC500 PWM |
| `number` | Charge current (6–16 A) |
| `select` | Charge mode (ECO / MAX / Manual / Plug Now), RFID tag |
| `button` | Start charging, Stop charging |

The **AC500** entities appear when a battery/inverter is paired to the charger; they read
the charger's custom `AC500MeterValues` reports (per-phase voltage/current/power, plus the
`CP_PWM` control value), `ReportAC500Status`, and the `ac500*` fields of `ReportInitSnapshot`.

## Authorization

All RFID cards are accepted — the local CSMS authorizes any tag presented to the
charger (no whitelist). The **RFID tag** select only controls which tag is used for
*remote* start (HA-initiated); it does not restrict which physical cards work.

When [cloud relay](#cloud-relay---also-control-from-the-app) is enabled, authorization is
instead handled by the Rheidon cloud.

## Charging schedules

Up to **10** schedules, managed from the integration's **Configure** menu (Settings →
Devices & services → Rheidon Local → ⋮ → Configure). Each schedule has:

- **Enabled** toggle
- **Start** and/or **Stop** time (either or both)
- **Days** (Mon–Sun, week starts Monday)
- **Mode** (ECO / MAX / Manual / Plug Now, or leave as-is)
- **Current** (6–16 A, or leave as-is)
- **Repeat weekly** toggle (off = one-time, auto-disables after it fires)
- add / edit / delete

On a scheduled start, the scheduler applies the schedule's mode and current (if set),
then starts charging.

The scheduler checks once a minute and sends start/stop at the matching wall-clock time
(local time). A schedule whose **Stop** time is earlier than (or equal to) its **Start**
time crosses midnight: it stops on the following day.

The charger connects in and reports automatically; entities populate once it does.

## Reverse-engineering the OCPP protocol (MITM proxy)

The WB500-11K speaks standard OCPP 1.6J, but its current/mode/plug-now controls use
**custom, non-standard** actions that aren't in the OCPP spec. These were discovered by
sitting a man-in-the-middle proxy between the charger and the Rheidon cloud and watching
the frames. `scripts/mitm_proxy.py` is that tool, kept in the repo so the protocol can be
re-examined on future firmware (new actions, changed payloads).

```
python3 scripts/mitm_proxy.py --help
python3 scripts/mitm_proxy.py                          # listen 0.0.0.0:7073 -> ws://8.211.24.170:7073
python3 scripts/mitm_proxy.py --log capture.jsonl --verbose
```

It listens for the charger's WebSocket connection, dials the real CSMS, forwards every
frame unchanged (so charging and billing keep working), and decodes each OCPP JSON frame
to stdout and/or a JSONL capture file.

**Point the charger at the proxy** — either redirect the CSMS address at the router, or
repoint it via the cloud (see [Point the charger at Home Assistant](#1-point-the-charger-at-home-assistant)),
using the proxy's address instead of Home Assistant:

```bash
python3 scripts/rheidon_csms.py set --host <proxy-ip> --port 7073
```

The proxy preserves the charger's request path (`/ws/CentralSystemService/<deviceNo>`), so
the cloud still sees the charger's identity. Each capture line looks like:

```json
{"ts": "2026-12-29T10:00:00.000Z", "dir": "c->s", "cp_id": "DEV001",
 "type": "call", "action": "SetCurrent", "unique_id": "123",
 "payload": {"connectorId": 1, "current": 16}}
```

The custom actions the local integration relies on (and their direction):

| Direction | Action | Payload |
| --- | --- | --- |
| charger → CSMS | `SetCurrent` | `{connectorId, current}` |
| charger → CSMS | `SetChargingModeRequest` | `{connectorId, chargingMode}` |
| charger → CSMS | `ReportCurrent` | `{current}` |
| charger → CSMS | `ReportChargingModeRequest` | `{chargingMode}` |
| charger → CSMS | `ReportInitSnapshot` | `{chargingMode, setCurrent, plugNow, cableMaxCurrent, …}` |
| charger → CSMS | `ReportChargeDelay` | `{delayInTime}` |
| charger → CSMS | `UploadCardInfo` | `{cardList}` |
| charger → CSMS | `AC500MeterValues` | `{meterValue: [{sampledValue: […per-phase V/A/W…], CP_PWM}]}` |
| charger → CSMS | `ReportAC500Status` | `{connectorId, status}` |

## Charger emulator (development)

`scripts/charger_emulator.py` simulates a WB500-11K (OCPP 1.6J) so you can test the
integration without the physical charger. It connects to the local CSMS, reports the
charger and AC500 measurements, and accepts the integration's commands, while you control
the car/plug/charging state live.

Start the integration (or a CSMS on port 7073) and run:

```bash
python3 scripts/charger_emulator.py                          # default ws://127.0.0.1:7073/...
python3 scripts/charger_emulator.py --plugged --no-ac500     # start plugged in, no AC500
python3 scripts/charger_emulator.py --charge                  # start charging after boot
python3 scripts/charger_emulator.py --http-port 8081         # enable HTTP control API
```

Interactive commands (stdin; type `help`):

| Command | Effect |
| --- | --- |
| `plug` / `unplug` | plug/unplug the car (`Available` ↔ `Preparing`/`Charging`) |
| `start` / `stop` | start/stop a charging transaction locally |
| `current <6-16>` | set the charge-current limit |
| `mode <ECO\|MAX\|Manual\|Plug Now>` | set the charge mode |
| `delay <HH:MM[:SS]>` | set the charge delay |
| `ac500 on\|off` | pair/unpair the AC500 and toggle its measurements |
| `cards <id[,id...]>` | set the reported RFID cards |
| `status` | print the current state |
| `quit` | stop the emulator |

Optional HTTP control API (`--http-port`):

```bash
curl localhost:8081/status
curl -X POST localhost:8081/plug
curl -X POST localhost:8081/current/10
curl -X POST localhost:8081/mode/MAX
curl -X POST localhost:8081/start
curl -X POST localhost:8081/command -d 'ac500 off'
```

Notes:

- If you configured the integration's **Charger IP address**, set it to `127.0.0.1` (or
  leave it empty) or the emulator's connection will be dropped.
- While charging the emulator accumulates energy; `MeterValues`/`AC500MeterValues` are sent
  every `--meter-interval` seconds (default 5) and `Heartbeat` every `--heartbeat-interval`
  seconds (default 30).
- It reconnects automatically if the integration/CSMS restarts (`--no-reconnect` disables),
  and can emulate different firmware/models via `--device-no`, `--current`,
  `--cable-max-current`, `--ac500`/`--no-ac500`.
