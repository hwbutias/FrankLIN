import pytest
from pydantic import ValidationError

from app.engines import finance as f
from app.engines import tax
from app.engines import valuation as v


def test_sales_comparison():
    r = v.sales_comparison(v.SalesComparison(subject_area=500, comparables=[
        {"name": "A", "price": 1_000_000, "area": 400, "source": "s", "adjustments": [{"factor": "location", "percent": 10}, {"factor": "size", "percent": -5}]},
        {"name": "B", "price": 1_200_000, "area": 500, "source": "s", "weight": 3},
    ]))
    # A: 2500 * 1.05 = 2625 (25%); B: 2400 (75%) -> 2456.25
    assert r["reconciled_rate"] == pytest.approx(2456.25)
    assert r["value"] == pytest.approx(1_228_125)
    assert r["comparables"][0]["gross_adjustment_pct"] == 15


def test_term_and_reversion():
    r = v.term_and_reversion(v.TermAndReversion(passing_rent=100_000, market_rent=150_000, years_to_reversion=3, term_yield=7, reversion_yield=8))
    assert r["term_value"] == pytest.approx(262_431.60, abs=0.01)
    assert r["reversion_value"] == pytest.approx(1_875_000 / 1.08**3)


def test_methods_agree_when_fully_let():
    """With no reversion and one yield, every income method is the same perpetuity."""
    direct = v.direct_capitalisation(v.DirectCapitalisation(net_income=80_000, cap_rate=8))["value"]
    term = v.term_and_reversion(v.TermAndReversion(passing_rent=80_000, market_rent=80_000, years_to_reversion=4, term_yield=8, reversion_yield=8))["value"]
    layer = v.hardcore_layer(v.HardcoreLayer(passing_rent=80_000, market_rent=80_000, years_to_reversion=4, core_yield=8, top_slice_yield=9))["value"]
    dcf = f.dcf(f.Dcf(cash_flows=[80_000] * 5, discount_rate=8, terminal_method="exit_yield", exit_yield=8))["value"]
    assert direct == pytest.approx(1_000_000)
    assert term == pytest.approx(direct) and layer == pytest.approx(direct) and dcf == pytest.approx(direct)


def test_hardcore_layer_rejects_over_rented():
    with pytest.raises(ValidationError):
        v.HardcoreLayer(passing_rent=2, market_rent=1, years_to_reversion=1, core_yield=8, top_slice_yield=9)


def test_replacement_cost():
    r = v.depreciated_replacement_cost(v.DepreciatedReplacementCost(gross_floor_area=200, cost_per_unit_area=5_000, age_years=15, useful_life_years=60, functional_obsolescence_pct=10, land_value=300_000))
    assert r["value"] == pytest.approx(1_000_000 * 0.75 * 0.9 + 300_000)


def test_residual():
    r = v.residual(v.Residual(gross_development_value=10_000_000, construction_cost=5_000_000, professional_fees_pct=10, developers_profit_pct=20, finance_rate_pct=10, development_years=2))
    # GDV 10m - profit 2m - build 5.5m - finance 0.55m = 1.95m, deferred 2 years
    assert r["value"] == pytest.approx(1_950_000 / 1.21)


def test_npv_irr():
    r = f.npv_irr(f.CashFlows(discount_rate=10, cash_flows=[-1000, 500, 500, 500]))
    assert r["npv"] == pytest.approx(243.426, abs=1e-3)
    assert r["irr_pct"] == [pytest.approx(23.3752, abs=1e-3)]


def test_multiple_and_missing_irrs():
    r = f.npv_irr(f.CashFlows(discount_rate=10, cash_flows=[-1000, 2300, -1320]))
    assert r["irr_pct"] == [pytest.approx(10), pytest.approx(20)] and r["notes"]
    assert f.npv_irr(f.CashFlows(discount_rate=10, cash_flows=[100, 100]))["irr_pct"] == []


def test_dcf_growth_must_be_below_rate():
    with pytest.raises(ValidationError):
        f.Dcf(cash_flows=[1], discount_rate=5, terminal_method="growth", terminal_growth=5)


def test_wacc():
    r = f.wacc(f.Wacc(equity_value=600, debt_value=400, cost_of_equity=20, pre_tax_cost_of_debt=10, tax_rate=25))
    assert r["wacc_pct"] == pytest.approx(15)


def test_ghana_indirect_tax():
    r = tax.indirect_tax(tax.IndirectTax(amount=1000, basis="exclusive"))
    assert (r["vat"], r["nhil"], r["getfund"], r["total"]) == (150, 25, 25, 1200)
    assert tax.indirect_tax(tax.IndirectTax(amount=1200, basis="inclusive"))["net"] == pytest.approx(1000)


@pytest.mark.parametrize("price,duty", [(10_000, 25), (10_001, 50.005), (50_000, 250), (1_000_000, 10_000)])
def test_stamp_duty_bands(price, duty):
    assert tax.stamp_duty(tax.StampDuty(consideration=price))["duty"] == pytest.approx(duty)


def test_every_rate_has_a_source():
    for rate in tax.register()["rates"].values():
        assert rate["sources"] and rate["law"], rate["key"]


def test_stamp_duty_states_the_band_limits():
    [top] = tax.stamp_duty(tax.StampDuty(consideration=400_000))["steps"]
    assert "above GHS 50,000, with no upper limit" in top
    [low] = tax.stamp_duty(tax.StampDuty(consideration=9_000))["steps"]
    assert "up to GHS 10,000" in low
