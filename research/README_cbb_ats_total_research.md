# CBB ATS and totals: opt-in research prototype

This module is disconnected from the production pipeline. It does not change model parameters, clear reconciliation holds, issue picks, or grant action authority. It is a research interface, not a validated edge or a current-slate feed.

`view` separates forecast availability from upstream action status; identity or tip holds remain held. Valid forecasts expose margin, total and SDs while retaining NO_PICK. `compare` labels a line-specific research lean, including when both quoted EVs are negative.

`walk` uses up to 200 same-model results observed strictly before each freeze. After 30 prior events it fits exploratory standardized residual location and scale per axis. That minimum is not validation. It grades decisive Brier and proportional no-vig per quote; pushes are void. Held rows fail closed. The 200-event window is the configurable default.

Input example: `make()` in the synthetic test. Forecast and final result IDs must match; timestamps must include timezones and settlement must be full  game including overtime. Margin is home minus away. A margin quote's line is the HOME handicap and its prices are HOME/AWAY; total prices are OVER/UNDER at the same line. Prices are American odds; supported lines are integer or half-point.

Hashes are canonical JSON consistency checks, not independent proof of pregame publication or capture. Identity, orientation, tip and PIT are self-attested. Quote staleness, liquidity, limits, independent feeds and fees are not assessed. Results per quote are not independent games.

Probabilities use normal marginals with continuity correction, not native simulations; pick'em is conditioned on no full-game tie. Run `py research/test_cbb_ats_total_research.py` from the repository root. The tests are synthetic and do not establish predictive validity.

Next: reconcile source IDs and schedules, build a witnessed point-in-time adapter, capture paired prices, and evaluate untouched chronological cohorts with calibration, uncertainty and market benchmarks under the existing study protocol before considering any deployment.