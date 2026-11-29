"""Donetick: the YAML's schema, and the config entry it renders to.

Every setting lives in the entry's `data`. Donetick's options dialogs write
`data` too, and leave `options` empty. The rendering is the shape its config
and options flows store, so opening either options dialog and pressing
submit changes nothing.

`user_mapping` is keyed by Home Assistant username in the YAML and by Home
Assistant user id in the entry. User ids are random per install, so the YAML
names users the way they log in, and the Kind looks the ids up at boot
(`resolve_user_mapping`).

Written against config entry version 1.1. The Kind refuses to write to any
other version.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any, Final

import probatio

from ...lib.diff import REDACTED
from ...lib.validators import http_url, string

# --- the YAML ----------------------------------------------------------------

UNMAPPED_USER: Final = ("existing", "require_mapping")


def normalise_username(value: str) -> str:
    """As Home Assistant's `homeassistant` auth provider stores usernames, and as
    Donetick compares them (`username_mappings`)."""
    return value.strip().casefold()


def _donetick_user_id(value: Any) -> int:
    """Donetick ignores a mapping that isn't a positive int, `True` included."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise probatio.Invalid("expected a Donetick user id: a positive integer")
    return value


def _user_mapping(value: Any) -> dict[str, int]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise probatio.Invalid("expected a mapping of HA username to Donetick user id")
    mapping: dict[str, int] = {}
    for key, member in value.items():
        try:
            username = normalise_username(string(key))
            if username in mapping:
                raise probatio.Invalid(f"{username} is listed twice")
            mapping[username] = _donetick_user_id(member)
        except probatio.Invalid as err:
            raise probatio.Invalid(err.msg, path=[key]) from err
    return mapping


def _mapping_settings_go_together(conf: dict[str, Any]) -> dict[str, Any]:
    """`unmapped_user` only matters to attribution, and attribution needs a mapping.

    Donetick reads `unmapped_user` only once `map_completion_user` is on, and
    with no mapping every completion would fall through to it.
    """
    if conf.get("map_completion_user", DEFAULT_MAP_COMPLETION_USER):
        if not conf.get("user_mapping"):
            raise probatio.Invalid("map_completion_user needs a user_mapping")
    elif "unmapped_user" in conf:
        raise probatio.Invalid(
            "unmapped_user only applies with map_completion_user: true",
            path=["unmapped_user"],
        )
    return conf


SCHEMA: Final = probatio.All(
    probatio.Schema(
        {
            probatio.Required("url"): http_url,
            probatio.Required("token"): string,
            # Days ahead; 0 shows every task, however far off.
            probatio.Optional("show_due_in"): probatio.All(
                probatio.Coerce(int), probatio.Range(min=0)
            ),
            probatio.Optional("show_no_due_date"): probatio.Boolean(),
            probatio.Optional("create_unified_list"): probatio.Boolean(),
            probatio.Optional("create_project_lists"): probatio.Boolean(),
            probatio.Optional("create_assignee_lists"): probatio.Boolean(),
            # Seconds.
            probatio.Optional("refresh_interval"): probatio.All(
                probatio.Coerce(int), probatio.Range(min=1)
            ),
            probatio.Optional("map_completion_user"): probatio.Boolean(),
            probatio.Optional("user_mapping"): _user_mapping,
            probatio.Optional("unmapped_user"): probatio.In(UNMAPPED_USER),
        }
    ),
    _mapping_settings_go_together,
)

# --- the entry ---------------------------------------------------------------

ENTRY_VERSION: Final = (1, 1)

TITLE: Final = "Donetick"
"""What the config flow names the entry."""

# Donetick's own defaults. The first five are what its config flow's
# `async_step_options` and options flow's `async_step_settings` offer, and
# what it reads when the key is absent; the refresh interval is its
# `const.DEFAULT_REFRESH_INTERVAL`.
DEFAULT_SHOW_DUE_IN: Final = 7
DEFAULT_SHOW_NO_DUE_DATE: Final = True
DEFAULT_CREATE_UNIFIED_LIST: Final = True
DEFAULT_CREATE_PROJECT_LISTS: Final = False
DEFAULT_CREATE_ASSIGNEE_LISTS: Final = False
DEFAULT_REFRESH_INTERVAL: Final = 900
# The options flow's `async_step_user_mapping` form, and what
# `user_mapping.completion_user` reads in their absence.
DEFAULT_MAP_COMPLETION_USER: Final = False
DEFAULT_UNMAPPED_USER: Final = "existing"

DATA_KEYS: Final = frozenset(
    (
        "url",
        "token",
        "show_due_in",
        "show_no_due_date",
        "create_unified_list",
        "create_project_lists",
        "create_assignee_lists",
        "refresh_interval",
        "map_completion_user",
        "unmapped_user",
        "user_mapping",
        "user_mapping_initialized",
    )
)

SECRET_KEYS: Final = frozenset(("token",))


@dataclass(frozen=True, slots=True)
class RenderedEntry:
    title: str
    data: dict[str, Any]


@dataclass(frozen=True, slots=True)
class HaUser:
    """A Home Assistant user, as far as the mapping is concerned."""

    user_id: str
    usernames: frozenset[str]
    """The usernames it logs in with through the `homeassistant` provider."""
    is_active: bool
    system_generated: bool


def resolve_user_mapping(
    user_mapping: Mapping[str, int], users: Collection[HaUser]
) -> tuple[dict[str, int], list[str]]:
    """The YAML's mapping by HA user id, and the usernames that can't be resolved.

    A username resolves to the one active person (not a system user) who logs
    in with it, the users Donetick's mapping dialog offers.
    """
    resolved: dict[str, int] = {}
    named: dict[str, str] = {}
    problems: list[str] = []
    for username, member in sorted(user_mapping.items()):
        matches = [
            user
            for user in users
            if username in {normalise_username(name) for name in user.usernames}
        ]
        people = [
            user for user in matches if user.is_active and not user.system_generated
        ]
        if len(people) == 1:
            user_id = people[0].user_id
            if user_id in named:
                problems.append(f"{named[user_id]} and {username} are the same HA user")
            else:
                named[user_id] = username
                resolved[user_id] = member
        elif people:
            problems.append(f"{len(people)} HA users log in as {username}")
        elif matches:
            problems.append(f"{username} is a deactivated or system user")
        else:
            problems.append(f"no HA user logs in as {username}")
    return resolved, problems


def render_donetick(
    conf: Mapping[str, Any], user_mapping: dict[str, int]
) -> RenderedEntry:
    """The entry the YAML describes.

    `conf` is the validated YAML section, and `user_mapping` its mapping
    resolved to HA user ids.
    """
    data: dict[str, Any] = {
        "url": conf["url"],
        "token": conf["token"],
        "show_due_in": conf.get("show_due_in", DEFAULT_SHOW_DUE_IN),
        "show_no_due_date": conf.get("show_no_due_date", DEFAULT_SHOW_NO_DUE_DATE),
        "create_unified_list": conf.get(
            "create_unified_list", DEFAULT_CREATE_UNIFIED_LIST
        ),
        "create_project_lists": conf.get(
            "create_project_lists", DEFAULT_CREATE_PROJECT_LISTS
        ),
        "create_assignee_lists": conf.get(
            "create_assignee_lists", DEFAULT_CREATE_ASSIGNEE_LISTS
        ),
        # The flows store `timedelta.total_seconds()`, a float.
        "refresh_interval": float(
            conf.get("refresh_interval", DEFAULT_REFRESH_INTERVAL)
        ),
        # The mapping dialog always writes all three, and marks the mapping
        # confirmed, so it opens on these rather than on username guesses.
        "map_completion_user": conf.get(
            "map_completion_user", DEFAULT_MAP_COMPLETION_USER
        ),
        "unmapped_user": conf.get("unmapped_user", DEFAULT_UNMAPPED_USER),
        "user_mapping": dict(user_mapping),
        "user_mapping_initialized": True,
    }
    return RenderedEntry(title=TITLE, data=data)


def unknown_keys(data: Mapping[str, Any], options: Mapping[str, Any]) -> list[str]:
    """Keys in a live entry this rendering doesn't know about.

    The bridge replaces the whole entry, so an unknown key would be deleted.
    Donetick stores no options; any there are unknown, and its todo platform
    would read some of them ahead of `data`.
    """
    return sorted(
        [f"data.{key}" for key in data if key not in DATA_KEYS]
        + [f"options.{key}" for key in options]
    )


def export_donetick(
    data: Mapping[str, Any], users: Collection[HaUser]
) -> dict[str, Any]:
    """A live entry as bridge YAML: defaults left out, secrets redacted.

    A mapped user id is exported as its username when the user has exactly
    one. One that doesn't (deleted, or not a `homeassistant` login) is
    exported as the id, which the bridge then reports rather than guesses at.
    """
    defaults: dict[str, Any] = {
        "show_due_in": DEFAULT_SHOW_DUE_IN,
        "show_no_due_date": DEFAULT_SHOW_NO_DUE_DATE,
        "create_unified_list": DEFAULT_CREATE_UNIFIED_LIST,
        "create_project_lists": DEFAULT_CREATE_PROJECT_LISTS,
        "create_assignee_lists": DEFAULT_CREATE_ASSIGNEE_LISTS,
        "refresh_interval": DEFAULT_REFRESH_INTERVAL,
        "map_completion_user": DEFAULT_MAP_COMPLETION_USER,
        "unmapped_user": DEFAULT_UNMAPPED_USER,
    }
    exported: dict[str, Any] = {}
    for key, value in data.items():
        if key == "user_mapping_initialized" or (
            key in defaults and defaults[key] == value
        ):
            continue
        if key == "refresh_interval" and float(value).is_integer():
            value = int(value)
        exported[key] = REDACTED if key in SECRET_KEYS else value
    if not exported.get("map_completion_user"):
        # The YAML refuses it there: Donetick doesn't read it.
        exported.pop("unmapped_user", None)
    if mapping := exported.pop("user_mapping", None):
        usernames = {
            user.user_id: next(iter(user.usernames))
            for user in users
            if len(user.usernames) == 1
        }
        exported["user_mapping"] = dict(
            sorted(
                (usernames.get(user_id, user_id), member)
                for user_id, member in mapping.items()
            )
        )
    return dict(sorted(exported.items()))
