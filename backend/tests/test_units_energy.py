from decimal import Decimal as D

import pytest

from app.core.energy import electricity_cost, energy_kwh
from app.core.units import (
    PerformanceStatus,
    PricePeriod,
    compare_to_reference,
    convert_hashrate,
    default_unit_for_algorithm,
    price_per_hour,
    revenue_for_hours,
)


class TestHashrate:
    def test_convert_within_dimension(self):
        assert convert_hashrate(D("1.5"), "GH/s", "MH/s") == D(1500)
        assert convert_hashrate(D(250), "MH/s", "GH/s") == D("0.25")

    def test_cannot_convert_across_dimensions(self):
        with pytest.raises(ValueError):
            convert_hashrate(D(1), "Sol/s", "H/s")

    def test_unknown_unit(self):
        with pytest.raises(ValueError):
            convert_hashrate(D(1), "XH/s", "H/s")

    def test_negative_rejected(self):
        with pytest.raises(ValueError):
            convert_hashrate(D(-1), "MH/s", "MH/s")

    def test_gpu_algorithms_do_not_default_to_ths(self):
        assert default_unit_for_algorithm("kawpow") == "MH/s"
        assert default_unit_for_algorithm("SHA256") == "TH/s"
        assert default_unit_for_algorithm("unknown-algo") is None


class TestPerformance:
    def test_gpu_md_example_130_vs_120(self):
        p = compare_to_reference(D(130), "TH/s", D(120), "TH/s")
        assert p.difference == D(-10)
        assert round(p.percent_of_reference, 2) == D("92.31")
        assert p.status is PerformanceStatus.BELOW

    def test_actual_in_other_unit_is_converted(self):
        p = compare_to_reference(D(1), "GH/s", D(1100), "MH/s")
        assert p.actual == D("1.1") and p.status is PerformanceStatus.ABOVE

    def test_tolerance(self):
        p = compare_to_reference(D(100), "MH/s", D(99), "MH/s", tolerance_percent=D(2))
        assert p.status is PerformanceStatus.AT

    def test_reference_must_be_positive(self):
        with pytest.raises(ValueError):
            compare_to_reference(D(0), "MH/s", D(1), "MH/s")


class TestPricePeriod:
    def test_clore_day_price_is_divided_by_24(self):
        assert price_per_hour(D("87.60"), PricePeriod.DAY) == D("3.65")

    def test_hour_price_unchanged(self):
        assert price_per_hour(D("3.65"), PricePeriod.HOUR) == D("3.65")

    def test_six_hours_is_not_a_full_day(self):
        # A server rented 6 h at 87.60/day earns 21.90, not 87.60.
        assert revenue_for_hours(D("87.60"), PricePeriod.DAY, D(6)) == D("21.90")

    def test_100_hours_at_3_65_per_hour(self):
        assert revenue_for_hours(D("3.65"), PricePeriod.HOUR, D(100)) == D("365.00")


class TestEnergy:
    def test_gpu_md_example(self):
        kwh = energy_kwh(D(1200), D(10))
        assert kwh == D(12)
        assert electricity_cost(kwh, D("0.10")) == D("1.20")

    @pytest.mark.parametrize(
        ("fn", "args"),
        [
            (energy_kwh, (D(-1), D(1))),
            (energy_kwh, (D(1), D(-1))),
            (electricity_cost, (D(-1), D(1))),
            (electricity_cost, (D(1), D(-1))),
        ],
    )
    def test_negative_inputs_rejected(self, fn, args):
        with pytest.raises(ValueError):
            fn(*args)
