"""Config flow for the Rheidon local (OCPP) integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector

from .const import (
    CHARGE_MODES,
    CONF_CHARGER_IP,
    CONF_ID_TAG,
    CONF_PORT,
    CONF_RELAY,
    CONF_RELAY_URL,
    CONF_SCHEDULES,
    CURRENT_MAX,
    CURRENT_MIN,
    DEFAULT_CHARGER_IP,
    DEFAULT_ID_TAG,
    DEFAULT_PORT,
    DEFAULT_RELAY_URL,
    DOMAIN,
    MAX_SCHEDULES,
    WEEKDAYS,
)


def _norm_hhmm(value: Any) -> str:
    if not value:
        return ""
    return str(value)[:5]


def _as_int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_time_default(value: Any) -> str | None:
    if not value:
        return None
    return f"{str(value)[:5]}:00"


def _day_options() -> list[selector.SelectOptionDict]:
    return [
        selector.SelectOptionDict(value=str(i), label=WEEKDAYS[i])
        for i in range(7)
    ]


def _mode_options() -> list[selector.SelectOptionDict]:
    options = [selector.SelectOptionDict(value="", label="Leave as-is")]
    options += [
        selector.SelectOptionDict(value=m, label=m) for m in CHARGE_MODES
    ]
    return options


def _schedule_label(schedule: dict[str, Any], index: int) -> str:
    times = []
    if schedule.get("start"):
        times.append(f"start {schedule['start']}")
    if schedule.get("stop"):
        times.append(f"stop {schedule['stop']}")
    days = schedule.get("days", [])
    day_str = ", ".join(WEEKDAYS[d][:3] for d in days) or "no days"
    body = " / ".join(times) if times else "no times"
    profile = []
    if schedule.get("mode"):
        profile.append(str(schedule["mode"]))
    if schedule.get("current") is not None:
        profile.append(f"{schedule['current']}A")
    if profile:
        body += f" ({' '.join(profile)})"
    enabled = "" if schedule.get("enabled", True) else " [off]"
    return f"{index + 1}: {day_str} · {body}{enabled}"


def _schedule_schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    defaults = defaults or {}
    start = _to_time_default(defaults.get("start"))
    stop = _to_time_default(defaults.get("stop"))
    current = defaults.get("current")
    return vol.Schema(
        {
            vol.Optional("name", default=defaults.get("name", "")): str,
            vol.Required("enabled", default=bool(defaults.get("enabled", True))): bool,
            vol.Optional(
                "start", description={"suggested_value": start} if start else None
            ): selector.TimeSelector(),
            vol.Optional(
                "stop", description={"suggested_value": stop} if stop else None
            ): selector.TimeSelector(),
            vol.Required(
                "days", default=[str(d) for d in defaults.get("days", [])]
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=_day_options(), multiple=True, mode="dropdown"
                )
            ),
            vol.Required("repeat", default=bool(defaults.get("repeat", True))): bool,
            vol.Required("mode", default=defaults.get("mode", "")): selector.SelectSelector(
                selector.SelectSelectorConfig(options=_mode_options())
            ),
            vol.Optional(
                "current",
                description={"suggested_value": current} if current is not None else None,
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=CURRENT_MIN, max=CURRENT_MAX, step=1, mode="box",
                    unit_of_measurement="A",
                )
            ),
        }
    )


class RheidonLocalConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Rheidon local (OCPP)."""

    VERSION = 1

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return RheidonLocalOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            port = int(user_input[CONF_PORT])
            id_tag = (user_input.get(CONF_ID_TAG) or "").strip()
            charger_ip = (user_input.get(CONF_CHARGER_IP) or "").strip()
            if not 1 <= port <= 65535:
                errors["base"] = "invalid_port"
            else:
                relay_enabled = bool(user_input.get(CONF_RELAY, False))
                relay_url = (user_input.get(CONF_RELAY_URL) or "").strip() or DEFAULT_RELAY_URL
                return self.async_create_entry(
                    title=f"Rheidon Local (port {port})",
                    data={
                        CONF_PORT: port,
                        CONF_ID_TAG: id_tag,
                        CONF_CHARGER_IP: charger_ip,
                    },
                    options={
                        CONF_SCHEDULES: [],
                        CONF_RELAY: relay_enabled,
                        CONF_RELAY_URL: relay_url,
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PORT, default=DEFAULT_PORT): vol.All(
                        vol.Coerce(int), vol.Range(min=1, max=65535)
                    ),
                    vol.Required(CONF_ID_TAG, default=DEFAULT_ID_TAG): str,
                    vol.Optional(CONF_CHARGER_IP, default=DEFAULT_CHARGER_IP): str,
                    vol.Required(CONF_RELAY, default=False): bool,
                    vol.Optional(CONF_RELAY_URL, default=DEFAULT_RELAY_URL): str,
                }
            ),
            errors=errors,
        )


class RheidonLocalOptionsFlow(config_entries.OptionsFlow):
    """Options flow to manage charging schedules."""

    def __init__(self) -> None:
        self._schedules: list[dict[str, Any]] | None = None
        self._edit_index: int | None = None

    def _load_schedules(self) -> None:
        if self._schedules is None:
            self._schedules = [
                dict(s) for s in (self.config_entry.options.get(CONF_SCHEDULES) or [])
            ]

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        self._load_schedules()
        menu = ["add"]
        if self._schedules:
            menu += ["edit", "delete"]
        menu += ["relay", "done"]
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_relay(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            options = dict(self.config_entry.options)
            options[CONF_RELAY] = bool(user_input.get(CONF_RELAY, False))
            options[CONF_RELAY_URL] = (
                (user_input.get(CONF_RELAY_URL) or "").strip() or DEFAULT_RELAY_URL
            )
            return self.async_create_entry(title="", data=options)

        current = dict(self.config_entry.options)
        return self.async_show_form(
            step_id="relay",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_RELAY, default=bool(current.get(CONF_RELAY, False))): bool,
                    vol.Optional(
                        CONF_RELAY_URL, default=current.get(CONF_RELAY_URL) or DEFAULT_RELAY_URL
                    ): str,
                }
            ),
            errors=errors,
        )

    async def async_step_add(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        self._load_schedules()
        errors: dict[str, str] = {}
        if user_input is not None:
            if len(self._schedules) >= MAX_SCHEDULES:
                errors["base"] = "max_schedules"
            else:
                start = _norm_hhmm(user_input.get("start"))
                stop = _norm_hhmm(user_input.get("stop"))
                if not start and not stop:
                    errors["base"] = "no_times"
                else:
                    self._schedules.append(
                        {
                            "name": (user_input.get("name") or "").strip(),
                            "enabled": bool(user_input.get("enabled", True)),
                            "start": start,
                            "stop": stop,
                            "days": [int(d) for d in user_input.get("days", [])],
                            "repeat": bool(user_input.get("repeat", True)),
                            "mode": user_input.get("mode") or "",
                            "current": _as_int_or_none(user_input.get("current")),
                        }
                    )
                    return await self.async_step_init()
        return self.async_show_form(
            step_id="add", data_schema=_schedule_schema(), errors=errors
        )

    async def async_step_edit(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is None:
            options = [
                selector.SelectOptionDict(value=str(i), label=_schedule_label(s, i))
                for i, s in enumerate(self._schedules)
            ]
            return self.async_show_form(
                step_id="edit",
                data_schema=vol.Schema(
                    {
                        vol.Required("index"): selector.SelectSelector(
                            selector.SelectSelectorConfig(options=options)
                        )
                    }
                ),
            )
        self._edit_index = int(user_input["index"])
        return await self.async_step_edit_form()

    async def async_step_edit_form(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        idx = self._edit_index
        schedule = self._schedules[idx]
        if user_input is not None:
            start = _norm_hhmm(user_input.get("start"))
            stop = _norm_hhmm(user_input.get("stop"))
            if not start and not stop:
                errors["base"] = "no_times"
            else:
                self._schedules[idx] = {
                    "name": (user_input.get("name") or "").strip(),
                    "enabled": bool(user_input.get("enabled", True)),
                    "start": start,
                    "stop": stop,
                    "days": [int(d) for d in user_input.get("days", [])],
                    "repeat": bool(user_input.get("repeat", True)),
                    "mode": user_input.get("mode") or "",
                    "current": _as_int_or_none(user_input.get("current")),
                }
                return await self.async_step_init()
        return self.async_show_form(
            step_id="edit_form",
            data_schema=_schedule_schema(defaults=schedule),
            errors=errors,
        )

    async def async_step_delete(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is None:
            options = [
                selector.SelectOptionDict(value=str(i), label=_schedule_label(s, i))
                for i, s in enumerate(self._schedules)
            ]
            return self.async_show_form(
                step_id="delete",
                data_schema=vol.Schema(
                    {
                        vol.Required("index"): selector.SelectSelector(
                            selector.SelectSelectorConfig(options=options)
                        )
                    }
                ),
            )
        self._schedules.pop(int(user_input["index"]))
        return await self.async_step_init()

    async def async_step_done(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        options = dict(self.config_entry.options)
        options[CONF_SCHEDULES] = self._schedules
        return self.async_create_entry(title="", data=options)
