import math
from decimal import Decimal

from kalshi_weather import no_robustness as r


def test_edge_kind():
    assert r.edge_kind("1204 AM") == "early"
    assert r.edge_kind("259 AM") == "early"
    assert r.edge_kind("300 AM") == "no"
    assert r.edge_kind("900 PM") == "late"
    assert r.edge_kind("1159 PM") == "late"
    assert r.edge_kind("MM") == ""


def test_fee_per_order_rounds_once_per_order():
    # 10 x $0.95: 0.07*10*0.95*0.05 = 0.03325 -> $0.04 (vs 10 x $0.01 per-contract)
    assert r.fee_per_order_cent(Decimal("0.95"), 10) == Decimal("0.04")
    assert r.fee_per_order_cent(Decimal("0.20"), 100) == Decimal("1.12")  # Kalshi table


def test_fisher_matches_hand_computed_hypergeometric():
    # 2 edge days among 4; draw 2 losing days; P(X>=2) = 1/6
    assert math.isclose(r.fisher_greater(2, 2, 2, 4), 1 / 6)
    assert math.isclose(r.fisher_greater(0, 2, 2, 4), 1.0)


def test_bootstrap_is_deterministic_and_brackets_total():
    xs = [1.0, -1.0, 0.5, 0.2, -0.3] * 20
    a = r.bootstrap_total(xs, n_boot=2000, seed=1)
    assert a == r.bootstrap_total(xs, n_boot=2000, seed=1)
    assert a[0] < sum(xs) < a[1]
