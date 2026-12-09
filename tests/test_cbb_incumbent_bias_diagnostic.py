import math
from research.cbb_incumbent_bias_diagnostic import metrics

def test_exposed_offset_arithmetic():
    rows=[dict(date="2025-11-01",base_margin=4.,actual=1.),dict(date="2025-11-02",base_margin=-1.,actual=0.)]
    r=metrics(rows,1.)
    assert r["incumbent_signed_error"]==1.
    assert r["corrected_signed_error"]==0.
    assert r["incumbent_mae"]==r["corrected_mae"]==2.
    assert r["improved_games"]==r["worsened_games"]==1
    assert math.isclose(r["mae_delta_corrected_minus_incumbent"],0.)
