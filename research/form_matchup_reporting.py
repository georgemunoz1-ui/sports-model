"""Paired historical diagnostics for market-blind recent-form research arms."""

from collections import defaultdict
from datetime import date
import math
from statistics import NormalDist

from harness.price_overlay import PRICE_BANDS


ARMS = ("baseline", "form", "defense", "combined")
# Fixed reporting strata. Spread uses the absolute handicap, total uses points/goals/runs.
LINE_CUTS = {
    "nfl": ((3, 7, 10), (40, 45, 50)),
    "cfb": ((3, 7, 14), (45, 55, 65)),
    "nba": ((3, 7, 10), (215, 225, 235)),
    "wnba": ((3, 7, 10), (150, 160, 170)),
    "cbb": ((3, 7, 12), (135, 145, 155)),
    "nhl": ((1.5, 2.5), (5.5, 6.5)),
    "mlb": ((1.5, 2.5), (7.5, 8.5, 9.5)),
    "mls": ((0.5, 1.5), (2.5, 3.5)),
}
LOG_EPSILON = 1e-15


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _mean(total, n):
    return total / n if n else None


def _loss(p, y):
    p = max(LOG_EPSILON, min(1.0 - LOG_EPSILON, p))
    return -math.log(p) if y else -math.log1p(-p)


def _sign(value):
    return (value > 0) - (value < 0)


def _record():
    return dict.fromkeys(("win", "push", "loss", "pass", "missing"), 0)


def _decision(lean, outcome):
    if lean == 0:
        return "pass"
    if outcome == 0:
        return "push"
    return "win" if lean == outcome else "loss"


def _line_band(x, cuts):
    lower = None
    for upper in cuts:
        if x <= upper:
            return f"<= {upper}" if lower is None else f"({lower}, {upper}]"
        lower = upper
    return f"> {lower}"


def _american_decimal(price):
    if not _number(price) or not float(price).is_integer() or abs(price) < 100:
        return None
    # Divide once: round the exact decimal price to its nearest float.
    return (100 + price) / 100 if price > 0 else (100 - price) / -price


def _paired_decimals(row, fields):
    american = [row.get(field) for field in fields]
    decimal = [row.get(field + "_decimal") for field in fields]
    if any(x is not None for x in decimal):
        if any(x is not None for x in american):
            return None
        if not all(_number(x) and x > 1 for x in decimal):
            return None
        a, b = decimal
    else:
        a, b = map(_american_decimal, american)
        if a is None or b is None:
            return None
    if 1 / a + 1 / b < 1 - 1e-12:
        return None
    return a, b


def _moneyline(row):
    pair = _paired_decimals(row, ("home_ml", "away_ml"))
    if pair is None:
        return None
    home, away = pair
    favorite = _sign(away - home)
    favorite_price = min(home, away)
    # Compare the original decimal directly with the registered favorite cuts.
    # Converting the offered price to integer American would round boundary cases.
    band = next(name for name, floor in PRICE_BANDS
                if floor is None or favorite_price >= _american_decimal(floor))
    return band, favorite, (1 / home) / (1 / home + 1 / away)


def _selected_price_band(row, product, lean):
    fields = ("home_spread_odds", "away_spread_odds") if product == "ats" else ("over_odds", "under_odds")
    pair = _paired_decimals(row, fields)
    if pair is None:
        return "MISSING_OR_INVALID_PAIR"
    price = pair[0] if lean > 0 else pair[1]
    if price >= 2.0:
        return "EVEN_OR_PLUS"
    if price >= _american_decimal(-110):
        return "-110_TO_BELOW_EVEN"
    if price >= _american_decimal(-120):
        return "-120_TO_BELOW_-110"
    return "BELOW_-120"


def _market_group():
    return dict(events=0, decisive=0, no_vig_brier=0.0, no_vig_log_loss=0.0,
                arms={arm: dict(brier=0.0, log_loss=0.0, picks={}) for arm in ARMS})


def _grade_price_band(group, favorite, market_p, y, preds):
    group["events"] += 1
    if y is None:
        return
    group["decisive"] += 1
    group["no_vig_brier"] += (market_p - y) ** 2
    group["no_vig_log_loss"] += _loss(market_p, y)
    for arm in ARMS:
        p = preds[arm]["p"]
        stats = group["arms"][arm]
        stats["brier"] += (p - y) ** 2
        stats["log_loss"] += _loss(p, y)
        pick = _sign(p - 0.5)
        if not pick:
            label = "MODEL_PASS"
        elif not favorite:
            label = "MARKET_PICKEM"
        else:
            label = "MARKET_FAVORITE" if pick == favorite else "MARKET_UNDERDOG"
        record = stats["picks"].setdefault(label, {"win": 0, "loss": 0, "pass": 0})
        record[_decision(pick, 1 if y else -1)] += 1


def _paired_change(panel):
    """Paired event mean with nonoverlapping ISO calendar week CR1 sandwich SE."""
    groups = defaultdict(list)
    for week, delta in panel:
        groups[week].append(delta)
    n, weeks = len(panel), len(groups)
    delta = _mean(sum(v for _, v in panel), n)
    out = dict(events=n, weeks=weeks, delta=delta, week_cluster_se=None, descriptive_95=None)
    if weeks >= 8:
        ss = sum((sum(vals) - len(vals) * delta) ** 2 for vals in groups.values())
        se = math.sqrt(weeks / (weeks - 1) * ss) / n
        if se > 0:
            width = NormalDist().inv_cdf(0.975) * se
            out.update(week_cluster_se=se, descriptive_95=[delta - width, delta + width])
    return out


def summarize(rows, league, heads=("p","margin","total"), *, three_way=False):
    """Evaluate all four frozen arms on identical events from one league/season."""
    league = league.lower()
    if league not in LINE_CUTS:
        raise ValueError(f"No line strata registered for {league}")
    arms = {a: dict(brier=0., log_loss=0., ml_correct=0, ml_pass=0, margin_mae=0.,
                    total_mae=0., ats=_record(), total=_record()) for a in ARMS}
    # Each line group reports W/P/L/pass at the actual quote on its member games.
    line_bands = {"ats": {}, "total": {}}
    selected_price_bands = {product: {arm: {} for arm in ARMS} for product in ("ats", "total")}
    ml_bands = defaultdict(_market_group)
    deltas = defaultdict(list)
    seen = set()
    decisive = draws = 0
    line_price_pairs = {"ats":0, "total":0}
    missing_ml = 0
    for row in rows:
        event = row["event_id"]
        if not event or event in seen:
            raise ValueError("Missing or duplicate event identity")
        seen.add(event)
        week = date.fromisoformat(row["date"]).isocalendar()[:2]
        home, away = row["home_score"], row["away_score"]
        if not all(_number(score) and score >= 0 and float(score).is_integer() for score in (home, away)):
            raise ValueError("Invalid final score")
        margin, total = home - away, home + away
        y = int(margin > 0) if margin != 0 else None
        draws += int(y is None)
        decisive += int(y is not None or three_way)
        preds = row["preds"]
        if set(preds) != set(ARMS):
            raise ValueError("All four paired arms are required")
        line = {product: row.get(field) for product, field, head in (("ats","home_spread","margin"), ("total","total_line","total")) if head in heads}
        if any(v is not None and not _number(v) for v in line.values()):
            raise ValueError("Invalid market line")
        available = {}
        for product, value in line.items():
            if value is None:
                continue
            # Negative totals are invalid. A zero home spread is a real contract.
            if product == "total" and value < 0:
                raise ValueError("Negative total line")
            fields = ("home_spread_odds","away_spread_odds") if product=="ats" else ("over_odds","under_odds")
            line_price_pairs[product] += int(_paired_decimals(row, fields) is not None)
            cuts = LINE_CUTS[league][0 if product == "ats" else 1]
            band = _line_band(abs(value), cuts)
            available[product] = line_bands[product].setdefault(
                band, dict(events=0, arms={arm: _record() for arm in ARMS}))
            available[product]["events"] += 1
        errors = {}
        for arm in ARMS:
            pred = preds[arm]
            if not all(_number(pred.get(k)) for k in heads):
                raise ValueError("Invalid paired prediction")
            m, t = pred.get("margin"), pred.get("total")
            metrics = {}
            if "margin" in heads:
                metrics["margin_mae"] = abs(m - margin)
            if "total" in heads:
                metrics["total_mae"] = abs(t - total)
            if "p" in heads:
                p = pred["p"]
                if not 0 <= p <= 1:
                    raise ValueError("Invalid paired prediction")
                if three_way:
                    probs = (p, pred["draw_p"], pred["away_p"])
                    if any(not _number(v) or not 0 <= v <= 1 for v in probs) or abs(sum(probs)-1)>1e-10:
                        raise ValueError("invalid three-way probability")
                    outcome = 0 if margin > 0 else (1 if margin == 0 else 2)
                    metrics["brier"] = sum((v - int(i == outcome))**2 for i,v in enumerate(probs))
                    metrics["log_loss"] = -math.log(max(LOG_EPSILON, probs[outcome]))
                    maximum = max(probs)
                    unique = probs.count(maximum) == 1
                    arms[arm]["ml_correct"] += int(unique and probs[outcome] == maximum)
                    arms[arm]["ml_pass"] += int(not unique)
                elif y is not None:
                    metrics.update(brier=(p - y) ** 2, log_loss=_loss(p, y))
                    arms[arm]["ml_pass"] += int(p == .5)
                    arms[arm]["ml_correct"] += int(_sign(p - .5) == _sign(margin))
            errors[arm] = metrics
            for key, value in metrics.items():
                arms[arm][key] += value
            for product, threshold in line.items():
                if threshold is None:
                    arms[arm][product]["missing"] += 1
                    continue
                diff = m + threshold if product == "ats" else t - threshold
                actual_diff = margin + threshold if product == "ats" else total - threshold
                result = _decision(_sign(diff), _sign(actual_diff))
                arms[arm][product][result] += 1
                available[product]["arms"][arm][result] += 1
                if diff:
                    price_group = _selected_price_band(row, product, _sign(diff))
                    price_records = selected_price_bands[product][arm]
                    price_records.setdefault(price_group, {"win": 0, "push": 0, "loss": 0})[result] += 1
        for metric in errors["baseline"]:
            deltas[metric].append((week, errors["combined"][metric] - errors["baseline"][metric]))
        if "p" not in heads:
            continue
        if three_way:
            decimal = [row.get(k+"_ml_decimal") for k in ("home","draw","away")]
            if any(not _number(v) or v <= 1 for v in decimal):
                missing_ml += 1
                continue
            strongest = min(decimal)
            group = ml_bands[_line_band(strongest, (1.50, 2.00, 2.50))]
            group["events"] += 1
            group["decisive"] += 1
            implied = [1/v for v in decimal]
            market = [v/sum(implied) for v in implied]
            group["no_vig_brier"] += sum((v-int(i == outcome))**2 for i,v in enumerate(market))
            group["no_vig_log_loss"] += -math.log(max(LOG_EPSILON, market[outcome]))
            for arm in ARMS:
                for k in ("brier","log_loss"):
                    group["arms"][arm][k] += errors[arm][k]
        else:
            quote = _moneyline(row)
            if quote is None:
                missing_ml += 1
            else:
                band, favorite, market_p = quote
                _grade_price_band(ml_bands[band], favorite, market_p, y, preds)

    for stats in arms.values():
        for metric in ("brier", "log_loss", "margin_mae", "total_mae"):
            head = {"brier":"p","log_loss":"p","margin_mae":"margin","total_mae":"total"}[metric]
            stats[metric] = _mean(stats[metric], decisive if head == "p" else len(seen)) if head in heads else None
    for group in ml_bands.values():
        for metric in ("no_vig_brier", "no_vig_log_loss"):
            group[metric] = _mean(group[metric], group["decisive"])
        for stats in group["arms"].values():
            for metric in ("brier", "log_loss"):
                stats[metric] = _mean(stats[metric], group["decisive"])
    return dict(events=len(seen), decisive_winners=len(seen)-draws, winner_scoring_events=decisive, ties=draws,
                line_price_pairs=line_price_pairs, evaluated_heads=list(heads),
                arms=arms, paired_change_vs_baseline={
                    metric: _paired_change(deltas[metric])
                    for metric in ("brier", "log_loss", "margin_mae", "total_mae")},
                moneyline_price_bands=dict(available=(len(seen) - missing_ml) if "p" in heads else 0,
                                           missing_or_invalid=missing_ml, bands=dict(ml_bands)),
                line_bands=line_bands, selected_side_price_bands=selected_price_bands,
                line_cuts=dict(
                    absolute_home_spread=list(LINE_CUTS[league][0]), total=list(LINE_CUTS[league][1])),
                conventions=dict(prices="Historical diagnostic; quote timestamps and executability unverified",
                                 pairs="Combined minus baseline; negative differences favor combined",
                                 intervals="Descriptive ISO-week CR1 normal interval; at least eight weeks with variation",
                                 market="Historical three-way: shortest decimal offer bands, 3-side no-vig" if three_way else "Historical two-way, normalized by sum of implied probabilities",
                                 leans="Exact-line mean projection leans; equality passes before settlement. No payouts.",
                                 price_groups="ATS and total price groups use paired archived quotes on issued leans only",
                                 ml="Home/draw/away, class-sum Brier; tied maximum passes" if three_way else "Decisive wins only; exact 0.5 passes; probabilities clipped only for log loss",
                                 log_loss_epsilon=LOG_EPSILON))
