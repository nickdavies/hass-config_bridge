"""Donetick against Home Assistant's real config entries and users.

Donetick itself is never set up here — that would try to reach a server. The
entries are real; creating one has its setup patched out, and an existing one
is left unloaded unless a test says otherwise. Checking the entry version
imports Donetick's config flow, so the real integration has to be checked out
(`conftest.DONETICK_ROOT`); the tests at the end run that flow, with its API
client patched, to show the rendering is what it stores.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.auth.models import Credentials
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.loader import DATA_CUSTOM_COMPONENTS
from pytest_homeassistant.common import MockConfigEntry, MockUser

from ..conftest import SetupBridge, ensure_donetick_installed, report

URL = "http://donetick.productivity.svc.cluster.local:2021"
YAML = {"url": URL, "token": "hunter2"}
DATA = {
    "url": URL,
    "token": "hunter2",
    "show_due_in": 7,
    "show_no_due_date": True,
    "create_unified_list": True,
    "create_project_lists": False,
    "create_assignee_lists": False,
    "refresh_interval": 900.0,
    "map_completion_user": False,
    "unmapped_user": "existing",
    "user_mapping": {},
    "user_mapping_initialized": True,
}

# An entry made in the UI, before the bridge managed it.
UI_ENTRY = {
    "domain": "donetick",
    "version": 1,
    "minor_version": 1,
    "title": "Donetick",
    "data": {
        "url": "http://old.example.com",
        "token": "old",
        "show_due_in": 7,
        "show_no_due_date": True,
        "create_unified_list": True,
        "create_project_lists": False,
        "create_assignee_lists": False,
        "refresh_interval": 900.0,
    },
}


@pytest.fixture(autouse=True)
def donetick_installed(hass: HomeAssistant) -> None:
    ensure_donetick_installed()
    hass.data.pop(DATA_CUSTOM_COMPONENTS, None)


def only_entry(hass: HomeAssistant):
    [entry] = hass.config_entries.async_entries("donetick")
    return entry


def add_user(hass: HomeAssistant, name: str, username: str, **kwargs) -> MockUser:
    """A user who logs in with `username` through the `homeassistant` provider."""
    user = MockUser(name=name, **kwargs).add_to_hass(hass)
    user.credentials.append(
        Credentials(
            auth_provider_type="homeassistant",
            auth_provider_id=None,
            data={"username": username},
        )
    )
    return user


async def test_creates_the_entry_when_there_is_none(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    with patch(
        "homeassistant.config_entries.ConfigEntries.async_setup",
        AsyncMock(return_value=True),
    ):
        await setup_bridge({"donetick": YAML})

    entry = only_entry(hass)
    assert entry.title == "Donetick"
    assert dict(entry.data) == DATA
    assert dict(entry.options) == {}
    assert (entry.version, entry.minor_version) == (1, 1)
    assert entry.source == SOURCE_IMPORT
    assert report(hass, "donetick") is None


async def test_updates_a_ui_entry_in_place(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    existing = MockConfigEntry(**UI_ENTRY)
    existing.add_to_hass(hass)

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await setup_bridge({"donetick": YAML})

    entry = only_entry(hass)
    # The same id, so every entity's unique id still matches.
    assert entry.entry_id == existing.entry_id
    assert dict(entry.data) == DATA
    # Not set up: it reads the new data when it is.
    reload.assert_not_called()


async def test_a_loaded_entry_is_left_to_its_update_listener(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    MockConfigEntry(**UI_ENTRY, state=ConfigEntryState.LOADED).add_to_hass(hass)

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await setup_bridge({"donetick": YAML})

    assert dict(only_entry(hass).data) == DATA
    reload.assert_not_called()


@pytest.mark.parametrize(
    "state", [ConfigEntryState.SETUP_IN_PROGRESS, ConfigEntryState.SETUP_ERROR]
)
async def test_reloads_an_entry_without_its_listener(
    hass: HomeAssistant, setup_bridge: SetupBridge, state: ConfigEntryState
) -> None:
    existing = MockConfigEntry(**UI_ENTRY, state=state)
    existing.add_to_hass(hass)

    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await setup_bridge({"donetick": YAML})

    reload.assert_called_once_with(existing.entry_id)


async def test_in_sync_touches_nothing(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    existing = MockConfigEntry(
        domain="donetick", version=1, minor_version=1, title="Donetick", data=DATA
    )
    existing.add_to_hass(hass)
    modified_at = existing.modified_at

    await setup_bridge({"donetick": YAML})

    assert only_entry(hass).modified_at == modified_at
    assert report(hass, "donetick") is None


async def test_unknown_settings_are_reported_not_deleted(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    MockConfigEntry(**UI_ENTRY, options={"create_unified_list": False}).add_to_hass(
        hass
    )

    await setup_bridge({"donetick": YAML})

    assert dict(only_entry(hass).options) == {"create_unified_list": False}
    reason = report(hass, "donetick").translation_placeholders["reason"]
    assert "options.create_unified_list" in reason


async def test_an_entry_at_another_version_is_reported(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    MockConfigEntry(**{**UI_ENTRY, "version": 2}).add_to_hass(hass)

    await setup_bridge({"donetick": YAML})

    assert only_entry(hass).data["token"] == "old"
    assert "version 2.1" in report(hass, "donetick").translation_placeholders["reason"]


async def test_several_entries_are_reported(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    MockConfigEntry(**UI_ENTRY).add_to_hass(hass)
    MockConfigEntry(**UI_ENTRY).add_to_hass(hass)

    await setup_bridge({"donetick": YAML})

    entries = hass.config_entries.async_entries("donetick")
    assert [entry.data["token"] for entry in entries] == ["old", "old"]
    assert "2 Donetick" in report(hass, "donetick").translation_placeholders["reason"]


async def test_report_never_shows_the_token(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    MockConfigEntry(**UI_ENTRY).add_to_hass(hass)

    await setup_bridge({"donetick": {**YAML, "report_only": True}})

    assert only_entry(hass).data["token"] == "old"
    changes = report(hass, "donetick").translation_placeholders["changes"]
    assert "token: changed (<redacted>)" in changes
    assert "hunter2" not in changes


# --- the user mapping ----------------------------------------------------------

MAPPED = {
    **YAML,
    "map_completion_user": True,
    "user_mapping": {"nick": 1, "britta": 3},
}


async def test_usernames_are_written_as_user_ids(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    nick = add_user(hass, "Nick", "nick")
    britta = add_user(hass, "Britta", "britta")
    MockConfigEntry(**UI_ENTRY).add_to_hass(hass)

    await setup_bridge({"donetick": MAPPED})

    data = only_entry(hass).data
    assert data["user_mapping"] == {nick.id: 1, britta.id: 3}
    assert data["map_completion_user"] is True
    assert report(hass, "donetick") is None


async def test_a_username_that_isnt_one_person_is_reported(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    add_user(hass, "Nick", "nick", is_active=False)
    MockConfigEntry(**UI_ENTRY).add_to_hass(hass)

    await setup_bridge({"donetick": MAPPED})

    assert "user_mapping" not in only_entry(hass).data
    reason = report(hass, "donetick").translation_placeholders["reason"]
    assert "no HA user logs in as britta" in reason
    assert "nick is a deactivated or system user" in reason


async def test_export_names_users_and_redacts_the_token(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    nick = add_user(hass, "Nick", "nick")
    britta = add_user(hass, "Britta", "britta")
    data = {
        **DATA,
        "map_completion_user": True,
        "user_mapping": {nick.id: 1, britta.id: 3},
    }
    MockConfigEntry(**{**UI_ENTRY, "data": data}).add_to_hass(hass)
    await setup_bridge({})

    exported = await hass.services.async_call(
        "config_bridge", "export", blocking=True, return_response=True
    )

    assert exported["donetick"] == {**MAPPED, "token": "<redacted>"}


# --- the flows' own shapes -----------------------------------------------------


def _client(**methods) -> MagicMock:
    """A stand-in for Donetick's API client class, with `methods` on its instances."""
    client = MagicMock()
    for name, result in methods.items():
        setattr(client.return_value, name, AsyncMock(return_value=result))
    return client


async def _entry_from_the_flow(hass: HomeAssistant):
    """What Donetick's own config flow stores, its options left as offered."""
    # Donetick depends on the frontend, which isn't installed here.
    hass.config.components.add("frontend")
    with (
        patch(
            "custom_components.donetick.config_flow.DonetickApiClient",
            _client(async_get_tasks=[]),
        ),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_setup",
            AsyncMock(return_value=True),
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            "donetick", context={"source": "user"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], YAML)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"refresh_interval": {"hours": 0, "minutes": 1, "seconds": 0}},
        )
    assert result["type"] == "create_entry", result
    return only_entry(hass)


async def _options_flow(hass: HomeAssistant, step: str, user_input: dict) -> None:
    """Submit one of Donetick's options dialogs, with its members patched in."""
    members = [
        SimpleNamespace(
            user_id=1, username="nick", display_name="Nick", is_active=True
        ),
        SimpleNamespace(
            user_id=3, username="britta", display_name="Britta", is_active=True
        ),
    ]
    entry = only_entry(hass)
    with (
        patch(
            "custom_components.donetick.config_flow.DonetickApiClient",
            _client(async_get_circle_members=members),
        ),
        patch.object(hass.config_entries, "async_reload", AsyncMock()),
    ):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": step}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input
        )
        await hass.async_block_till_done()
    assert result["type"] == "create_entry", result


async def test_rendering_is_what_the_config_flow_stores(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    flow_entry = await _entry_from_the_flow(hass)
    # The flow leaves the mapping keys out until the mapping dialog is used.
    hass.config_entries.async_update_entry(
        flow_entry,
        data={
            **flow_entry.data,
            "map_completion_user": False,
            "unmapped_user": "existing",
            "user_mapping": {},
            "user_mapping_initialized": True,
        },
    )
    modified_at = flow_entry.modified_at

    await setup_bridge({"donetick": {**YAML, "refresh_interval": 60}})

    # In sync: the bridge found nothing to change.
    assert only_entry(hass).modified_at == modified_at
    assert report(hass, "donetick") is None


async def test_rendering_is_what_the_options_dialogs_store(
    hass: HomeAssistant, setup_bridge: SetupBridge
) -> None:
    nick = add_user(hass, "Nick", "nick")
    britta = add_user(hass, "Britta", "britta")
    await _entry_from_the_flow(hass)
    await _options_flow(
        hass,
        "settings",
        {
            "show_due_in": 7,
            "show_no_due_date": True,
            "create_unified_list": True,
            "create_project_lists": False,
            "create_assignee_lists": False,
            "refresh_interval": {"hours": 0, "minutes": 1, "seconds": 0},
        },
    )
    await _options_flow(
        hass,
        "user_mapping",
        {
            "apply_username_matches": True,
            "map_completion_user": True,
            "unmapped_user": "existing",
            "HA user: Nick": "1",
            "HA user: Britta": "3",
        },
    )
    entry = only_entry(hass)
    assert entry.data["user_mapping"] == {nick.id: 1, britta.id: 3}
    modified_at = entry.modified_at

    await setup_bridge({"donetick": {**MAPPED, "refresh_interval": 60}})

    assert only_entry(hass).modified_at == modified_at
    assert report(hass, "donetick") is None
