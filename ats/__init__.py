"""Earn-or-die ATS agent evaluation framework.

An adaptive model-selection research system: agents submit immutable,
hash-sealed claims that bind agent identity, exact model version, forecast
distribution, market contract and timestamped price. Wagering authority is
OFF for every artifact in this package; all records are research_only and
carry no action authority. Nothing here places, routes or sizes a wager.
"""

MODULE_ID = "ats"

__all__ = ["MODULE_ID", "identity", "quotes"]
