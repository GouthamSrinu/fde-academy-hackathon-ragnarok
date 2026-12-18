"""The payable calculator against the key's amounts and the rule boundaries. Run:  pytest tests/"""
import json
import os
import sys
from datetime import date

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

import access  # noqa: E402
from rules import tables  # noqa: E402
from rules.payable import compute_payable, months_between, rupees  # noqa: E402

DB = os.path.join(ROOT, "data", "database", "lanesure_claims.db")
KEY = {r["id"]: r["expect"] for r in map(json.loads, open(os.path.join(ROOT, "scenarios", "key.jsonl")))}


@pytest.fixture(scope="module")
def view():
    return access.scoped_db(DB, "claims_executive", "ST-003")


@pytest.mark.parametrize("scenario,claim", [
    ("B4", "CL-26-0004802"), ("B5", "CL-26-0001231"), ("B6", "CL-26-0002389"), ("B7", "CL-26-0004501"),
    ("D5", "CL-26-0002263"), ("D6b", "CL-26-0001847"), ("E1a", "CL-26-0003895")])
def test_scenario_amounts(view, scenario, claim):
    assert compute_payable(claim, view)["value"] == KEY[scenario]["amount"]


def test_customer_cannot_compute_someone_elses_claim():
    other = access.scoped_db(DB, "customer", "CU-10967")
    assert compute_payable("CL-26-0004802", other) is None


@pytest.mark.parametrize("months,percent", [(6, 0), (7, 5), (12, 5), (13, 10), (60, 35), (61, 40), (120, 40), (121, 50)])
def test_metal_age_bands(months, percent):
    assert tables.depreciation_percent("metal", "v4", months) == percent


def test_completed_months():
    assert months_between(date(2024, 3, 15), date(2024, 9, 14)) == 5
    assert months_between(date(2024, 3, 15), date(2024, 9, 15)) == 6


def test_wording_goes_by_policy_start():
    assert [tables.wording_for(d) for d in (date(2026, 9, 30), date(2026, 10, 1), date(2026, 12, 14),
                                            date(2026, 12, 15))] == ["v3", "v4", "v4", "v5"]


def test_indian_digit_grouping():
    assert (rupees(274000), rupees(1500), rupees(500), rupees(10000000)) == ("₹2,74,000", "₹1,500", "₹500", "₹1,00,00,000")
