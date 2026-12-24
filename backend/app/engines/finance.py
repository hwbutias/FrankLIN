"""Deterministic corporate finance calculations. Percentages are given as percent."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

Rate = Annotated[float, Field(gt=-100, le=1000, description="Percent, e.g. 18 for 18%")]


def npv(rate: float, flows: list[float]) -> float:
    """flows[0] is at time 0, flows[t] at the end of period t."""
    return sum(cf / (1 + rate / 100) ** t for t, cf in enumerate(flows))


def irrs(flows: list[float]) -> list[float]:
    """Every IRR between -99% and 1000%, found by scanning for sign changes."""
    grid = [-99 + i * 0.5 for i in range(2199)]
    roots = []
    values = [npv(r, flows) for r in grid]
    for lo, hi, a, b in zip(grid, grid[1:], values, values[1:]):
        if a == 0:
            roots.append(lo)
        elif a * b < 0:
            for _ in range(80):
                mid = (lo + hi) / 2
                if npv(mid, flows) * a > 0:
                    lo = mid
                else:
                    hi = mid
            roots.append((lo + hi) / 2)
    return roots


class CashFlows(BaseModel):
    discount_rate: Rate
    cash_flows: list[float] = Field(min_length=2, max_length=600, description="Time 0 first (negative for an outlay)")


def npv_irr(p: CashFlows) -> dict:
    result = npv(p.discount_rate, p.cash_flows)
    found = irrs(p.cash_flows)
    notes = []
    if not found:
        notes.append("No IRR exists between -99% and 1000% for these cash flows")
    if len(found) > 1:
        notes.append("Several IRRs exist because the cash flows change sign more than once; rely on NPV")
    steps = [
        f"t={t}: {cf:,.2f} / (1 + {p.discount_rate:g}%)^{t} = {cf / (1 + p.discount_rate / 100) ** t:,.2f}"
        for t, cf in enumerate(p.cash_flows)
    ]
    return {"npv": result, "irr_pct": found, "notes": notes, "steps": [*steps, f"NPV = {result:,.2f}"]}


class Dcf(BaseModel):
    cash_flows: list[float] = Field(min_length=1, max_length=100, description="Net cash flow at the end of years 1, 2, ...")
    discount_rate: Rate
    terminal_method: Literal["growth", "exit_yield", "none"]
    terminal_growth: Rate | None = Field(None, description="Percent; for terminal_method=growth")
    exit_yield: Annotated[float, Field(gt=0, le=100)] | None = Field(None, description="Percent; for exit_yield")
    exit_income: float | None = Field(None, description="Income capitalised at exit; default is the final cash flow")
    net_debt: float | None = Field(None, description="Subtracted to give equity value")

    @model_validator(mode="after")
    def _terminal_inputs(self):
        if self.terminal_method == "growth":
            if self.terminal_growth is None:
                raise ValueError("terminal_growth is required")
            if self.terminal_growth >= self.discount_rate:
                raise ValueError("terminal growth must be below the discount rate")
        if self.terminal_method == "exit_yield" and self.exit_yield is None:
            raise ValueError("exit_yield is required")
        return self


def dcf(p: Dcf) -> dict:
    r, n = p.discount_rate / 100, len(p.cash_flows)
    present = [cf / (1 + r) ** t for t, cf in enumerate(p.cash_flows, 1)]
    steps = [
        f"Year {t}: {cf:,.2f} / (1 + {p.discount_rate:g}%)^{t} = {v:,.2f}"
        for t, (cf, v) in enumerate(zip(p.cash_flows, present), 1)
    ]
    terminal = 0.0
    if p.terminal_method == "growth":
        g = p.terminal_growth / 100
        terminal = p.cash_flows[-1] * (1 + g) / (r - g)
        steps.append(f"Terminal value = {p.cash_flows[-1]:,.2f} x (1 + {g:.2%}) / ({r:.2%} - {g:.2%}) = {terminal:,.2f}")
    elif p.terminal_method == "exit_yield":
        income = p.cash_flows[-1] if p.exit_income is None else p.exit_income
        terminal = income / (p.exit_yield / 100)
        steps.append(f"Exit value = {income:,.2f} / {p.exit_yield:g}% = {terminal:,.2f}")
    pv_terminal = terminal / (1 + r) ** n
    value = sum(present) + pv_terminal
    steps.append(f"PV of terminal value = {pv_terminal:,.2f}")
    steps.append(f"Value = {sum(present):,.2f} + {pv_terminal:,.2f} = {value:,.2f}")
    result = {"value": value, "pv_terminal": pv_terminal, "steps": steps}
    if value:
        result["terminal_share_pct"] = pv_terminal / value * 100
    if p.net_debt is not None:
        result["equity_value"] = value - p.net_debt
        steps.append(f"Equity value = {value:,.2f} - net debt {p.net_debt:,.2f} = {value - p.net_debt:,.2f}")
    return result


class Wacc(BaseModel):
    equity_value: float = Field(ge=0)
    debt_value: float = Field(ge=0)
    cost_of_equity: Rate
    pre_tax_cost_of_debt: Rate
    tax_rate: Annotated[float, Field(ge=0, le=100, description="Percent")]

    @model_validator(mode="after")
    def _capital(self):
        if self.equity_value + self.debt_value <= 0:
            raise ValueError("equity plus debt must be positive")
        return self


def wacc(p: Wacc) -> dict:
    we = p.equity_value / (p.equity_value + p.debt_value)
    after_tax = p.pre_tax_cost_of_debt * (1 - p.tax_rate / 100)
    value = we * p.cost_of_equity + (1 - we) * after_tax
    return {
        "wacc_pct": value,
        "steps": [
            f"Weights: equity {we:.2%}, debt {1 - we:.2%}",
            f"After-tax cost of debt = {p.pre_tax_cost_of_debt:g}% x (1 - {p.tax_rate:g}%) = {after_tax:.4f}%",
            f"WACC = {we:.4f} x {p.cost_of_equity:g}% + {1 - we:.4f} x {after_tax:.4f}% = {value:.4f}%",
        ],
    }
