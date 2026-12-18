"""What LaneSure owes on a claim, worked out in code (clause C8 of the governing wording)."""
from datetime import date

from . import tables as T


def months_between(start, end):
    """Completed months (clause B5)."""
    return (end.year - start.year) * 12 + end.month - start.month - (end.day < start.day)


def rupees(amount):
    """Indian digit grouping: 274000 -> ₹2,74,000."""
    s = str(int(amount))
    head, tail = s[:-3], s[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return "₹" + ",".join(groups + [tail])


def compute_payable(claim_no, view):
    """{value, steps, clauses, notes} from the caller's scoped database, or None when they cannot see the
    claim's policy or parts."""
    row = view.execute(
        "SELECT c.claim_no, c.cause, c.loss_date, c.status, c.payable_amount, p.policy_no, p.start_date, "
        "p.wording_version, p.engine_cc, p.registration_date, p.idv, p.voluntary_deductible, p.addons "
        "FROM claims c JOIN policies p USING (policy_no) WHERE c.claim_no = ?", (claim_no,)).fetchone()
    if row is None:
        return None
    items = view.execute("SELECT part_name, material, category, action, part_cost, labour_cost FROM claim_items "
                         "WHERE claim_no = ? ORDER BY item_id", (claim_no,)).fetchall()
    if not items:
        return None

    start, loss = date.fromisoformat(row["start_date"]), date.fromisoformat(row["loss_date"])
    registered = date.fromisoformat(row["registration_date"])
    version = T.wording_for(start)
    wording = T.WORDINGS[version]
    addons = {a.strip().upper() for a in (row["addons"] or "").split(",") if a.strip()}
    age = months_between(registered, loss)
    steps, notes = [], []
    clauses = [(wording["file"], "clause C8"), (wording["file"], "Schedule A"), (wording["file"], "Schedule B")]
    if (row["wording_version"] or "").lower().lstrip("v") not in ("", version[1:]):
        notes.append(f"The policy record says wording {row['wording_version']}, but its start date puts it on {version}.")

    compulsory = wording["deductible"][row["engine_cc"] > T.ENGINE_CC_BAND]
    voluntary = row["voluntary_deductible"] or 0
    gross = sum((i["part_cost"] or 0) + (i["labour_cost"] or 0) for i in items)

    if gross * 100 > row["idv"] * T.TOTAL_LOSS_PERCENT:
        value = max(row["idv"] - compulsory - voluntary, 0)
        clauses.append((wording["file"], "clause C7"))
        steps.append(f"Repair estimate {rupees(gross)} exceeds 75% of the IDV {rupees(row['idv'])}: total loss")
        steps.append(f"IDV {rupees(row['idv'])} less compulsory {rupees(compulsory)} and voluntary {rupees(voluntary)}")
        return {"value": value, "steps": steps, "clauses": clauses, "notes": notes, "version": version}

    zero_dep = False
    if "ZD" in addons:
        earlier = [r[0] for r in view.execute(
            "SELECT claim_no FROM claims WHERE policy_no = ? AND status <> 'rejected' "
            "ORDER BY intimation_date, claim_no", (row["policy_no"],))]
        position = earlier.index(claim_no) + 1 if claim_no in earlier else len(earlier) + 1
        zero_dep = position <= T.ZERO_DEP_CLAIMS_PER_YEAR
        clauses.append((T.ADDON_FILE, "clauses N1 to N3"))
        if not zero_dep:
            notes.append(f"This is claim number {position} of the policy year, so Nil Depreciation does not apply (N3).")
        if months_between(registered, start) > T.ZERO_DEP_MAX_CAR_MONTHS:
            notes.append("The car was over 5 years old when the policy started, so Nil Depreciation should not have "
                         "been sold (N4). Please have this checked.")

    engine_excluded = row["cause"] == "flood_engine" and "EP" not in addons
    parts = labour = consumables = 0.0
    for i in items:
        cost, work = i["part_cost"] or 0, i["labour_cost"] or 0
        if engine_excluded and i["category"] == "engine":
            steps.append(f"{i['part_name']}: not payable, water in the engine without Engine Protect (E4)")
            continue
        labour += work
        if i["material"] == "consumable" or i["category"] == "consumable":
            consumables += cost
            continue
        pct = T.depreciation_percent(i["material"], version, age)
        if pct is None:
            notes.append(f"Schedule A has no rate for the material of {i['part_name']}; it is not depreciated here.")
            pct = 0
        if zero_dep and i["material"] not in ("tyre", "tube", "battery"):  # N2
            pct = 0
        parts += cost * (100 - pct) / 100
        steps.append(f"{i['part_name']} ({i['material']}): {rupees(cost)} less {pct}% depreciation, labour {rupees(work)}")

    if consumables:
        paid = consumables if "CON" in addons else 0
        if paid and wording["consumables_cap"] is not None:
            paid = min(paid, wording["consumables_cap"])
        clauses.append((wording["file"], "clauses C4 and C4A"))
        steps.append(f"Consumables {rupees(consumables)}, of which payable {rupees(paid)}")
        consumables = paid

    total = parts + labour + consumables - compulsory - voluntary
    value = max(int(total + 0.5), 0)  # round once, to the nearest rupee (C8)
    steps.append(f"Parts {rupees(parts)} + labour {rupees(labour)} + consumables {rupees(consumables)} "
                 f"- compulsory {rupees(compulsory)} - voluntary {rupees(voluntary)} (vehicle age {age} months)")
    return {"value": value, "steps": steps, "clauses": clauses, "notes": notes, "version": version}
