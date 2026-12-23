"""Offline Kalshi real-time orderbook replay, one ordered consumer per sid.

https://docs.kalshi.com/websockets/orderbook-updates
The caller supplies a frozen issue cutoff, ticker-to-market-ID map and actual
receipt times. No networking or quote certification. Start a fresh instance
on reconnect or maintenance. Conflated streams are unsupported.
"""
from __future__ import annotations

import json
from hashlib import sha256
import math
from threading import RLock
import re
from dataclasses import dataclass, field
from statistics import fmean


@dataclass(frozen=True, slots=True)
class MicrostructureSignal:
    status: str
    resync_required: bool = True
    toxicity_veto: bool = True
    market_ticker: str | None = None
    seq: int | None = None
    observed_ms: int | None = None
    mid_yes: float | None = None
    spread_yes: float | None = None
    level_flow: tuple[float, ...] = ()
    mlofi: float | None = None
    quote_impact: float | None = None
    action_authority: bool = field(default=False, init=False)
    official_units: int = field(default=0, init=False)
    authenticated: bool = field(default=False, init=False)


def _uint(value, minimum=1):
    if type(value) is not int or not minimum <= value < 2**63:
        raise ValueError("invalid integer")
    return value


def _fixed(value, places):
    """Parse exact decimal strings to integer ticks or hundredths of a contract."""
    if not isinstance(value, str) or not re.fullmatch(
        rf"-?[0-9]{{1,16}}(?:\.[0-9]{{1,{places}}})?", value
    ):
        raise ValueError("invalid fixed point")
    whole, _, frac = value.lstrip("-").partition(".")
    return int(whole + frac.ljust(places, "0")) * (-1 if value.startswith("-") else 1)


def _price(value):
    ticks = _fixed(value, 4)
    if not 0 < ticks < 10000:
        raise ValueError("price outside unit interval")
    return ticks


def _side(rows):
    if not isinstance(rows, list):
        raise ValueError("expected price levels")
    book = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError("invalid level")
        p, q = _price(row[0]), _fixed(row[1], 2)
        if q <= 0 or p in book:
            raise ValueError("invalid quantity or duplicate")
        book[p] = q
    return book


def _flow(old, new, i):
    # Both native sides are descending bids. Missing depth is zero.
    p0, q0 = old[i] if i < len(old) else (0, 0)
    p1, q1 = new[i] if i < len(new) else (0, 0)
    return q1 if p1 > p0 else -q0 if p1 < p0 else q1 - q0


def _impact(history):
    """Concurrent quote change per normalized imbalance, never signed trade impact."""
    if len(history) < 5:
        return None
    x, y = zip(*history)
    mx, my = fmean(x), fmean(y)
    ss = sum((v - mx)**2 for v in x)
    if ss <= 1e-12:
        return None
    return sum((a - mx) * (b - my) for a, b in history) / ss


@dataclass(frozen=True, slots=True)
class _State:
    yes: dict[int, int]
    no: dict[int, int]
    snapshot_clock: int
    history: tuple = ()

    def top(self, levels):
        return tuple(sorted(side.items(), reverse=True)[:levels] for side in (self.yes, self.no))

    def mid_spread(self):
        bid, ask = max(self.yes), 10000 - max(self.no)
        if bid >= ask:
            raise ValueError("locked or crossed")
        return (bid + ask) / 20000, (ask - bid) / 10000


class KalshiOrderBookShadow:
    """Sequences span tickers. A lost frame invalidates the entire subscription."""

    def __init__(self, sid, markets, *, issued_ms, levels=5, window=20,
                 impact_threshold=0.0025, update_interval_ms=0):
        self._sid = _uint(sid)
        self._lock = RLock()
        self._issued = _uint(issued_ms)
        self._levels = _uint(levels)
        self._window = _uint(window, 5)
        if (not isinstance(markets, dict) or not markets
                or any(not isinstance(s, str) or not s.strip() for s in (*markets, *markets.values()))
                or len(set(markets.values())) != len(markets)):
            raise ValueError("require unique ticker and market ID bindings")
        if (_uint(update_interval_ms, 0) != 0 or levels > 9999
                or type(impact_threshold) not in (int, float)
                or not math.isfinite(impact_threshold) or impact_threshold <= 0):
            raise ValueError("unsupported mode or configuration")
        self._markets = dict(markets)
        self._threshold = impact_threshold
        self._books: dict[str, _State] = {}
        self._clock: dict[str, int] = {}
        self._seq = None
        self._observed = 0
        self._sent = 0
        self._sealed = 0

    @property
    def resync_required(self):
        return len(self._books) != len(self._markets)

    def _halt(self, reason):
        self._books.clear()
        return MicrostructureSignal(reason)

    def replay_receipt(self, payload, *, schema, digest, observed_ms, sealed_ms, max_age_ms):
        """Replay one archived WS envelope only after its complete write.

        Do not mix this interface with apply on the same subscription. The seal
        and digest check local consistency only. Neither authenticates the source.
        """
        def unique(items):
            obj = dict(items)
            if len(obj) != len(items):
                raise ValueError("duplicate JSON key")
            return obj

        def invalid(value):
            raise ValueError("nonfinite JSON token")

        with self._lock:
            try:
                sealed = _uint(sealed_ms)
                if sealed < self._sealed:
                    return self._halt("SEAL_REGRESSION")
                self._sealed = sealed
                if sealed >= self._issued or _uint(observed_ms) > sealed:
                    return self._halt("SEAL_CUTOFF")
                if (schema != "kalshi.ws.v2.unbatched" or type(payload) is not bytes
                        or sha256(payload).hexdigest() != digest):
                    return self._halt("INVALID_RECEIPT")
                frame = json.loads(payload.decode("utf-8"), object_pairs_hook=unique,
                                   parse_constant=invalid)
                sent = _uint(frame["sending_ts_ms"])
                event = (_uint(frame["msg"]["ts_ms"])
                         if frame["type"] == "orderbook_delta" else sent)
                if self._issued - event > _uint(max_age_ms):
                    return self._halt("STALE_RECEIPT")
                return self._apply(frame, observed_ms)
            except (KeyError, TypeError, ValueError, RecursionError):
                return self._halt("INVALID_RECEIPT")

    def apply(self, frame, *, observed_ms):
        """Consume a decoded envelope. Invalid data emits no stale or synthetic price."""
        with self._lock:
            try:
                return self._apply(frame, observed_ms)
            except (KeyError, TypeError, ValueError):
                return self._halt("INVALID_FRAME")

    def _apply(self, frame, observed):
        # The receive watermark advances even on rejected frames. Once the
        # issue wall is reached, a backdated snapshot cannot reopen this replay.
        if _uint(observed) < self._observed:
            return self._halt("RECEIPT_REGRESSION")
        self._observed = observed
        if max(observed, self._sealed) >= self._issued:
            return self._halt("ISSUE_CUTOFF")
        if not isinstance(frame, dict) or _uint(frame["sid"]) != self._sid:
            return self._halt("WRONG_SUBSCRIPTION")
        seq = _uint(frame["seq"])
        prev = self._seq
        if prev is not None and seq <= prev:
            return self._halt("DELAYED_OR_DUPLICATE")
        self._seq = seq  # Never accept a delayed snapshot below a rejected frame.
        sent = _uint(frame["sending_ts_ms"])
        if not self._sent <= sent <= observed:
            return self._halt("INVALID_CLOCK")
        self._sent = sent
        msg = frame["msg"]
        if not isinstance(msg, dict):
            return self._halt("INVALID_PAYLOAD")
        ticker = msg["market_ticker"]
        if ticker not in self._markets or msg["market_id"] != self._markets[ticker]:
            return self._halt("WRONG_MARKET")
        clock = _uint(msg["clock"], 0)
        if clock < self._clock.get(ticker, 0):
            return self._halt("CLOCK_REGRESSION")
        self._clock[ticker] = clock
        if prev is not None and seq != prev + 1:
            return self._halt("SEQUENCE_GAP")

        old = self._books.get(ticker)
        snapshot = frame["type"] == "orderbook_snapshot"
        if snapshot:
            yes = _side(msg["yes_dollars_fp"])
            no = _side(msg["no_dollars_fp"])
            candidate = _State(yes, no, clock)
        elif frame["type"] == "orderbook_delta":
            if old is None:
                return MicrostructureSignal("WAIT_SNAPSHOT")
            if clock <= old.snapshot_clock or _uint(msg["ts_ms"]) > sent:
                return self._halt("INVALID_DELTA_TIME")
            side = msg["side"]
            if side not in ("yes", "no"):
                return self._halt("INVALID_SIDE")
            p, delta = _price(msg["price_dollars"]), _fixed(msg["delta_fp"], 2)
            yes, no = old.yes.copy(), old.no.copy()
            book = yes if side == "yes" else no
            quantity = book.get(p, 0) + delta
            if not delta or quantity < 0 or quantity >= 10**18:
                return self._halt("INVALID_QUANTITY")
            if quantity:
                book[p] = quantity
            else:
                del book[p]
            candidate = _State(yes, no, old.snapshot_clock)
        else:
            return self._halt("INVALID_TYPE")

        if not yes or not no:
            # A terminal empty snapshot also discards the old book. Never impute 0.5.
            self._books.pop(ticker, None)
            return MicrostructureSignal("NO_TWO_SIDED_BOOK")
        mid, spread = candidate.mid_spread()
        flow, imbalance = (), None
        if not snapshot and not self.resync_required:
            before, after = old.top(self._levels), candidate.top(self._levels)
            flow = tuple(
                (_flow(before[0], after[0], i) - _flow(before[1], after[1], i)) / 100
                for i in range(self._levels)
            )
            depth = fmean(q / 100 for side in after for _, q in side)
            imbalance = sum(f / rank for rank, f in enumerate(flow, 1)) / depth
            history = old.history + ((imbalance, mid - old.mid_spread()[0]),)
            candidate = _State(yes, no, old.snapshot_clock, history[-self._window:])
        self._books[ticker] = candidate
        if self.resync_required:
            return MicrostructureSignal("WAIT_ALL_SNAPSHOTS")
        impact = _impact(candidate.history)
        return MicrostructureSignal(
            status="SNAPSHOT" if snapshot else "DIAGNOSTIC",
            resync_required=False,
            toxicity_veto=impact is None or abs(impact) >= self._threshold,
            market_ticker=ticker, seq=seq, observed_ms=observed,
            mid_yes=mid, spread_yes=spread, level_flow=flow,
            mlofi=imbalance, quote_impact=impact,
        )
