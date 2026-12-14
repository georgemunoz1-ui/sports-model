"""NBA score quantiles from equally weighted observations, including repeats."""
import numpy as np

QUANTILE_METHOD = "inverted_cdf"


def score_quantiles(values, percentiles=(10, 25, 50, 75, 90)):
    """Select the first attained score reaching each whole-percent threshold."""
    x = np.asarray(values)
    if x.ndim != 1 or not x.size or x.dtype.kind not in "iuf":
        raise ValueError("Expected a nonempty numeric score vector")
    if x.dtype.kind == "f" and (not np.isfinite(x).all() or not np.equal(x, np.rint(x)).all()):
        raise ValueError("Expected finite integer scores")
    if not percentiles or any(type(p) is not int or not 1 <= p <= 100 for p in percentiles):
        raise ValueError("Expected integer percentiles from 1 through 100")

    # Zero-based ceil(p * N / 100) - 1, using exact integer arithmetic.
    # Partition a copy so paired margin and total streams retain their order.
    ranks = [(p * x.size - 1) // 100 for p in percentiles]
    ordered = np.partition(x, ranks)
    return {str(p / 100): int(ordered[i]) for p, i in zip(percentiles, ranks)}
