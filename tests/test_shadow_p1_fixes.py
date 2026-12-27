import numpy as np
import pytest
from core.shadow_p1_fixes import (
    ShadowFixError,
    fit_nba_margin_shrinkage,
    fit_fbs_loo,
    select_fbs_lambda_loo,
    sweep_fbs_huber_delta,
    tilt_joint_law_total_priority,
)


def _synthetic_nba_law():
    rng = np.random.default_rng(20261227)
    h = np.rint(rng.normal(114.0, 10.0, 400)).clip(70, 160)
    a = np.rint(rng.normal(110.0, 10.0, 400)).clip(70, 160)
    p = np.full(len(h), 1.0 / len(h))
    # The NBA grid is conditioned on unequal integer scores. Collapse repeats.
    pairs, counts = np.unique(np.c_[h[h!=a],a[h!=a]],axis=0,return_counts=True)
    return pairs[:,0], pairs[:,1], counts/counts.sum()


def test_tilt_converges_and_preserves_invariants():
    h, a, p = _synthetic_nba_law()
    res = tilt_joint_law_total_priority(
        h, a, p, target_margin=5.5, target_total=226.0, target_total_var=210.0
    )
    p = res.probability
    h, a = res.home, res.away
    m, t = h - a, h + a
    assert abs(p @ m - 5.5) < 1e-6
    assert abs(p @ t - 226) < 1e-6
    assert abs(p @ (t - p@t)**2 - 210) < 1e-6
    assert abs(res.achieved_cov_mt - p@((m-p@m)*(t-p@t))) < 1e-9
    assert abs(res.achieved_cov_mt - (p@(h-p@h)**2 - p@(a-p@a)**2)) < 1e-9
    assert res.tail_probability_bound <= 1e-8
    assert p[(h==65)&(a==82)].sum()>0
    assert (h!=a).all()
    assert np.isclose(np.sum(res.probability), 1.0, atol=1e-12)
    assert np.all(res.probability >= 0.0)
    m, t = h - a, h + a
    assert np.all(((m + t).astype(int) % 2) == 0)


def test_tilt_fails_closed_on_infeasible_targets():
    h, a, p = _synthetic_nba_law()
    with pytest.raises(ShadowFixError, match="INFEASIBLE_TARGET"):
        tilt_joint_law_total_priority(
            h, a, p, target_margin=225.0, target_total=224.0, target_total_var=200.0
        )


def test_loo_matches_brute_force_refit():
    rng = np.random.default_rng(7)
    n_games, n_teams = 40, 10
    Z = np.zeros((n_games, n_teams))
    for i in range(n_games):
        t1, t2 = rng.choice(n_teams, size=2, replace=False)
        Z[i, t1] = 1.0
        Z[i, t2] = 1.0
    y = 48.0 + Z @ rng.normal(0, 4.0, n_teams) + rng.normal(0, 10.0, n_games)

    grid = np.array([6.0, 12.0, 24.0])
    lam_fast, _, _ = select_fbs_lambda_loo(Z, y, lambda_grid=grid, huber_delta=14.0)

    _, _, _, losses = fit_fbs_loo(Z, y, grid, 14.0)
    # Brute-force LOO verification on the same grid
    best_bf_lam, best_bf_loss = None, np.inf
    for lam in grid:
        errs = []
        for i in range(n_games):
            mask = np.arange(n_games) != i
            Zm, ym = Z[mask], y[mask]
            ym_mean = np.mean(ym)
            Zm_mean = np.mean(Zm, axis=0)
            Zc = Zm - Zm_mean
            coef = np.linalg.solve(Zc.T @ Zc + lam * np.eye(n_teams), Zc.T @ (ym - ym_mean))
            pred = ym_mean + (Z[i] - Zm_mean) @ coef
            errs.append(y[i] - pred)
        r = np.abs(np.array(errs))
        loss = float(np.mean(np.where(r <= 14.0, 0.5 * r * r, 14.0 * (r - 7.0))))
        assert abs(losses[lam] - loss) < 1e-8
        if loss < best_bf_loss:
            best_bf_loss, best_bf_lam = loss, float(lam)

    assert lam_fast == best_bf_lam


def test_huber_delta_sweep_and_shrinkage_bounds():
    rng = np.random.default_rng(11)
    Z = np.zeros((30, 8))
    for i in range(30):
        a, b = rng.choice(8, size=2, replace=False)
        Z[i, a] = Z[i, b] = 1.0
    y = 50.0 + rng.normal(0, 12.0, 30)
    sweep = sweep_fbs_huber_delta(Z, y)
    assert set(sweep.keys()) == {8.0, 11.0, 14.0, 18.0, 24.0}
    assert all(6.0 <= v <= 24.0 for v in sweep.values())

    with pytest.raises(ShadowFixError, match="BAD_TARGET"):
        fit_nba_margin_shrinkage(np.linspace(-10,10,40),np.linspace(-7,7,40))


def test_prohibited_in_sample_signature_and_rejection():
    # An in-sample ridge smoother halves this centered training response.
    # Inverting its shrinkage by calibration amplifies the independent test margin.
    from core.shadow_p1_fixes import _regression
    train_y = np.tile([-8.,8.],30)
    fitted = train_y / 2
    _, gamma, _, _ = _regression(fitted, train_y)
    assert gamma == 1.05
    # Held-out pairs have identical x and opposite outcomes.
    held_margin = np.repeat([-4.,4.],2)
    sign = np.tile([-1.,1.],2)
    def ll(g):
        return np.logaddexp(0.,-sign*g*held_margin/5).mean()
    assert gamma>1 and ll(gamma) > ll(1.)
    with pytest.raises(ShadowFixError,match="BAD_TARGET"):
        fit_nba_margin_shrinkage(fitted,train_y)


def test_intercept_and_caps():
    from core.shadow_p1_fixes import _regression
    x=np.linspace(-5,5,50)
    a,b,_,_=_regression(x,3+.6*x)
    assert a==pytest.approx(1.5) and b==pytest.approx(.8)
    assert _regression(x,x)[1]==pytest.approx(1.)
    assert _regression(x,3*x)[1]==1.05
    assert _regression(x,-2*x)[1]==.55
    with pytest.raises(ShadowFixError):_regression(x[:23],x[:23])
    with pytest.raises(ShadowFixError):_regression(x*0,x)
    with pytest.raises(ShadowFixError):_regression(x,x*np.nan)


@pytest.mark.parametrize("bad",[-1.,1.2,np.nan,np.inf])
def test_reject_malformed_support(bad):
    h,a,p=_synthetic_nba_law()
    h[0]=bad
    with pytest.raises(ShadowFixError):
        tilt_joint_law_total_priority(h,a,p,5,226,210)


@pytest.mark.parametrize("grid",[[],[0],[5.99],[25],[np.nan],[6,6],[12,6]])
def test_grid_refusal(grid):
    z=np.tile(np.array([[1,1,0],[0,1,1],[1,0,1]]),(4,1))
    with pytest.raises(ShadowFixError):
        select_fbs_lambda_loo(z,np.arange(len(z)),grid)


def test_refuse_unverified_or_incomplete_pair_data():
    z=np.tile(np.array([[1.,1,0],[0,1,1],[1,0,1]]),(4,1))
    with pytest.raises(ShadowFixError):
        select_fbs_lambda_loo(z,np.full(len(z),np.nan))
    z[0,1]=0
    with pytest.raises(ShadowFixError):
        select_fbs_lambda_loo(z,np.arange(len(z)))
