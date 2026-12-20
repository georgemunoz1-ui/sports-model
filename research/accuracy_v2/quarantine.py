"""Post-freeze NFL full-game diagnostics only. All margins are away minus home.

The book spread is a location proxy, ignoring spread juice and key numbers.
The implied Gaussian scale uses the paired no-vig moneyline. The model law
is discrete, so location and scale cannot explain all of the ML difference.
No parameter in this module can alter the 12 pp fixture quarantine.
"""
import math
from statistics import NormalDist
from .live_margin import finite

NORMAL = NormalDist()


def model_moments(margins, weights):
    """Use only the native support. No market location or price in sigma_i."""
    pairs = [(float(x), float(w)) for x,w in zip(margins,weights,strict=True)]
    if not all(finite(x,w) and w>=0 for x,w in pairs) or not math.isclose(
            math.fsum(w for _,w in pairs), 1., abs_tol=1e-12, rel_tol=0):
        raise ValueError("INVALID_NATIVE_MASS")
    mu = math.fsum(x*w for x,w in pairs)
    sd = math.sqrt(math.fsum(w*(x-mu)**2 for x,w in pairs))
    return mu, sd


def decompose_quarantine_gap(mu_mod, sigma_mod, mu_mkt, p_mod, p_mkt):
    """Average both paths through the location/scale rectangle (Shapley split)."""
    if not finite(mu_mod,sigma_mod,mu_mkt,p_mod,p_mkt) or sigma_mod<=0 or not (
            0 < p_mod < 1 and 0 < p_mkt < 1):
        raise ValueError("GAP_DOMAIN")
    gap = 100*(p_mod-p_mkt)
    out = dict(gap_pp=gap, mu_mod=mu_mod, sigma_mod=sigma_mod, mu_mkt_proxy=mu_mkt,
               delta_mu=mu_mod-mu_mkt, scope="FULL_GAME_OT_REGULAR_AWAY",
               method="GAUSSIAN_SPREAD_ML_PROXY_SYMMETRIC_BRIDGE", action_authority=False,
               threshold_status="UNVALIDATED_DESCRIPTIVE_ONLY")
    z = NORMAL.inv_cdf(p_mkt)
    if mu_mkt*z <= 0:
        return dict(out,status="UNIDENTIFIED_MARKET_SCALE",sigma_mkt_proxy=None,
                    sigma_ratio=None,mu_pp=None,sigma_pp=None,shape_pp=None)
    sd = mu_mkt/z
    a = NORMAL.cdf(mu_mod/sd)
    b = NORMAL.cdf(mu_mkt/sigma_mod)
    c = NORMAL.cdf(mu_mod/sigma_mod)
    location = 50*((a-p_mkt)+(c-b))
    scale = 50*((b-p_mkt)+(c-a))
    remainder = 100*(p_mod-c)
    # Includes discreteness, ties, skew and independent win-head alignment.
    return dict(out,status="DIAGNOSTIC",sigma_mkt_proxy=sd,sigma_ratio=sigma_mod/sd,
                mu_pp=location,sigma_pp=scale,shape_pp=remainder)


def archived_screen():
    """Incidence of proposed cutoffs on reused history, never a threshold fit."""
    import os
    if os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Hosted only")
    from . import empirical, validation as v
    rows = empirical.nfl_rows()
    native = {}
    for season in range(2023,2026):
        test,pool,tie,_ = v._fold(rows,season)
        for r in test:
            if not r["home_margin"]:
                continue
            pred = {k:r[k] for k in ("pred_margin","pred_total","p_home")}
            margin,_,weights = v._score_law(pred,pool,tie)
            native[r["game_id"]] = (*model_moments(-margin,weights),1-r["p_home"])
    lines = v._lines()
    ref = v._recorded_reference(empirical._csv(empirical.SCORES))
    # nflverse raw spread is the fitted home margin threshold.
    results = [decompose_quarantine_gap(mu,sd,-lines[k]["spread"],p,1-ref[k,"moneyline"])
               for k,(mu,sd,p) in native.items()]
    def counts(rs):
        ratios = [r["sigma_ratio"] for r in rs if r["sigma_ratio"] is not None]
        return dict(n=len(rs),abs_mu_ge_3_5=sum(abs(r["delta_mu"])>=3.5 for r in rs),
                    abs_mu_ge_4=sum(abs(r["delta_mu"])>=4 for r in rs),
                    ratio_available=len(ratios),ratio_ge_1_20=sum(r>=1.20 for r in ratios),
                    reciprocal_ratio_ge_1_20=sum(1/r>=1.20 for r in ratios))
    return dict(all_decided=counts(results),
                gap_ge_12pp=counts([r for r in results if abs(r["gap_pp"])>=12-1e-13]),
                source_sha256={k:empirical.PINS[k] for k in (empirical.OOF,empirical.SCORES)},
                threshold_status="PROPOSED_ONLY_NO_EMPIRICAL_DERIVATION", market_overlay=False,
                action_authority=False, prospective=False, regulation_sd=None)
