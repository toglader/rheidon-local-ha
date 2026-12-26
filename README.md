# Rheidon WB500-11K — Local control via OCPP (Home Assistant)

> **Version 0.5.6**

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
- **Start / Stop** — `RemoteStartTransaction` / `RemoteStopTransaction`.
- **Set current** — custom `SetCurrent {connectorId, current}` (6–16 A).
- **Set mode** — custom `SetChargingModeRequest {connectorId, chargingMode}`
  (`ECO` / `MAX` / `Manual` / `Plug Now`).

## Requirements

- Home Assistant 2024.1+ (runs a local OCPP CSMS on a TCP port).
- The charger must be able to reach HA on the CSMS port.

## 1. Point the charger at Home Assistant

The charger dials a hard-coded `8.211.24.170:7073` CSMS. Make it dial Home Assistant
instead using **one** of these options.

### Option A — repoint the CSMS via the cloud (no router changes)

The Rheidon+ app has an OCPP-settings page; the bundled script does the same from the
command line. It logs into your Rheidon+ account and repoints the charger at your CSMS:

```bash
python3 scripts/rheidon_csms.py set --host <ha-ip> --port 7073
```

- `<ha-ip>` must be reachable from the charger (same LAN / subnet).
- The charger must be **online** when you run it; the new address applies on its next
  (re)connect — power-cycle it afterwards if it doesn't pick it up.
- Check / revert any time:
  ```bash
  python3 scripts/rheidon_csms.py status
  python3 scripts/rheidon_csms.py reset   # restore the vendor cloud CSMS
  ```
- Credentials come from `RHEIDON_EMAIL` / `RHEIDON_PASSWORD` env vars, or are prompted.

### Option B — router DNAT (no cloud involved)

Redirect the hard-coded `8.211.24.170:7073` to HA:

```bash
iptables -t nat -A PREROUTING -s <charger-ip> -d 8.211.24.170 -p tcp \
    --dport 7073 -j DNAT --to <ha-ip>:7073
```
(OpenWrt: a port-forward / traffic rule, source = charger, destination `8.211.24.170`,
port 7073, redirect to HA.)

### Make the CSMS port reachable

In all cases the CSMS listen port must be reachable from the charger. For **Docker**,
publish it, e.g. `-p 7073:7073`.

## 2. Install

HACS → ⋮ → Custom repositories → `https://github.com/toglader/rheidon-local-ha`
(category **Integration**) — or copy `custom_components/rheidon_local/` into
`<config>/custom_components/`.

## 3. Configure

Settings → Devices & services → Add integration → **"Rheidon Local (OCPP)"**:

- **Port** — the CSMS listen port (default `7073`).
- **idTag** — an RFID id for start (optional). Leave empty to auto-use the first card
  reported by the charger, or pick one at runtime with the **RFID tag** select entity.

## Entities

| Domain | Entities |
| --- | --- |
| `binary_sensor` | Connected, Charging |
| `sensor` | Voltage L1/L2/L3, Current L1/L2/L3, Power L1/L2/L3, Power, Energy (kWh), Status, Charge current, RFID cards |
| `number` | Charge current (6–16 A) |
| `select` | Charge mode (ECO / MAX / Manual / Plug Now), RFID tag |
| `button` | Start charging, Stop charging |

## Authorization

All RFID cards are accepted — the local CSMS authorizes any tag presented to the
charger (no whitelist). The **RFID tag** select only controls which tag is used for
*remote* start (HA-initiated); it does not restrict which physical cards work.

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
(local time).

The charger connects in and reports automatically; entities populate once it does.
