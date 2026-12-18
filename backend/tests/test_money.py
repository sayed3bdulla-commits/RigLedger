from decimal import Decimal as D

import pytest

from app.core.money import (
    RoundingPolicy,
    allocate,
    percentages_from_contributions,
    quantize,
    shares_from_weights,
    to_decimal,
)


class TestToDecimal:
    def test_float_uses_shortest_repr(self):
        assert to_decimal(0.1) == D("0.1")

    def test_rejects_nan_and_infinity(self):
        for bad in ("NaN", "Infinity", float("nan")):
            with pytest.raises(ValueError):
                to_decimal(bad)

    def test_rejects_bool_and_none(self):
        with pytest.raises(TypeError):
            to_decimal(True)
        with pytest.raises(ValueError):
            to_decimal(None)

    def test_rejects_garbage_string(self):
        with pytest.raises(ValueError):
            to_decimal("12abc")


class TestQuantize:
    @pytest.mark.parametrize(
        ("policy", "expected"),
        [
            (RoundingPolicy.HALF_UP, D("2.35")),
            (RoundingPolicy.HALF_EVEN, D("2.34")),
            (RoundingPolicy.DOWN, D("2.34")),
        ],
    )
    def test_policies(self, policy, expected):
        assert quantize(D("2.345"), D("0.01"), policy) == expected


class TestContributionPercentages:
    def test_gpu_md_example_600_900_1000(self):
        pct = percentages_from_contributions({"p1": D(600), "p2": D(900), "p3": D(1000)})
        assert pct == {"p1": D(24), "p2": D(36), "p3": D(40)}
        assert sum(pct.values()) == 100

    def test_thirds_sum_to_one_within_precision(self):
        shares = shares_from_weights({"a": D(1), "b": D(1), "c": D(1)})
        # Ratios carry 34 significant digits; sum() runs at the default 28-digit context.
        assert abs(sum(shares.values()) - 1) <= D("1e-27")

    def test_partner_with_zero_contribution_gets_zero(self):
        pct = percentages_from_contributions({"a": D(500), "b": D(0)})
        assert pct["b"] == 0 and pct["a"] == 100

    @pytest.mark.parametrize("weights", [{}, {"a": D(0)}, {"a": D(-1), "b": D(2)}])
    def test_invalid_weights(self, weights):
        with pytest.raises(ValueError):
            shares_from_weights(weights)


class TestAllocate:
    def test_exact_split(self):
        parts = allocate(D("100.00"), {"p1": D(24), "p2": D(36), "p3": D(40)})
        assert parts == {"p1": D("24.00"), "p2": D("36.00"), "p3": D("40.00")}

    def test_one_cent_three_ways_never_exceeds_total(self):
        parts = allocate(D("0.01"), {"a": D(1), "b": D(1), "c": D(1)})
        assert sum(parts.values()) == D("0.01")
        assert sorted(parts.values()) == [D(0), D(0), D("0.01")]

    def test_ten_dollars_three_ways(self):
        parts = allocate(D("10.00"), {"a": D(1), "b": D(1), "c": D(1)})
        assert sum(parts.values()) == D("10.00")
        assert sorted(parts.values()) == [D("3.33"), D("3.33"), D("3.34")]

    def test_largest_remainder_goes_to_largest_fraction(self):
        # 1.00 * (0.24, 0.36, 0.40) of 7 cents -> 1.68, 2.52, 2.80 -> floors 1,2,2 (5);
        # remainders .68, .52, .80 -> 2 leftover cents go to c then a.
        parts = allocate(D("0.07"), {"a": D(24), "b": D(36), "c": D(40)})
        assert parts == {"a": D("0.02"), "b": D("0.02"), "c": D("0.03")}

    def test_ties_are_deterministic_by_key_order(self):
        assert allocate(D("0.02"), {"x": D(1), "y": D(1), "z": D(1)}) == {
            "x": D("0.01"), "y": D("0.01"), "z": D("0.00")
        }

    def test_loss_is_allocated_symmetrically(self):
        parts = allocate(D("-10.00"), {"a": D(1), "b": D(1), "c": D(1)})
        assert sum(parts.values()) == D("-10.00")
        assert sorted(parts.values()) == [D("-3.34"), D("-3.33"), D("-3.33")]

    def test_zero_total(self):
        assert set(allocate(D("0.00"), {"a": D(1), "b": D(2)}).values()) == {D(0)}

    def test_total_must_be_on_quantum(self):
        with pytest.raises(ValueError):
            allocate(D("1.005"), {"a": D(1)})

    def test_crypto_quantum(self):
        parts = allocate(D("0.00000010"), {"a": D(1), "b": D(2)}, quantum=D("0.00000001"))
        assert sum(parts.values()) == D("0.00000010")
        assert parts == {"a": D("0.00000003"), "b": D("0.00000007")}

    @pytest.mark.parametrize("cents", [1, 2, 3, 7, 99, 100, 101, 12345, 99999])
    def test_sum_always_equals_total(self, cents):
        total = D(cents) / 100
        parts = allocate(total, {"p1": D(600), "p2": D(900), "p3": D(1000)})
        assert sum(parts.values()) == total
        assert all(p >= 0 for p in parts.values())
