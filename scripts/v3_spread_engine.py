"""CBB margin challengers; research only. All margins HOME minus AWAY.

A is market-blind nonlinear location. D is a market-relative linear ridge.
D_SPLINE tests the owner's spline-on-disagreement proposal separately.
No fitted model is an approved product or a betting decision.
"""
from __future__ import annotations

import math
import numpy as np
import pandas as pd
from scipy.stats import norm
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import SplineTransformer, StandardScaler

MODEL_IDS = {
    "A": "cbb.v3.a.native_rule_margin_spline.research",
    "D": "cbb.v3.d.market_residual_ridge.research",
    "D_SPLINE": "cbb.v3.d.market_residual_spline.research",
}
FIT_END = pd.Timestamp("2025-01-01", tz="America/Los_Angeles").tz_convert("UTC")
CAL_START = pd.Timestamp("2024-01-01", tz="America/Los_Angeles").tz_convert("UTC")
CLOSE_SCOPE = "PUBLISHER_LABELED_CLOSE_UNTIMED"
ASOF_SCOPE = "VERIFIED_AS_OF_CUTOFF"

def numeric(frame, name):
    x = np.asarray(frame[name], dtype=float)
    if x.ndim != 1 or not np.isfinite(x).all():
        raise ValueError("INVALID_NUMERIC:" + name)
    return x

def utc_column(frame, name):
    values = [pd.Timestamp(v) for v in frame[name]]
    if any(pd.isna(v) or v.tzinfo is None for v in values):
        raise ValueError("UNVERIFIED_CLOCK:" + name)
    return pd.DatetimeIndex(pd.to_datetime(values, utc=True))

def handicap(frame):
    s = numeric(frame, "market_spread")
    if not np.all(np.abs(s * 2 - np.rint(s * 2)) < 1e-9):
        raise ValueError("UNSUPPORTED_HANDICAP")
    return s

def margin_and_residual(incumbent, actual, signed_home_handicap):
    """Correct sign: home + handicap; WSU home by 1 at -7.5 gives -6.5."""
    return incumbent + signed_home_handicap, actual + signed_home_handicap

def settlement_probabilities(mu, signed_home_handicap, sigma):
    """Continuity-corrected normal integer-margin approximation, no final tie.
    Returns unconditional HOME cover, push, HOME non-cover. Research only.
    """
    mu, s, sigma = float(mu), float(signed_home_handicap), float(sigma)
    if not all(map(math.isfinite, (mu, s, sigma))) or sigma <= 0 or abs(2*s-round(2*s))>1e-9:
        raise ValueError("INVALID_MARGIN_LAW")
    t = -s
    zero = norm.cdf((0.5-mu)/sigma) - norm.cdf((-0.5-mu)/sigma)
    win = norm.sf((math.floor(t)+0.5-mu)/sigma)
    loss = norm.cdf((math.ceil(t)-0.5-mu)/sigma)
    push = 0.0
    if float(t).is_integer() and t != 0:
        push = norm.cdf((t+0.5-mu)/sigma) - norm.cdf((t-0.5-mu)/sigma)
    if t < 0:
        win -= zero
    elif t > 0:
        loss -= zero
    p = np.maximum(np.array([win, push, loss], float), 0)
    if not np.isfinite(p).all() or p.sum() <= 0:
        raise ValueError("EMPTY_LEGAL_MARGIN_LAW")
    p /= p.sum()
    return dict(p_home_cover=float(p[0]), p_push=float(p[1]), p_away_cover=float(p[2]))

class V3SpreadEngine:
    def __init__(self, arm="A", spline_degree=3, n_knots=5, alpha=1.0, market_scope=None):
        if arm not in MODEL_IDS or alpha <= 0 or n_knots < 2:
            raise ValueError("INVALID_ARM")
        if arm != "A" and market_scope not in (CLOSE_SCOPE, ASOF_SCOPE):
            raise ValueError("MARKET_SCOPE_REQUIRED")
        if arm == "A" and market_scope is not None:
            raise ValueError("MARKET_BLIND_ARM")
        self.arm, self.market_scope = arm, market_scope
        self.degree, self.n_knots, self.alpha = spline_degree, n_knots, alpha
        self.model_id = MODEL_IDS[arm]

    def _validate_market(self, f):
        if self.arm == "A":
            return
        if not (f["quote_scope"] == self.market_scope).all():
            raise ValueError("MARKET_SCOPE_MISMATCH")
        if not (f["book"] == "DraftKings").all():
            raise ValueError("BOOK_IDENTITY_MISMATCH")
        handicap(f)
        if self.market_scope == ASOF_SCOPE:
            observed = utc_column(f, "quote_observed_utc")
            received = utc_column(f, "quote_received_utc")
            cutoff = utc_column(f, "cutoff_utc")
            start = utc_column(f, "start_utc")
            if not ((observed <= received) & (received <= cutoff) & (cutoff < start)).all():
                raise ValueError("QUOTE_LOOKAHEAD")

    def _xy(self, f, outcome=False):
        self._validate_market(f)
        x = numeric(f, "incumbent_margin")
        s = handicap(f) if self.arm != "A" else np.zeros(len(f))
        y = None
        if outcome:
            a = numeric(f, "actual_margin")
            if not np.all((a == np.rint(a)) & (a != 0)):
                raise ValueError("INVALID_FINAL_MARGIN")
            y = a + s
        return (x+s).reshape(-1,1), y, s

    def _new(self):
        if self.arm == "D":
            # No scaling: coefficient directly represents points/point of disagreement.
            return Ridge(alpha=self.alpha)
        return make_pipeline(
            SplineTransformer(degree=self.degree, n_knots=self.n_knots,
                              include_bias=False, extrapolation="constant"),
            StandardScaler(), Ridge(alpha=self.alpha),
        )

    def fit(self, df_train):
        f = df_train.copy()
        if f.empty or f["event_id"].duplicated().any():
            raise ValueError("EMPTY_OR_DUPLICATE_TRAINING")
        start = utc_column(f, "start_utc")
        available = utc_column(f, "result_available_proxy_utc")
        if not ((start < available) & (available < FIT_END)).all():
            raise ValueError("TRAINING_LABEL_LOOKAHEAD")
        years = start.tz_convert("America/Los_Angeles").year
        if not np.isin(years, [2023, 2024]).all():
            raise ValueError("TRAINING_WINDOW_MISMATCH")
        x, y, s = self._xy(f, outcome=True)
        inner = (years == 2023) & (available < CAL_START)
        cal = years == 2024
        if inner.sum() < 10 or cal.sum() < 10 or len(np.unique(x[inner])) < self.n_knots:
            raise ValueError("INSUFFICIENT_CHRONOLOGICAL_CALIBRATION")
        early = self._new().fit(x[inner], y[inner])
        errors = y[cal] - early.predict(x[cal])
        self.sigma = float(np.std(errors, ddof=1))
        if not math.isfinite(self.sigma) or self.sigma <= 0:
            raise ValueError("DEGENERATE_RESIDUAL_SIGMA")
        self.calibration = dict(n=int(cal.sum()), training_n=int(inner.sum()),
                                residual_mean=float(errors.mean()),
                                residual_sd=self.sigma,
                                calibration_period="2024 vs fit on 2023 only")
        self.model = self._new().fit(x, y)
        self.train_range = (float(x.min()), float(x.max()))
        self.training_n = len(f)
        self.beta_1 = float(self.model.coef_[0]) if self.arm == "D" else None
        return self

    def predict_adjusted_margin(self, df_test):
        if not hasattr(self, "model"):
            raise ValueError("UNFITTED_ENGINE")
        x, _, s = self._xy(df_test)
        return self.model.predict(x) - s

    def extrapolation_flags(self, frame):
        x, _, _ = self._xy(frame)
        lo, hi = self.train_range
        return (x[:,0] < lo) | (x[:,0] > hi)

    def calculate_cover_probability(self, v3_margin, market_spread):
        return settlement_probabilities(v3_margin, market_spread, self.sigma)

    def shadow_extension(self, frame):
        """Separate optional output column. Never overwrite native ATS.
        Close-reference fit cannot issue an as-of projection, even in shadow.
        Upstream authenticates quote and row evidence; this is a second gate.
        """
        if self.arm == "A" or self.market_scope != ASOF_SCOPE or not hasattr(self, "model"):
            return [dict(event_id=e, v3_market_adjusted_spread=None,
                         status="HOLD_AS_OF_FIT_REQUIRED", action="NO_PICK",
                         official_units=0) for e in frame["event_id"]]
        pred = self.predict_adjusted_margin(frame)
        flags = self.extrapolation_flags(frame)
        return [dict(event_id=e, v3_market_adjusted_spread=None if flag else -float(m),
                     status="HOLD_EXTRAPOLATION" if flag else "RESEARCH_ONLY",
                     model_id=self.model_id, market_input=True,
                     action="NO_PICK", official_units=0)
                for e,m,flag in zip(frame["event_id"],pred,flags)]
