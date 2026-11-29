"""Donetick: the connection and list settings config entry, from the YAML.

Donetick allows more than one entry but gives none a unique id, so the bridge
manages exactly one: an entry created in the UI is adopted and updated in
place, and one is created only if there is none. Several are reported, since
nothing says which to adopt. Updating in place matters more here than for
most: Donetick's entity unique ids include the entry id, so a new entry would
re-create every todo list and sensor under new entity ids. The whole entry is
replaced: `data` and title.

Runs during setup, like the other config entries. The user mapping needs Home
Assistant's users, which are loaded before any integration sets up.

A loaded Donetick entry reloads itself on update: it registers an update
listener, as the last step of its setup.
"""

from __future__ import annotations

from copy import deepcopy
from types import MappingProxyType
from typing import Any, Final

from homeassistant.config_entries import (
    SOURCE_IMPORT,
    ConfigEntry,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant
from homeassistant.loader import IntegrationNotFound

from ...lib.diff import FieldChange, creation_fields, diff_fields
from ...lib.kind import Kind, KindError
from ...lib.plan import Plan, Step
from . import model

DONETICK_DOMAIN: Final = "donetick"

_RELOAD_STATES: Final = frozenset(
    (ConfigEntryState.SETUP_IN_PROGRESS, ConfigEntryState.SETUP_ERROR)
)
"""States in which the entry has read its old data without registering its
update listener. One retrying setup reads the new data on its next try."""


async def _check_entry_version(hass: HomeAssistant) -> None:
    """Refuse to write unless Donetick's current entry version is the rendered one.

    The version is on the flow handler. Donetick is a custom integration, so
    it may not be installed at all.
    """
    from homeassistant.requirements import (  # noqa: PLC0415
        async_get_integration_with_requirements,
    )

    try:
        integration = await async_get_integration_with_requirements(
            hass, DONETICK_DOMAIN
        )
    except IntegrationNotFound as err:
        raise KindError("The Donetick integration isn't installed.") from err
    flow = await integration.async_get_platform("config_flow")
    handler = flow.DonetickConfigFlow
    current = (handler.VERSION, handler.MINOR_VERSION)
    if current != model.ENTRY_VERSION:
        raise KindError(
            f"Donetick config entries are at version {current[0]}.{current[1]}; "
            f"this bridge renders {model.ENTRY_VERSION[0]}."
            f"{model.ENTRY_VERSION[1]}."
        )


def _entries(hass: HomeAssistant) -> list[ConfigEntry]:
    return hass.config_entries.async_entries(DONETICK_DOMAIN, include_ignore=False)


async def _users(hass: HomeAssistant) -> list[model.HaUser]:
    """Every HA user, with the usernames Donetick's `username_mappings` reads."""
    return [
        model.HaUser(
            user_id=user.id,
            usernames=frozenset(
                credential.data["username"]
                for credential in user.credentials
                if credential.auth_provider_type == "homeassistant"
                and isinstance(credential.data.get("username"), str)
            ),
            is_active=user.is_active,
            system_generated=user.system_generated,
        )
        for user in await hass.auth.async_get_users()
    ]


class DonetickKind(Kind):
    async def async_plan(self) -> Plan:
        await _check_entry_version(self.hass)
        user_mapping, problems = model.resolve_user_mapping(
            self.settings.get("user_mapping", {}), await _users(self.hass)
        )
        if problems:
            raise KindError(
                "The user mapping names users the bridge can't find: "
                + "; ".join(problems)
                + "."
            )
        rendered = model.render_donetick(self.settings, user_mapping)
        entries = _entries(self.hass)
        if len(entries) > 1:
            raise KindError(
                f"Found {len(entries)} Donetick config entries; the bridge manages "
                "one, and can't tell which to adopt."
            )
        if not entries:
            return Plan(
                steps=(Step("Create the Donetick config entry", _creation(rendered)),),
                payload=(None, rendered),
            )

        entry = entries[0]
        if (entry.version, entry.minor_version) != model.ENTRY_VERSION:
            raise KindError(
                f"The Donetick entry is at version {entry.version}."
                f"{entry.minor_version}; the bridge renders "
                f"{model.ENTRY_VERSION[0]}.{model.ENTRY_VERSION[1]}."
            )
        if unknown := model.unknown_keys(entry.data, entry.options):
            raise KindError(
                "The Donetick entry has settings the bridge doesn't know, and "
                f"replacing the entry would delete them: {', '.join(unknown)}."
            )
        changes = _changes(entry, rendered)
        if not changes:
            return Plan()
        return Plan(
            steps=(Step("Update the Donetick config entry in place", changes),),
            payload=(entry.entry_id, rendered),
        )

    async def async_apply(self, plan: Plan) -> None:
        entry_id, rendered = plan.payload
        if entry_id is None:
            await self.hass.config_entries.async_add(
                ConfigEntry(
                    data=deepcopy(rendered.data),
                    discovery_keys=MappingProxyType({}),
                    domain=DONETICK_DOMAIN,
                    minor_version=model.ENTRY_VERSION[1],
                    options={},
                    source=SOURCE_IMPORT,
                    subentries_data=None,
                    title=rendered.title,
                    unique_id=None,
                    version=model.ENTRY_VERSION[0],
                )
            )
            return

        entry = self.hass.config_entries.async_get_known_entry(entry_id)
        # Copies, so the entry never shares a dict with the plan and verify
        # compares what Home Assistant holds rather than the plan to itself.
        self.hass.config_entries.async_update_entry(
            entry, title=rendered.title, data=deepcopy(rendered.data), options={}
        )
        # A loaded entry reloads itself through its update listener. One not
        # set up yet reads the new data when it is.
        if entry.state in _RELOAD_STATES:
            self.hass.config_entries.async_schedule_reload(entry_id)

    async def async_verify(self, plan: Plan) -> None:
        _entry_id, rendered = plan.payload
        entries = _entries(self.hass)
        if len(entries) != 1 or _changes(entries[0], rendered):
            raise KindError(
                "After the write, the Donetick entry doesn't match the YAML."
            )

    @classmethod
    async def async_export(cls, hass: HomeAssistant) -> Any:
        entries = _entries(hass)
        if not entries:
            return {}
        return model.export_donetick(entries[0].data, await _users(hass))


def _creation(rendered: model.RenderedEntry) -> tuple[FieldChange, ...]:
    return creation_fields(rendered.data, secret_fields=model.SECRET_KEYS)


def _changes(
    entry: ConfigEntry, rendered: model.RenderedEntry
) -> tuple[FieldChange, ...]:
    return diff_fields({"title": rendered.title}, {"title": entry.title}) + diff_fields(
        rendered.data, entry.data, secret_fields=model.SECRET_KEYS
    )
