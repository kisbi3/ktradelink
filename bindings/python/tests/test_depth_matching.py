"""Exercise the version 7 matching primitive independently of the Python ledger."""

import pytest

from ktradelink._native import match_depth


def test_time_priority_and_partial_depth():
    assert match_depth("buy", ((3, 2, None), (2, 2, None)), ((1, 1), (2, 3))) == [
        (0, 0, 1), (0, 1, 2), (1, 1, 1),
    ]
    assert match_depth("sell", ((1, None, None),), ((10, 0), (9, 2))) == [(0, 1, 1)]


@pytest.mark.parametrize("bad", [True, False, "1", 1.0, -1, 2**128])
def test_exact_nonnegative_ints(bad):
    with pytest.raises((ValueError, TypeError)):
        match_depth("buy", ((bad, 10, None),), ((10, 1),))
    with pytest.raises((ValueError, TypeError)):
        match_depth("buy", ((1, bad, None),), ((10, 1),))
    with pytest.raises((ValueError, TypeError)):
        match_depth("buy", ((1, None, bad),), ((10, 1),))
    with pytest.raises((ValueError, TypeError)):
        match_depth("buy", ((1, 10, None),), ((bad, 1),))


@pytest.mark.parametrize("side,orders,levels", [
    ("buy", ((1, 3),), ((1, 1),)), ("buy", ((1, 1, None),), ((1, 1, 1),)),
    ("buy", ((1, 1, None),), ((1, 2**64),)), ("sell", ((1, 0, None),), ()),
    ("other", (), ()), ("sell", ((2, None, 1),), ((1, 1),)),
])
def test_bad_shapes_and_states(side, orders, levels):
    with pytest.raises(ValueError):
        match_depth(side, orders, levels)
