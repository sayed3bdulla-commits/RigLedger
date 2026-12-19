from decimal import Decimal as D

import pytest

from app.core.energy import electricity_cost, energy_kwh
from app.core.units import default_unit_for_algorithm


class TestHashrate:
    def test_gpu_algorithms_do_not_default_to_ths(self):
        assert default_unit_for_algorithm("kawpow") == "MH/s"
        assert default_unit_for_algorithm("SHA256") == "TH/s"
        assert default_unit_for_algorithm("unknown-algo") is None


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
