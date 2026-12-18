"""Rates and limits, transcribed from the policy wordings (files 02, 01, 15) and the add-on wording (file 03).
Nothing here comes from outside the kit."""
from datetime import date

WORDINGS = {
    "v3": {"file": "02_Policy_Wording_Private_Car_v3.pdf", "plastic": 50, "deductible": (1000, 2000), "consumables_cap": None},
    "v4": {"file": "01_Policy_Wording_Private_Car_v4.pdf", "plastic": 40, "deductible": (1500, 2500), "consumables_cap": None},
    "v5": {"file": "15_Policy_Wording_Private_Car_v5.pdf", "plastic": 40, "deductible": (1500, 2500), "consumables_cap": 5000},  # C4A
}
V4_FROM = date(2026, 10, 1)   # v4 clause A1 and A2: by the policy's start date, not the date of loss
V5_FROM = date(2026, 12, 15)  # v5 clause A1

ADDON_FILE = "03_Addon_Covers_Wording.pdf"
ENGINE_CC_BAND = 1500          # Schedule B
TOTAL_LOSS_PERCENT = 75        # clause C7
ZERO_DEP_CLAIMS_PER_YEAR = 2   # add-on clause N3
ZERO_DEP_MAX_CAR_MONTHS = 60   # add-on clause N4

# Schedule A, metal parts: (car age not exceeding this many completed months, percent)
METAL_BY_AGE = ((6, 0), (12, 5), (24, 10), (36, 15), (48, 25), (60, 35), (120, 40))
METAL_OLDEST = 50


def wording_for(policy_start):
    return "v5" if policy_start >= V5_FROM else "v4" if policy_start >= V4_FROM else "v3"


def depreciation_percent(material, version, car_months):
    """Schedule A. Returns None for a material the schedule does not list."""
    if material == "metal":
        return next((pct for limit, pct in METAL_BY_AGE if car_months <= limit), METAL_OLDEST)
    if material in ("plastic", "rubber", "nylon"):
        return WORDINGS[version]["plastic"]
    return {"tyre": 50, "tube": 50, "battery": 50, "fibreglass": 30, "glass": 0}.get(material)
