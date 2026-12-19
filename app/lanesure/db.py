"""The claims database: opened read-only, SELECT only, with the asking user's scope applied before a query runs.

Who may see what (hackathon/API.md, Motor Claims Manual section 9):
- customer: only rows linked to their own customer_id (or a claim a valid written authorisation lets them follow)
- claims_executive: every policy and claim; phone, email and bank numbers masked to the last four characters;
  no fraud flags
- claims_manager: everything
"""
import re
import sqlite3
import threading

from . import config, masking

ALLOWED_TABLES = {"customers", "policies", "claims", "claim_items", "surveys", "payments", "garages", "staff",
                  "grievances"}
HIDDEN_FOR_EXEC = {"fraud_flag"}
OPEN_STATUSES = ("intimated", "surveyed", "assessed", "approved", "referred")


class DB:
    def __init__(self, path=None):
        self.path = str(path or config.DB_PATH)
        uri = "file:" + self.path.replace("\\", "/") + "?mode=ro"
        self.conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("pragma query_only = on")
        self.lock = threading.Lock()

    def q(self, sql, params=()):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql, params=()):
        rows = self.q(sql, params)
        return rows[0] if rows else None

    # ------------------------------------------------------------ lookups (unmasked: internal use by rules)
    def claim(self, claim_no):
        return self.one("select * from claims where claim_no=?", (claim_no,))

    def policy(self, policy_no):
        return self.one("select * from policies where policy_no=?", (policy_no,))

    def customer(self, customer_id):
        return self.one("select * from customers where customer_id=?", (customer_id,))

    def staff(self, staff_id):
        return self.one("select * from staff where staff_id=?", (staff_id,))

    def garage(self, garage_id):
        return self.one("select * from garages where garage_id=?", (garage_id,))

    def items(self, claim_no):
        return self.q("select * from claim_items where claim_no=? order by item_id", (claim_no,))

    def surveys(self, claim_no):
        return self.q("select * from surveys where claim_no=? order by survey_date", (claim_no,))

    def payments(self, claim_no):
        return self.q("select * from payments where claim_no=? order by paid_on", (claim_no,))

    def grievances(self, claim_no):
        return self.q("select * from grievances where claim_no=? order by raised_on", (claim_no,))

    def claims_of_policy(self, policy_no):
        return self.q("select * from claims where policy_no=? order by intimation_date, claim_no", (policy_no,))

    def claims_of_customer(self, customer_id):
        return self.q("select c.* from claims c join policies p on p.policy_no=c.policy_no where p.customer_id=? "
                      "order by c.intimation_date, c.claim_no", (customer_id,))

    def policies_of_customer(self, customer_id):
        return self.q("select * from policies where customer_id=? order by start_date", (customer_id,))

    def owner_of_claim(self, claim_no):
        r = self.one("select p.customer_id from claims c join policies p on p.policy_no=c.policy_no "
                     "where c.claim_no=?", (claim_no,))
        return r["customer_id"] if r else None

    def owner_of_policy(self, policy_no):
        r = self.one("select customer_id from policies where policy_no=?", (policy_no,))
        return r["customer_id"] if r else None

    def exists(self, kind, value):
        table, col = {"claim": ("claims", "claim_no"), "policy": ("policies", "policy_no"),
                      "garage": ("garages", "garage_id"), "customer": ("customers", "customer_id"),
                      "staff": ("staff", "staff_id")}[kind]
        return self.one(f"select 1 as x from {table} where {col}=?", (value,)) is not None

    # ------------------------------------------------------------ masked views for a role
    def view(self, row, role):
        if row is None:
            return None
        out = masking.mask_row(row, role)
        if role != "claims_manager":
            for k in HIDDEN_FOR_EXEC:
                out.pop(k, None)
        return out

    # ------------------------------------------------------------ guarded free SQL (staff aggregates)
    def guarded_select(self, sql, role, limit=50):
        """Validate model-drafted SQL: one SELECT, known tables only, no hidden columns for the role, a LIMIT."""
        import sqlglot
        from sqlglot import exp
        if role == "customer":
            raise PermissionError("customers cannot run free queries")
        try:
            trees = sqlglot.parse(sql, read="sqlite")
        except Exception as e:
            raise ValueError(f"cannot parse SQL: {e}")
        if len(trees) != 1 or not isinstance(trees[0], exp.Select):
            raise ValueError("only a single SELECT is allowed")
        tree = trees[0]
        for node in tree.walk():
            if isinstance(node, (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command,
                                 exp.Attach if hasattr(exp, "Attach") else exp.Command)):
                raise ValueError("statement not allowed")
        tables = {t.name.lower() for t in tree.find_all(exp.Table)}
        if not tables or not tables <= ALLOWED_TABLES:
            raise ValueError(f"tables not allowed: {tables - ALLOWED_TABLES}")
        cols = {c.name.lower() for c in tree.find_all(exp.Column)}
        if role != "claims_manager" and cols & HIDDEN_FOR_EXEC:
            raise PermissionError("fraud flags are for claims managers only")
        if role != "claims_manager" and ({"phone", "email"} & cols) and "customers" in tables:
            pass  # values are masked below
        if not tree.args.get("limit"):
            tree = tree.limit(limit)
        final = tree.sql(dialect="sqlite")
        if re.search(r"\b(pragma|attach|insert|update|delete|drop|alter|create|replace)\b", final, re.I):
            raise ValueError("statement not allowed")
        rows = self.q(final)
        return final, [self.view(r, role) for r in rows]

    def schema_text(self):
        out = []
        for (name, sql) in self.conn.execute("select name, sql from sqlite_master where type='table'"):
            out.append(re.sub(r"\s+", " ", sql))
        return "\n".join(out)

    def distinct(self, table, col):
        return [r[col] for r in self.q(f"select distinct {col} from {table} where {col} is not null order by 1")]
