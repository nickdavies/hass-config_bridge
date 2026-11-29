"""Donetick's model: the YAML's schema, and the config entry it renders to."""

from __future__ import annotations

import probatio
import pytest

from custom_components.config_bridge.lib.diff import REDACTED
from custom_components.config_bridge.object_types.donetick.model import (
    SCHEMA,
    HaUser,
    export_donetick,
    render_donetick,
    resolve_user_mapping,
    unknown_keys,
)

URL = "http://donetick.productivity.svc.cluster.local:2021"
MINIMAL = {"url": URL, "token": "hunter2"}

NICK = HaUser("a1b2", frozenset({"nick"}), is_active=True, system_generated=False)
BRITTA = HaUser("c3d4", frozenset({"britta"}), is_active=True, system_generated=False)
USERS = [NICK, BRITTA]

# What Donetick's config flow stores when its options step is submitted as
# offered.
UI_DATA = {
    "url": URL,
    "token": "hunter2",
    "show_due_in": 7,
    "show_no_due_date": True,
    "create_unified_list": True,
    "create_project_lists": False,
    "create_assignee_lists": False,
    "refresh_interval": 900.0,
}


def test_minimal_renders_the_flows_defaults() -> None:
    entry = render_donetick(SCHEMA(MINIMAL), {})
    assert entry.title == "Donetick"
    assert entry.data == {
        **UI_DATA,
        "map_completion_user": False,
        "unmapped_user": "existing",
        "user_mapping": {},
        "user_mapping_initialized": True,
    }


def test_refresh_interval_is_stored_as_the_flows_float() -> None:
    data = render_donetick(SCHEMA({**MINIMAL, "refresh_interval": 60}), {}).data
    assert data["refresh_interval"] == 60.0
    assert isinstance(data["refresh_interval"], float)


def test_mapping_is_rendered_by_user_id() -> None:
    conf = SCHEMA(
        {
            **MINIMAL,
            "map_completion_user": True,
            "user_mapping": {"nick": 1, "britta": 3},
            "unmapped_user": "require_mapping",
        }
    )
    resolved, problems = resolve_user_mapping(conf["user_mapping"], USERS)
    assert problems == []
    data = render_donetick(conf, resolved).data
    assert data["user_mapping"] == {"a1b2": 1, "c3d4": 3}
    assert data["map_completion_user"] is True
    assert data["unmapped_user"] == "require_mapping"


def test_unknown_keys() -> None:
    assert unknown_keys(render_donetick(MINIMAL, {}).data, {}) == []
    assert unknown_keys({**UI_DATA, "timeout": 5}, {"show_due_in": 3}) == [
        "data.timeout",
        "options.show_due_in",
    ]


def test_export_round_trips_to_the_same_entry() -> None:
    conf = {
        **MINIMAL,
        "show_due_in": 14,
        "create_unified_list": False,
        "create_assignee_lists": True,
        "refresh_interval": 60,
        "map_completion_user": True,
        "user_mapping": {"britta": 3, "nick": 1},
        "unmapped_user": "require_mapping",
    }
    resolved, _ = resolve_user_mapping(SCHEMA(conf)["user_mapping"], USERS)
    entry = render_donetick(SCHEMA(conf), resolved)
    exported = export_donetick(entry.data, USERS)
    assert exported == {**conf, "token": REDACTED}
    assert render_donetick(SCHEMA({**exported, "token": "hunter2"}), resolved) == entry


def test_export_of_a_ui_entry_leaves_out_the_defaults() -> None:
    assert export_donetick(UI_DATA, USERS) == {"url": URL, "token": REDACTED}


def test_export_keeps_an_unnameable_user_as_its_id() -> None:
    data = {**UI_DATA, "map_completion_user": True, "user_mapping": {"gone": 2}}
    assert export_donetick(data, USERS)["user_mapping"] == {"gone": 2}


def test_export_drops_unmapped_user_when_attribution_is_off() -> None:
    data = {**UI_DATA, "map_completion_user": False, "unmapped_user": "require_mapping"}
    assert "unmapped_user" not in export_donetick(data, USERS)


# --- resolving usernames -------------------------------------------------------


def test_usernames_resolve_as_home_assistant_normalises_them() -> None:
    mapping = SCHEMA({**MINIMAL, "user_mapping": {" Nick ": 1}})["user_mapping"]
    assert resolve_user_mapping(mapping, USERS) == ({"a1b2": 1}, [])


@pytest.mark.parametrize(
    ("users", "problem"),
    [
        ([], "no HA user logs in as nick"),
        (
            [HaUser("x", frozenset({"nick"}), is_active=False, system_generated=False)],
            "nick is a deactivated or system user",
        ),
        (
            [HaUser("x", frozenset({"nick"}), is_active=True, system_generated=True)],
            "nick is a deactivated or system user",
        ),
        (
            [NICK, HaUser("x", frozenset({"Nick"}), True, False)],
            "2 HA users log in as nick",
        ),
    ],
)
def test_a_username_must_name_one_person(users, problem) -> None:
    assert resolve_user_mapping({"nick": 1}, users) == ({}, [problem])


def test_two_usernames_for_one_user_is_a_problem() -> None:
    both = HaUser("a1b2", frozenset({"nick", "nickd"}), True, False)
    _, problems = resolve_user_mapping({"nick": 1, "nickd": 2}, [both])
    assert problems == ["nick and nickd are the same HA user"]


# --- the YAML ----------------------------------------------------------------


@pytest.mark.parametrize("key", ["url", "token"])
def test_connection_is_required(key) -> None:
    with pytest.raises(probatio.Invalid):
        SCHEMA({k: v for k, v in MINIMAL.items() if k != key})


def test_url_needs_a_scheme() -> None:
    with pytest.raises(probatio.Invalid, match="http"):
        SCHEMA({**MINIMAL, "url": "donetick:2021"})


@pytest.mark.parametrize(
    ("key", "bad"),
    [("show_due_in", -1), ("refresh_interval", 0)],
)
def test_ranges(key, bad) -> None:
    with pytest.raises(probatio.Invalid):
        SCHEMA({**MINIMAL, key: bad})


@pytest.mark.parametrize("bad", [0, -3, True, "3", 1.5])
def test_donetick_user_ids_are_positive_ints(bad) -> None:
    # Donetick skips a mapping that isn't, without saying so.
    with pytest.raises(probatio.Invalid, match="positive integer"):
        SCHEMA({**MINIMAL, "map_completion_user": True, "user_mapping": {"nick": bad}})


def test_a_username_listed_twice_is_refused() -> None:
    with pytest.raises(probatio.Invalid, match="twice"):
        SCHEMA({**MINIMAL, "user_mapping": {"nick": 1, "NICK": 2}})


def test_unmapped_user_needs_attribution_on() -> None:
    with pytest.raises(probatio.Invalid, match="map_completion_user: true"):
        SCHEMA({**MINIMAL, "user_mapping": {"nick": 1}, "unmapped_user": "existing"})


def test_attribution_needs_a_mapping() -> None:
    with pytest.raises(probatio.Invalid, match="needs a user_mapping"):
        SCHEMA({**MINIMAL, "map_completion_user": True})


def test_a_mapping_without_attribution_is_allowed() -> None:
    # Donetick still uses it for completed_by_ha_user and the card editor.
    assert SCHEMA({**MINIMAL, "user_mapping": {"nick": 1}})["user_mapping"] == {
        "nick": 1
    }


def test_unknown_setting_is_a_typo() -> None:
    with pytest.raises(probatio.Invalid):
        SCHEMA({**MINIMAL, "refresh_intervall": 60})
