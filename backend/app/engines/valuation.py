"""Deterministic valuation methods. Percentages are given as percent (8.5 = 8.5%).

Every method returns its result with `steps`, the written-out arithmetic, so a
report can show the working and no figure depends on a language model.
"""

from typing import Annotated

from pydantic import BaseModel, Field, model_validator

Money = Annotated[float, Field(ge=0)]
Yield = Annotated[float, Field(gt=0, le=100, description="Percent, e.g. 8.5 for 8.5%")]
Pct = Annotated[float, Field(ge=0, le=100, description="Percent, e.g. 10 for 10%")]


def yp_perpetuity(y: float) -> float:
    return 100 / y


def pv(y: float, years: float) -> float:
    return (1 + y / 100) ** -years


def yp_term(y: float, years: float) -> float:
    return (1 - pv(y, years)) / (y / 100)


def _m(x: float) -> str:
    return f"{x:,.2f}"


class Adjustment(BaseModel):
    factor: str = Field(description="e.g. location, size, condition, time, tenure")
    percent: float = Field(gt=-100, le=300, description="Signed percent applied to the comparable's unit rate")


class Comparable(BaseModel):
    name: str
    price: float = Field(gt=0)
    area: float = Field(gt=0, description="Same unit as subject_area")
    source: str = Field(description="Where this evidence came from. Never invent a comparable.")
    adjustments: list[Adjustment] = []
    weight: float = Field(1, ge=0, description="Relative reliance; equal by default")


class SalesComparison(BaseModel):
    subject_area: float = Field(gt=0)
    area_unit: str = "m²"
    comparables: list[Comparable] = Field(min_length=1)

    @model_validator(mode="after")
    def _some_weight(self):
        if sum(c.weight for c in self.comparables) <= 0:
            raise ValueError("at least one comparable needs a positive weight")
        return self


def sales_comparison(p: SalesComparison) -> dict:
    total_weight = sum(c.weight for c in p.comparables)
    rows, steps, rate = [], [], 0.0
    for c in p.comparables:
        unit = c.price / c.area
        net = sum(a.percent for a in c.adjustments)
        if net <= -100:
            raise ValueError(f"{c.name}: adjustments total {net}%, leaving no value")
        adjusted = unit * (1 + net / 100)
        share = c.weight / total_weight
        rate += adjusted * share
        rows.append(
            {
                "name": c.name,
                "unit_rate": unit,
                "net_adjustment_pct": net,
                "gross_adjustment_pct": sum(abs(a.percent) for a in c.adjustments),
                "adjusted_rate": adjusted,
                "weight": share,
            }
        )
        steps.append(
            f"{c.name}: {_m(c.price)} / {c.area:g} = {_m(unit)} per {p.area_unit}; "
            f"net adjustment {net:+g}% -> {_m(adjusted)}; weight {share:.1%}"
        )
    value = rate * p.subject_area
    steps.append(f"Reconciled rate = {_m(rate)} per {p.area_unit}")
    steps.append(f"Value = {_m(rate)} x {p.subject_area:g} = {_m(value)}")
    adjusted_rates = [r["adjusted_rate"] for r in rows]
    return {
        "value": value,
        "reconciled_rate": rate,
        "adjusted_rate_range": [min(adjusted_rates), max(adjusted_rates)],
        "comparables": rows,
        "steps": steps,
    }


class _Investment(BaseModel):
    purchasers_costs_pct: Pct = 0


def _net_of_costs(gross: float, costs_pct: float, steps: list[str]) -> float:
    if not costs_pct:
        return gross
    net = gross / (1 + costs_pct / 100)
    steps.append(f"Less purchaser's costs at {costs_pct:g}%: {_m(gross)} / {1 + costs_pct / 100:.4f} = {_m(net)}")
    return net


class DirectCapitalisation(_Investment):
    net_income: Money = Field(description="Annual net income after outgoings")
    cap_rate: Yield


def direct_capitalisation(p: DirectCapitalisation) -> dict:
    gross = p.net_income * yp_perpetuity(p.cap_rate)
    steps = [
        f"YP in perpetuity at {p.cap_rate:g}% = {yp_perpetuity(p.cap_rate):.4f}",
        f"{_m(p.net_income)} x {yp_perpetuity(p.cap_rate):.4f} = {_m(gross)}",
    ]
    return {"value": _net_of_costs(gross, p.purchasers_costs_pct, steps), "steps": steps}


class TermAndReversion(_Investment):
    passing_rent: Money = Field(description="Net annual rent now")
    market_rent: Money = Field(description="Net annual market rent at reversion")
    years_to_reversion: float = Field(gt=0, le=999)
    term_yield: Yield
    reversion_yield: Yield


def term_and_reversion(p: TermAndReversion) -> dict:
    yp_t = yp_term(p.term_yield, p.years_to_reversion)
    term = p.passing_rent * yp_t
    yp_r, deferral = yp_perpetuity(p.reversion_yield), pv(p.reversion_yield, p.years_to_reversion)
    reversion = p.market_rent * yp_r * deferral
    steps = [
        f"Term: {_m(p.passing_rent)} x YP {p.years_to_reversion:g} yrs at {p.term_yield:g}% ({yp_t:.4f}) = {_m(term)}",
        f"Reversion: {_m(p.market_rent)} x YP perp at {p.reversion_yield:g}% ({yp_r:.4f}) "
        f"x PV {p.years_to_reversion:g} yrs at {p.reversion_yield:g}% ({deferral:.4f}) = {_m(reversion)}",
        f"Capital value = {_m(term)} + {_m(reversion)} = {_m(term + reversion)}",
    ]
    value = _net_of_costs(term + reversion, p.purchasers_costs_pct, steps)
    return {"value": value, "term_value": term, "reversion_value": reversion, "steps": steps}


class HardcoreLayer(_Investment):
    passing_rent: Money = Field(description="Net annual rent now (the hardcore)")
    market_rent: Money = Field(description="Net annual market rent; must be at least the passing rent")
    years_to_reversion: float = Field(gt=0, le=999)
    core_yield: Yield
    top_slice_yield: Yield

    @model_validator(mode="after")
    def _reversionary(self):
        if self.market_rent < self.passing_rent:
            raise ValueError("hardcore/layer here needs market rent >= passing rent; use term and reversion if over-rented")
        return self


def hardcore_layer(p: HardcoreLayer) -> dict:
    core = p.passing_rent * yp_perpetuity(p.core_yield)
    slice_rent = p.market_rent - p.passing_rent
    yp_s, deferral = yp_perpetuity(p.top_slice_yield), pv(p.top_slice_yield, p.years_to_reversion)
    top = slice_rent * yp_s * deferral
    steps = [
        f"Hardcore: {_m(p.passing_rent)} x YP perp at {p.core_yield:g}% ({yp_perpetuity(p.core_yield):.4f}) = {_m(core)}",
        f"Top slice: ({_m(p.market_rent)} - {_m(p.passing_rent)}) = {_m(slice_rent)} "
        f"x YP perp at {p.top_slice_yield:g}% ({yp_s:.4f}) x PV {p.years_to_reversion:g} yrs ({deferral:.4f}) = {_m(top)}",
        f"Capital value = {_m(core)} + {_m(top)} = {_m(core + top)}",
    ]
    value = _net_of_costs(core + top, p.purchasers_costs_pct, steps)
    return {"value": value, "core_value": core, "top_slice_value": top, "steps": steps}


class DepreciatedReplacementCost(BaseModel):
    gross_floor_area: float = Field(gt=0)
    cost_per_unit_area: Money
    other_costs: Money = Field(0, description="External works, fees etc.")
    age_years: float = Field(ge=0)
    useful_life_years: float = Field(gt=0)
    functional_obsolescence_pct: Pct = 0
    economic_obsolescence_pct: Pct = 0
    land_value: Money = 0


def depreciated_replacement_cost(p: DepreciatedReplacementCost) -> dict:
    grc = p.gross_floor_area * p.cost_per_unit_area + p.other_costs
    physical = min(p.age_years / p.useful_life_years, 1) * 100
    after = grc
    steps = [
        f"Gross replacement cost = {p.gross_floor_area:g} x {_m(p.cost_per_unit_area)} + {_m(p.other_costs)} = {_m(grc)}"
    ]
    for label, pct in (
        (f"physical deterioration, straight line {p.age_years:g}/{p.useful_life_years:g}", physical),
        ("functional obsolescence", p.functional_obsolescence_pct),
        ("economic obsolescence", p.economic_obsolescence_pct),
    ):
        if pct:
            before, after = after, after * (1 - pct / 100)
            steps.append(f"Less {label} at {pct:.2f}%: {_m(before)} -> {_m(after)}")
    value = after + p.land_value
    steps.append(f"Add land {_m(p.land_value)}: value = {_m(value)}")
    return {"value": value, "gross_replacement_cost": grc, "depreciated_cost": after, "steps": steps}


class Residual(BaseModel):
    gross_development_value: Money
    construction_cost: Money
    professional_fees_pct: Pct = Field(0, description="Percent of construction cost")
    contingency_pct: Pct = Field(0, description="Percent of construction cost plus fees")
    sales_costs_pct: Pct = Field(0, description="Percent of GDV")
    developers_profit_pct: Pct = Field(description="Percent of GDV")
    finance_rate_pct: Pct
    development_years: float = Field(gt=0, le=50)
    land_acquisition_costs_pct: Pct = 0


def residual(p: Residual) -> dict:
    fees = p.construction_cost * p.professional_fees_pct / 100
    contingency = (p.construction_cost + fees) * p.contingency_pct / 100
    build = p.construction_cost + fees + contingency
    i, n = 1 + p.finance_rate_pct / 100, p.development_years
    finance = build * (i ** (n / 2) - 1)
    sales = p.gross_development_value * p.sales_costs_pct / 100
    profit = p.gross_development_value * p.developers_profit_pct / 100
    remaining = p.gross_development_value - sales - profit - build - finance
    value = remaining * i**-n / (1 + p.land_acquisition_costs_pct / 100)
    steps = [
        f"Build cost = {_m(p.construction_cost)} + fees {_m(fees)} + contingency {_m(contingency)} = {_m(build)}",
        f"Finance on build at {p.finance_rate_pct:g}% over half of {n:g} yrs = {_m(finance)}",
        f"GDV {_m(p.gross_development_value)} - sales costs {_m(sales)} - profit {_m(profit)} "
        f"- build {_m(build)} - finance {_m(finance)} = {_m(remaining)}",
        f"Discounted {n:g} yrs at {p.finance_rate_pct:g}% and net of {p.land_acquisition_costs_pct:g}% acquisition costs = {_m(value)}",
    ]
    if value < 0:
        steps.append("Negative residual: the scheme is not viable on these inputs")
    return {"value": value, "steps": steps}
