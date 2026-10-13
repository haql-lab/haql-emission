"""Emissions MRV packager.

Deterministic, offline checks on activity, flare, vent and monitoring exports
before they are assembled into an emissions pack and an allowance position.

The same pattern as the other haql tools: read-only, no AI, no network; every
finding cites the exact source row and the input SHA-256. An operator keeps the
inventory they already filed and asks it whether the arithmetic holds.
"""

from ._version import RULESET_VERSION, __version__

__all__ = ["__version__", "RULESET_VERSION"]
