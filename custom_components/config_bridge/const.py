"""Constants shared by the engine and the object types."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "config_bridge"

CONF_REPORT_ONLY: Final = "report_only"
"""Per object type: plan and report, but never write.

The same state an object type falls into on its own when its Kind finds
Home Assistant isn't what it was written against.
"""

ISSUE_REPORT: Final = "report"
"""Translation key for an object type that was not applied. One issue each."""

ISSUE_UNMET: Final = "unmet"
"""Translation key for an object type applied except for some of its items. It
takes the place of the object type's `ISSUE_REPORT` issue, under the same id."""

SERVICE_EXPORT: Final = "export"
