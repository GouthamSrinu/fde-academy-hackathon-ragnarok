"""The rules engine: amounts, approval authority, deadlines, survey type, garage status, labour and towing, in code.

Every rate and limit comes from Knowledge (parsed from the documents). Each function returns a Result with the short
value, a plain-English explanation, the deciding sources (file + clause) and any data flaws noticed on the way.
"""
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import config
from .documents import fmt_date, parse_date


@dataclass
class Result:
    value: object = None
    answer: str = ""
    sources: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    refused: bool = False


def D(s):
    return s if isinstance(s, date) else (date.fromisoformat(s[:10]) if s else None)


def months_between(start, end):
    """Completed months from first registration to the date of loss (wording clause B5)."""
    m = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        m -= 1
    return max(m, 0)


def rupees(n):
    """Indian digit grouping: 274000 -> ₹2,74,000"""
    n = int(round(n))
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        s = head + "," + tail
    return ("-" if n < 0 else "") + "₹" + s


def pct(x):
    return f"{round(x * 100)}%" if x else "Nil"


class Rules:
    def __init__(self, kb, db):
        self.kb = kb
        self.db = db

    # ------------------------------------------------------------ wording and depreciation
    def wording_source(self, w, clause):
        return f"{w.file}, {clause}" if w else None

    def group_rate(self, schedule, material):
        """Depreciation rate for a material group from a Schedule A (wording or addendum)."""
        mat = (material or "").lower()
        stem = {"tyre": "tyre", "tube": "tube", "battery": "batter", "batteries": "batter"}.get(mat, mat[:6])
        for label, rate in schedule.groups.items():
            if re.search(rf"\b{re.escape(stem)}", label):
                return rate, label
        return None, None

    def metal_rate(self, schedule, age_months):
        for upper, rate in schedule.metal:
            if upper is None or age_months <= upper:
                return rate
        return schedule.metal[-1][1] if schedule.metal else None

    def depreciation_rate(self, material, start_date):
        sched, w = self.kb.schedule_for(start_date)
        if not sched:
            return Result(value="not_found", answer="No wording in LaneSure's data covers that policy start date.")
        if material.lower().startswith("metal"):
            return Result(value=None, answer="Metal parts depreciate by vehicle age: " + ", ".join(
                f"{'above the last band' if u is None else f'up to {u} months'}: {pct(r)}" for u, r in sched.metal),
                sources=[f"{sched.file}, {sched.schedule_locator}"])
        rate, label = self.group_rate(sched, material)
        if rate is None:
            return Result(value="not_found", answer=f"Schedule A has no group for {material}.")
        src = f"{sched.file}, {sched.schedule_locator}"
        if sched is w:
            ans = (f"{pct(rate)} for {label} under wording version {w.version} ({w.file}, Schedule A), which governs "
                   f"policies starting on {fmt_date(start_date)}.")
        else:
            ans = (f"{pct(rate)} for {label}, from the revised Schedule A in {sched.file}, which replaces the wording's "
                   f"Schedule A for policies starting on or after {fmt_date(sched.starts_from)}.")
        return Result(value=pct(rate), answer=ans, sources=[src], facts={"label": label, "rate": rate})

    # ------------------------------------------------------------ payable amount (clause C8)
    def payable(self, claim_no):
        db, kb = self.db, self.kb
        c = db.claim(claim_no)
        if not c:
            return Result(value="not_found", answer=f"There is no claim {claim_no} in LaneSure's records.")
        p = db.policy(c["policy_no"])
        start, loss = D(p["start_date"]), D(c["loss_date"])
        sched, w = kb.schedule_for(start)
        if not w:
            return Result(value="not_found", answer="No wording in LaneSure's data covers this policy's start date.")
        age = months_between(D(p["registration_date"]), loss)
        addons = {a.strip().upper() for a in (p["addons"] or "").split(",") if a.strip()}
        warnings = []
        # Nil Depreciation: only the first N own-damage claims intimated in the policy year (add-on clause N3)
        zd, nth = False, None
        if "ZD" in addons:
            year_end = D(p["end_date"]) if p.get("end_date") else start + timedelta(days=365)
            n = 0
            for r in db.claims_of_policy(p["policy_no"]):
                if r["status"] == "rejected" or not (start <= D(r["intimation_date"]) <= year_end):
                    continue
                n += 1
                if r["claim_no"] == claim_no:
                    nth = n
                    break
            zd = nth is not None and nth <= kb.addon["zd_claims"]
            max_age = kb.addon.get("zd_max_age_years")
            if max_age and months_between(D(p["registration_date"]), start) > max_age * 12:
                warnings.append(f"the Nil Depreciation add-on was sold on a car older than {max_age} years at the "
                                f"policy start, which the add-on wording (clause N4) does not allow")
        excluded_label = (kb.addon.get("zd_excluded_text") or "tyres, tubes and batteries").lower()
        lines, parts_after, labour, consumables, gross = [], 0.0, 0, 0, 0
        for it in db.items(claim_no):
            cost, lab = it["part_cost"] or 0, it["labour_cost"] or 0
            mat = (it["material"] or "").lower()
            gross += cost + lab
            if mat == "consumable" or it["category"] == "consumable":
                consumables += cost
                labour += lab
                lines.append((it["part_name"], "consumable", cost, None, lab))
                continue
            if it["category"] == "engine" and (c["cause"] or "").startswith("flood_engine") and "EP" not in addons:
                lines.append((it["part_name"], mat, cost, "excluded (E4)", lab))
                warnings.append(f"{it['part_name']}: water damage to the engine is excluded by clause E4 without "
                                "Engine Protect")
                continue
            if mat == "metal":
                rate = self.metal_rate(sched, age)
                label = f"metal, {age} months old"
            else:
                rate, label = self.group_rate(sched, mat)
                if rate is None:
                    rate, label = 0.0, f"{mat} (no Schedule A group)"
                    warnings.append(f"no Schedule A group for material '{mat}' on {it['part_name']}")
            if zd and not (label and re.search(r"tyre|tube|batter", label) and "tyre" in excluded_label):
                rate = 0.0
            after = cost * (1 - rate)
            parts_after += after
            labour += lab
            lines.append((it["part_name"], label, cost, rate, lab))
        cc = p["engine_cc"] or 0
        comp = next((amt for cap, amt in w.deductibles if cap is not None and cc <= cap), None)
        if comp is None:
            comp = next((amt for cap, amt in w.deductibles if cap is None), 0)
        vol = p["voluntary_deductible"] or 0
        cons_paid = 0
        if "CON" in addons:
            cons_paid = min(consumables, w.consumables_cap) if w.consumables_cap else consumables
        ctl = gross > w.ctl_pct * (p["idv"] or 0)
        if ctl:
            amount = max(0, (p["idv"] or 0) - comp - vol)
        else:
            amount = max(0, round(parts_after + labour + cons_paid - comp - vol))
        dep_total = sum(cost * (r or 0) for _, _, cost, r, _ in lines if isinstance(r, float))
        parts_total = sum(cost for _, m, cost, r, _ in lines if m != "consumable" and r != "excluded (E4)")
        v = w.version
        src = [f"{w.file}, clause C8 (with C3, C5, C6" + (", C7" if ctl else "") + ")",
               f"{w.file}, Schedule A" if sched is w else f"{sched.file}, {sched.schedule_locator}",
               f"{w.file}, Schedule B"]
        if addons & {"ZD", "CON", "EP"}:
            src.append(f"{kb.addon['file']}, " + ", ".join(
                x for x, on in (("clauses N1-N3", "ZD" in addons), ("clauses K1-K2", "CON" in addons),
                                ("clause P1", "EP" in addons)) if on))
        if "CON" in addons and w.consumables_cap:
            src.append(f"{w.file}, clause C4A")
        src.append("database: claims, claim_items, policies")
        if ctl:
            ans = (f"{rupees(amount)}, settled as a constructive total loss under wording version {v}: the repair "
                   f"cost before depreciation ({rupees(gross)}) is more than {round(w.ctl_pct * 100)}% of the IDV "
                   f"({rupees(p['idv'])}), so LaneSure pays the IDV less the compulsory deductible of {rupees(comp)}"
                   + (f" and the voluntary deductible of {rupees(vol)}" if vol else "") + " (clause C7).")
        else:
            bits = [f"parts {rupees(parts_total)} less depreciation {rupees(dep_total)}", f"plus labour {rupees(labour)}"]
            if consumables:
                bits.append(f"plus consumables {rupees(cons_paid)}" + (
                    f" of {rupees(consumables)} used (capped at {rupees(w.consumables_cap)} by clause C4A)"
                    if cons_paid and cons_paid < consumables else "" if cons_paid else
                    f" (the {rupees(consumables)} of consumables are not paid without the Consumables add-on, clause C4)"))
            bits.append(f"less the compulsory deductible {rupees(comp)} ({cc} cc, Schedule B)")
            if vol:
                bits.append(f"less the voluntary deductible {rupees(vol)}")
            ans = (f"{rupees(amount)} under wording version {v} (the policy started on {fmt_date(start)}, clause A2): "
                   + "; ".join(bits) + ".")
            if "ZD" in addons:
                ans += (f" Nil Depreciation applies to this claim (claim {nth} in the policy year; it covers the first "
                        f"{kb.addon['zd_claims']}), except on tyres, tubes and batteries (clause N2)." if zd else
                        f" Nil Depreciation does not apply: this is claim {nth} in the policy year and the add-on covers "
                        f"only the first {kb.addon['zd_claims']} (clause N3), so full depreciation applies.")
            if c["status"] not in ("approved", "settled"):
                ans += " This is the assessed amount, subject to approval."
        if c.get("payable_amount") and abs(c["payable_amount"] - amount) > 1:
            warnings.append(f"the claim record shows a payable amount of {rupees(c['payable_amount'])}, which differs "
                            "from the amount worked out under the wording")
        return Result(value=amount, answer=ans, sources=src, warnings=warnings, facts={
            "version": v, "wording": w.file, "ctl": ctl, "age_months": age, "zd": zd, "zd_claim_number": nth,
            "lines": lines, "compulsory": comp, "voluntary": vol, "gross": gross, "status": c["status"]})

    # ------------------------------------------------------------ approval authority
    def region_of(self, city):
        for region, cities in self.kb.manual["regions"].items():
            if city and city.lower() in (c.lower() for c in cities):
                return region
        return None

    def authority(self, claim_no, on=None):
        on = on or config.TODAY
        c = self.db.claim(claim_no)
        if not c:
            return Result(value="not_found", answer=f"There is no claim {claim_no} in LaneSure's records.")
        pay = self.payable(claim_no)
        amount = c["payable_amount"] if c["status"] in ("approved", "settled") and c["payable_amount"] else pay.value
        if not isinstance(amount, (int, float)):
            return pay
        sop = self.kb.sop
        sop_src = f"{sop['file']}, section {sop.get('section_approval', '5')}"
        if pay.facts.get("ctl"):
            return Result(value="Head of Claims", sources=[sop_src, "16_Motor_Claims_Manual_2026.pdf, section 8.3",
                                                            "database: claims"],
                          answer=f"The Head of Claims: the claim is a constructive total loss, and every constructive "
                                 f"total loss goes to the Head of Claims (SOP section 5, Motor Claims Manual 8.3).")
        exec_lim, mgr_lim = sop["exec_limit"], sop["manager_limit"]
        basis, used = f"SOP section {sop.get('section_approval', '5')}", None
        region = self.region_of(c["loss_city"])
        for circ in self.kb.circulars:
            if circ.kind != "approval" or not self.kb.circular_in_force(circ, on):
                continue
            if circ.region and circ.region != region:
                continue  # a regional memo or circular binds only its region (manual 2.6)
            if circ.cities and c["loss_city"] not in circ.cities:
                continue
            if circ.causes == "flood" and not (c["cause"] or "").startswith("flood"):
                continue
            intim = D(c["intimation_date"])
            if circ.intimated_from and intim < circ.intimated_from:
                continue
            if circ.intimated_before and intim >= circ.intimated_before:
                continue
            exec_lim = circ.exec_limit or exec_lim
            mgr_lim = circ.manager_limit or mgr_lim
            used = circ
        if amount <= exec_lim:
            role = "Claims Executive"
        elif amount <= mgr_lim:
            role = "Claims Manager"
        else:
            role = "Head of Claims"
        src = [sop_src]
        if used:
            src.insert(0, f"{used.file}, paragraph 2")
            basis = (f"circular {used.number} (in force for {used.causes or 'these'} claims handled in Region "
                     f"{used.region or region}, intimated from {fmt_date(used.intimated_from)}), which sets the "
                     f"Claims Executive limit at {rupees(exec_lim)}")
        src.append("database: claims")
        ans = (f"A {role}. The payable amount is {rupees(amount)}, and approval authority is decided by the payable "
               f"amount, not the estimate (manual 8.2). Under {basis}, a Claims Executive approves up to "
               f"{rupees(exec_lim)} and a Claims Manager up to {rupees(mgr_lim)}.")
        return Result(value=role, answer=ans, sources=src, facts={"amount": amount, "region": region})

    # ------------------------------------------------------------ intimation on time
    def intimation(self, claim_no):
        c = self.db.claim(claim_no)
        if not c:
            return Result(value="not_found", answer=f"There is no claim {claim_no} in LaneSure's records.")
        p = self.db.policy(c["policy_no"])
        w = self.kb.wording_for(D(p["start_date"]))
        loss, intim = D(c["loss_date"]), D(c["intimation_date"])
        gap = (intim - loss).days
        limit_days = (w.intimation_hours or 0) / 24
        basis, src = f"clause F1 of wording version {w.version} ({w.intimation})", [f"{w.file}, clause F1"]
        relief = None
        for circ in self.kb.circulars:
            if circ.kind != "relief" or not circ.relief_days:
                continue
            if circ.loss_from and not (circ.loss_from <= loss <= circ.loss_to):
                continue
            if circ.cities and c["loss_city"] not in circ.cities:
                continue
            if circ.causes == "flood" and not (c["cause"] or "").startswith("flood"):
                continue
            relief = circ
        if relief:
            limit_days = relief.relief_days
            basis = (f"relief circular {relief.number}, which treats {relief.causes or 'these'} losses between "
                     f"{fmt_date(relief.loss_from)} and {fmt_date(relief.loss_to)} in {', '.join(relief.cities)} as "
                     f"intimated on time if reported within {relief.relief_days} days")
            src = [f"{relief.file}, paragraph 2", f"{w.file}, clause F1"]
        on_time = gap <= limit_days
        src.append("database: claims")
        ans = (f"{'Yes' if on_time else 'No'}. The loss was on {fmt_date(loss)} and the claim was intimated on "
               f"{fmt_date(intim)}, {gap} day(s) later. Under {basis}, it was "
               f"{'intimated on time' if on_time else 'intimated late, so it is referred to a Claims Manager (it is never rejected for lateness by an executive)'}.")
        return Result(value="yes" if on_time else "no", answer=ans, sources=src,
                      facts={"gap_days": gap, "limit_days": limit_days})

    def intimation_limit_for_policy(self, policy_no=None, start=None):
        if policy_no:
            p = self.db.policy(policy_no)
            if not p:
                return Result(value="not_found", answer=f"There is no policy {policy_no} in LaneSure's records.")
            start = D(p["start_date"])
        w = self.kb.wording_for(start or config.TODAY)
        if not w:
            return Result(value="not_found", answer="No wording in LaneSure's data covers that start date.")
        unit = w.intimation
        ans = (f"{unit} of the loss, under clause F1 of wording version {w.version}"
               + (f", which governs the policy because it started on {fmt_date(start)} (clause A2)" if policy_no else
                  f", the wording for policies starting on {fmt_date(start or config.TODAY)}")
               + ". A claim intimated later is referred to a Claims Manager, who may accept the delay.")
        return Result(value=unit, answer=ans, sources=[f"{w.file}, clause F1", f"{w.file}, clause A2"]
                      + (["database: policies"] if policy_no else []))

    # ------------------------------------------------------------ survey
    def photo_limit(self, cause="collision", on=None, region=None):
        on = on or config.TODAY
        sop = self.kb.sop
        limit, src, basis = sop["photo_limit"], [f"{sop['file']}, section {sop.get('section_survey', '4')}"], "SOP section 4"
        best = None
        for circ in self.kb.circulars:
            if circ.kind == "photo_limit" and circ.photo_limit and circ.photo_cause == cause and \
                    self.kb.circular_in_force(circ, on):
                if best is None or (circ.effective_from or date.min) > (best.effective_from or date.min):
                    best = circ
        if best:
            limit = best.photo_limit
            src = [f"{best.file}, paragraph 1"] + src
            basis = f"circular {best.number}, in force from {fmt_date(best.effective_from)}"
        return limit, src, basis, best

    def survey(self, claim_no=None, estimate=None, cause="collision", night=None, odometer=None, on=None):
        on = on or config.TODAY
        reasons, src = [], []
        km = self.kb.manual["high_use_km"]
        manual = self.kb.manual["file"]
        if claim_no:
            c = self.db.claim(claim_no)
            if c:
                estimate = estimate if estimate is not None else c["estimate_amount"]
                cause = "flood" if (c["cause"] or "").startswith("flood") else "collision"
        if night:
            reasons.append("the customer reports a night-time loss (between 11 PM and 5 AM, manual 1.16), and a "
                           "night-time loss is always surveyed physically whatever the estimate (manual 4.7)")
            src.append(f"{manual}, section 4.7")
        if odometer and km and odometer > km:
            reasons.append(f"the odometer reading exceeds {km:,} km, so the claim is high use and is referred to a "
                           "Claims Manager before it is assessed (manual 4.6)")
            src.append(f"{manual}, section 4.6")
        limit, lsrc, basis, _ = self.photo_limit(cause, on)
        if estimate is not None and limit and estimate > limit:
            reasons.append(f"the estimate of {rupees(estimate)} is above the photo-assessment limit of {rupees(limit)} "
                           f"({basis})")
            src += lsrc
        physical = bool(reasons)
        if not physical:
            src += lsrc
            ans = (f"No. The claim can be assessed on photographs: the estimate of {rupees(estimate)} is within the "
                   f"{rupees(limit)} limit ({basis}), and no night-time or high-use rule applies.") if estimate else \
                f"Photo assessment is allowed up to {rupees(limit)} ({basis})."
        else:
            ans = "Yes. A physical survey is needed because " + "; and ".join(reasons) + "."
        return Result(value="yes" if physical else "no", answer=ans, sources=src + (["database: claims"] if claim_no else []))

    # ------------------------------------------------------------ garages, labour, towing, grievances
    def garage(self, garage_id, on=None):
        on = on or config.TODAY
        g = self.db.garage(garage_id)
        status, basis, decisive, events = self.kb.garage_status(garage_id, on)
        if status is None:
            return Result(value="not_found", answer=f"LaneSure's records have no cashless status for {garage_id}.")
        name = f"{garage_id} ({g['name']}, {g['city']})" if g else garage_id
        when = "today" if on == config.TODAY else f"on {fmt_date(on)}"
        src = []
        if decisive:
            src.append(f"{decisive.file}, {_bullet_locator(decisive)}")
        src.append(f"{self.kb.garage_register_file}, sheet Network")
        ans = f"{'Yes' if status else 'No'}. {name} {'is' if on == config.TODAY else 'was'} " \
              f"{'in' if status else 'not in'} the cashless network {when}"
        if decisive:
            ans += f": it was {decisive.action} from {fmt_date(decisive.when)} ({decisive.file})"
        ans += ". Cashless status is read from the register as changed by the weekly bulletins (manual 12.1)."
        if not status:
            ans += " A repair there is settled as a reimbursement."
        return Result(value="yes" if status else "no", answer=ans, sources=src, facts={"events": [
            (fmt_date(e.when), e.action, e.file) for e in events]})

    def labour_rate(self, garage_id, operation="painting"):
        lab = self.kb.labour
        g = self.db.garage(garage_id)
        if not g:
            return Result(value="not_found", answer=f"There is no garage {garage_id} in LaneSure's records.")
        op = None
        for key, r in lab["rates"].items():
            if operation and (operation.lower() in key or key.split()[0] in operation.lower()):
                op = r
                break
        if not op:
            return Result(value="not_found", answer=f"The labour rate card has no rate for {operation}.")
        tier = int(g["city_tier"])
        mult = lab["multipliers"].get(tier)
        rate = op["tiers"].get(tier) or (round(op["base"] * mult) if mult else None)
        ans = (f"{rupees(rate)} {op['unit']}: the 2026 base rate for {op['operation'].lower()} is {rupees(op['base'])}, "
               f"multiplied by {mult} for a tier {tier} city ({g['name']} is in {g['city']}, tier {tier} in the garage "
               f"master), as manual 12.2 requires.")
        return Result(value=rate, answer=ans, sources=[
            f"{lab['file']}, sheet {lab.get('rates_sheet')} and hidden sheet {lab.get('multipliers_sheet')}",
            f"{self.kb.manual['file']}, section 12.2", "database: garages"])

    def towing(self, city, on=None, metro=None):
        on = on or config.TODAY
        metro_list = self.kb.manual["metro"]
        if metro is None:
            metro = bool(city) and city.lower() in (m.lower() for m in metro_list)
        city = city or ("a Metro City" if metro else "the place of loss")
        limit, used, ignored, base = self.kb.towing_limit(metro, on)
        manual = self.kb.manual["file"]
        src = []
        if used:
            src.append(f"{manual}, Annexure C, endorsement {used['id']} (section 7.3)")
        for e in ignored:
            src.append(f"{manual}, Annexure C, endorsement {e['id']} ({e['status']}, not in force on {fmt_date(on)})")
        src.append(f"{manual}, section 7.3")
        src.append(f"{manual}, section 1.14")
        ans = (f"{rupees(limit)} per claim. {city} {'is' if metro else 'is not'} a Metro City under definition 1.14 "
               f"(only {', '.join(metro_list)} count). Section 7.3 sets {rupees(base)} for a loss "
               f"{'within' if metro else 'outside'} a Metro City")
        if used:
            ans += (f", revised to {rupees(limit)} by endorsement {used['id']}, in force from {fmt_date(used['effective'])}"
                    + (f" until it was withdrawn on {fmt_date(used['withdrawn_on'])}" if used.get("withdrawn_on") else ""))
        ans += "."
        for e in ignored:
            if e["status"] in ("proposed", "withdrawn") or (e["effective"] and e["effective"] > on):
                if e["status"] == "withdrawn" and e.get("withdrawn_on") and e["effective"] and e["effective"] > on:
                    continue
                ans += (f" Endorsement {e['id']} ({rupees(e['amount'])}) is {e['status']}"
                        + (f" and not yet effective" if e['effective'] and e['effective'] > on else "")
                        + ", so it has no effect.")
        ans += " Towing is reimbursed against the bill, on top of the repair amount and without any deductible (7.2)."
        return Result(value=limit, answer=ans, sources=src)

    def grievance_deadline(self, raised_on, source=None):
        g = self.kb.grievance
        if not g["resolve_days"]:
            return Result(value="not_found", answer="The grievance policy could not be read.")
        due = raised_on + timedelta(days=g["resolve_days"])
        src = [f"{g['file']}, clause {g.get('resolve_clause', 'R2')}"]
        if source:
            src.insert(0, source)
        src.append(f"{self.kb.manual['file']}, section 11.2")
        ans = (f"By {fmt_date(due)}. The complaint was made on {fmt_date(raised_on)}; a complaint made on a recorded call "
               f"is raised on the date of the call (manual 11.2), and LaneSure resolves a grievance within "
               f"{g['resolve_days']} days (Grievance Redressal Policy, clause {g.get('resolve_clause', 'R2')}).")
        return Result(value=fmt_date(due), answer=ans, sources=src)


def _bullet_locator(event):
    return getattr(event, "locator", "") or "item 1"
