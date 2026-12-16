"""Audit immutable side observations. No I/O, forecasting or grading.

Call dedupe(iterable_of_Capture) over the whole history, including earlier
publications. IDs identify individual observations, not batches. Namespace
IDs upstream and use stable event and player IDs. Include period and settlement
rules in market. Normalize opposite spreads to one team's perspective *before*
calling, retaining each quoted side. None for player means a fixture market.
None for line means line-free or unresolved, never infer a playable quote
from its presence. Use payload for additional immutable content (e.g. a
canonical forecast digest), excluding receipt-specific metadata.

at is observation time (publication time for published records), never
ingestion time. Phase and publication are supplied by the caller. First and
later partition published pregame observations only. Group by underlying
or fixture for sample sizes, never sum sides, quotes, lines or phases.
"""
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional


@dataclass(frozen=True)
class Capture:
    id: str
    event: str
    market: str
    side: str
    at: str
    book: str
    line: Optional[Decimal] = None
    player: Optional[str] = None
    phase: str = 'pregame'
    published: bool = False
    price: Optional[Decimal] = None
    payload: str = ''

    @property
    def underlying(self):
        return (self.event, self.player, self.market)

    @property
    def contract(self):
        return (*self.underlying, self.line)

    @property
    def quote(self):
        return (*self.contract, self.book, self.side)

    @property
    def snapshot(self):
        return (*self.quote, self.phase, self.at, self.published)


def _number(value):
    if value is None or value == '':
        return None
    result = Decimal(str(value).replace('−', '-'))
    if not result.is_finite():
        raise ValueError('nonfinite line or price')
    return result


def _normalize(c):
    for field in (c.id, c.event, c.market, c.side, c.book, *(() if c.player is None else (c.player,))):
        if not isinstance(field, str) or not field.strip() or field != field.strip():
            raise ValueError('expected nonempty canonical string identifiers')
    if c.phase not in ('pregame', 'live') or type(c.published) is not bool:
        raise ValueError('invalid phase or publication flag')
    when = datetime.fromisoformat(c.at.replace('Z', '+00:00'))
    if when.utcoffset() is None:
        raise ValueError('missing time zone')
    return replace(c, at=when.astimezone(timezone.utc).isoformat(),
                   price=_number(c.price), line=_number(c.line))


@dataclass(frozen=True)
class Report:
    unique: tuple
    conflicts: tuple
    first: tuple
    later: tuple
    live: tuple
    retries: int

    @property
    def counts(self):
        return dict(rows=len(self.unique) + self.retries + len(self.conflicts),
                    retries=self.retries, conflicts=len(self.conflicts),
                    unique=len(self.unique), fixtures=len({c.event for c in self.unique}),
                    underlying=len({c.underlying for c in self.unique}),
                    lines=len({c.contract for c in self.unique}),
                    first=len(self.first), later=len(self.later), live=len(self.live))


def dedupe(captures):
    """Quarantine every row sharing a conflicting ID or ambiguous snapshot.

    Exact retries (even under new IDs) collapse. Conflicts count input rows
    including retries in quarantined groups. Output is in UTC time, ID order.
    """
    rows = sorted(map(_normalize, captures), key=lambda c: (c.at, c.id))
    ids, slots = defaultdict(set), defaultdict(set)
    for c in rows:
        ids[c.id].add(c)
        slots[c.snapshot].add((c.price, c.payload))
    bad = {c.snapshot for c in rows if len(ids[c.id]) > 1 or len(slots[c.snapshot]) > 1}
    unique, conflicts, first, later, live = [], [], [], [], []
    seen, published = set(), set()
    for c in rows:
        if c.snapshot in bad:
            conflicts.append(c)
            # A later quote cannot inherit first-publication status after a conflict.
            if c.phase == 'pregame' and c.published:
                published.add(c.quote)
        elif c.snapshot not in seen:
            seen.add(c.snapshot)
            unique.append(c)
            if c.phase == 'live':
                live.append(c)
            elif c.published:
                (later if c.quote in published else first).append(c)
                published.add(c.quote)
    return Report(tuple(unique), tuple(conflicts), tuple(first), tuple(later),
                  tuple(live), len(rows) - len(conflicts) - len(unique))
