"""Ghana tax rates come only from data/ghana_rates.json, never from a model's memory."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


@lru_cache
def register() -> dict:
    data = json.loads((Path(__file__).parent.parent / "data" / "ghana_rates.json").read_text())
    return {**data, "rates": {r["key"]: r for r in data["rates"]}}


def _provenance() -> dict:
    return {"rates_reviewed": register()["reviewed"], "warning": register()["warning"]}


class RateLookup(BaseModel):
    """No inputs: returns the whole register."""


def lookup_rates(_: RateLookup) -> dict:
    return {
        **_provenance(),
        "rates": list(register()["rates"].values()),
        "not_covered": "Anything not listed (e.g. SSNIT, PAYE, property rates) is not held. "
        "Say so and ask for a source; do not quote a rate from memory.",
    }


class IndirectTax(BaseModel):
    amount: float = Field(ge=0, description="GHS")
    basis: Literal["exclusive", "inclusive"] = Field(description="Whether amount already includes VAT and levies")


def indirect_tax(p: IndirectTax) -> dict:
    rates = {k: register()["rates"][k]["percent"] for k in ("vat", "nhil", "getfund")}
    total_rate = sum(rates.values())
    net = p.amount if p.basis == "exclusive" else p.amount / (1 + total_rate / 100)
    parts = {k: net * r / 100 for k, r in rates.items()}
    return {
        **_provenance(),
        "net": net,
        **parts,
        "total": net + sum(parts.values()),
        "steps": [f"Net price = {net:,.2f}"] + [f"{k.upper()} {rates[k]:g}% x {net:,.2f} = {v:,.2f}" for k, v in parts.items()],
    }


class StampDuty(BaseModel):
    consideration: float = Field(ge=0, description="GHS")


def stamp_duty(p: StampDuty) -> dict:
    rate = register()["rates"]["stamp_duty_conveyance"]
    bands = rate["bands"]
    index = next(i for i, b in enumerate(bands) if b["up_to"] is None or p.consideration <= b["up_to"])
    band = bands[index]
    # Spell the limits out: a model that is not told them makes them up.
    if band["up_to"] is None:
        limits = f"values above GHS {bands[index - 1]['up_to']:,}, with no upper limit"
    else:
        limits = f"values up to GHS {band['up_to']:,}"
    duty = p.consideration * band["percent"] / 100
    return {
        **_provenance(),
        "duty": duty,
        "note": rate["note"],
        "steps": [f"The {band['percent']}% rate applies to {limits}: {p.consideration:,.2f} x {band['percent']}% = {duty:,.2f}"],
    }
