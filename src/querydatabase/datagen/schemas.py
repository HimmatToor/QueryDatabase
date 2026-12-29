"""Procedural synthetic schemas: one domain per schema, structure and names from a seed.

Each schema has dimension tables (some small), fact tables with skewed foreign keys,
and sometimes a child table of a fact (order lines, readings). Column names come
from per-schema synonym choices so models cannot memorise one naming style.

Data is generated inside Postgres from hashint8extended(row, salt), so a schema is
reproducible from its seed with no client-side data and no dependence on random().
"""

import random
from dataclasses import dataclass, field
from typing import Literal

Kind = Literal["int", "bigint", "numeric", "text", "date", "timestamp", "bool"]

# domain -> (dimension nouns, fact nouns, child-of-fact nouns)
DOMAINS: dict[str, tuple[list[str], list[str], list[str]]] = {
    "commerce": (
        ["customer", "product", "store", "supplier", "brand"],
        ["purchase", "refund", "cart"],
        ["purchase_line"],
    ),
    "logistics": (
        ["depot", "carrier", "vehicle", "route", "client"],
        ["shipment", "pickup", "delivery"],
        ["parcel"],
    ),
    "clinic": (
        ["patient", "doctor", "ward", "insurer", "drug"],
        ["visit", "admission", "prescription"],
        ["dose"],
    ),
    "billing": (
        ["account", "plan", "region", "agent", "currency"],
        ["invoice", "charge", "credit_note"],
        ["invoice_item"],
    ),
    "hr": (
        ["employee", "department", "office", "manager", "job_grade"],
        ["leave_request", "payroll_run", "review"],
        ["payslip_line"],
    ),
    "inventory": (
        ["warehouse", "sku", "vendor", "bin", "category"],
        ["stock_move", "count_session", "adjustment"],
        ["move_line"],
    ),
    "education": (
        ["student", "course", "teacher", "campus", "program"],
        ["enrollment", "exam_attempt", "assignment"],
        ["answer"],
    ),
    "ticketing": (
        ["requester", "team", "product_area", "agent", "sla_policy"],
        ["ticket", "escalation", "survey"],
        ["ticket_comment"],
    ),
    "telemetry": (
        ["device", "site", "firmware", "operator", "sensor_model"],
        ["reading_batch", "alert", "maintenance"],
        ["reading"],
    ),
    "banking": (
        ["holder", "branch", "card", "merchant", "officer"],
        ["transfer", "card_payment", "loan"],
        ["installment"],
    ),
    "social": (
        ["member", "community", "topic", "badge", "moderator"],
        ["post", "reaction", "report"],
        ["mention"],
    ),
    "library": (
        ["patron", "title", "author", "branch_site", "publisher"],
        ["loan_record", "hold_request", "fine"],
        ["renewal"],
    ),
    "hotel": (
        ["guest", "property", "room_type", "channel", "rate_plan"],
        ["booking", "stay", "folio"],
        ["folio_charge"],
    ),
    "airline": (
        ["passenger", "airport", "aircraft", "fare_class", "crew"],
        ["flight_leg", "reservation", "baggage_claim"],
        ["segment"],
    ),
    "restaurant": (
        ["diner", "venue", "dish", "chef", "supplier_co"],
        ["tab", "reservation_slot", "delivery_order"],
        ["tab_item"],
    ),
    "real_estate": (
        ["listing_agent", "property_unit", "neighborhood", "buyer", "agency"],
        ["viewing", "offer", "lease"],
        ["rent_payment"],
    ),
    "insurance": (
        ["policyholder", "policy_type", "adjuster", "broker", "vehicle_model"],
        ["claim", "premium", "inspection"],
        ["claim_line"],
    ),
    "manufacturing": (
        ["machine", "plant", "part", "shift", "line_cell"],
        ["work_order", "defect", "downtime"],
        ["operation"],
    ),
    "energy": (
        ["meter", "substation", "tariff", "customer_site", "feeder"],
        ["meter_read", "outage", "bill_cycle"],
        ["interval_read"],
    ),
    "sports": (
        ["athlete", "club", "venue_site", "league", "coach"],
        ["fixture", "training_session", "transfer_deal"],
        ["match_event"],
    ),
    "streaming": (
        ["subscriber", "show", "genre", "studio", "device_type"],
        ["play_session", "subscription", "rating_event"],
        ["heartbeat"],
    ),
    "crm": (
        ["lead", "company", "sales_rep", "campaign", "territory"],
        ["opportunity", "activity", "quote"],
        ["quote_line"],
    ),
    "recruiting": (
        ["candidate", "job_post", "recruiter", "hiring_team", "source"],
        ["application", "interview", "offer_letter"],
        ["scorecard"],
    ),
    "agriculture": (
        ["farm", "field_plot", "crop", "machine_unit", "buyer_co"],
        ["harvest", "treatment", "sale_lot"],
        ["sample"],
    ),
}

SYNONYMS: dict[str, list[str]] = {
    "status": ["status", "state", "stage", "phase"],
    "category": ["category", "kind", "type_code", "segment", "class_code"],
    "created": ["created_at", "created_on", "opened_at", "recorded_at", "logged_at"],
    "closed": ["closed_at", "resolved_at", "completed_at", "ended_at"],
    "amount": ["amount", "total", "value", "cost", "gross"],
    "quantity": ["quantity", "units", "qty", "item_count"],
    "priority": ["priority", "severity", "level", "tier"],
    "score": ["score", "rating", "weight", "rank_value"],
    "flag": ["is_active", "enabled", "verified", "is_flagged"],
    "code": ["code", "ref", "external_ref", "handle"],
    "region": ["region_id", "area_id", "zone_id", "district_id"],
    "country": ["country_id", "market_id", "territory_id"],
    "note": ["note", "comment", "description", "memo"],
}
MAX_ROWS = 6_000_000
STATUS_WORDS = [
    "new",
    "open",
    "active",
    "pending",
    "approved",
    "closed",
    "cancelled",
    "archived",
    "failed",
    "done",
    "on_hold",
]


@dataclass(frozen=True)
class Column:
    name: str
    kind: Kind
    sql: str  # expression over g (row number) and u(salt) placeholders, rendered by load
    null_frac: float = 0.0
    references: str | None = None  # table name for foreign keys
    role: str = "attribute"  # key, fk, category, status, date, measure, code, flag, text


@dataclass(frozen=True)
class Table:
    name: str
    rows: int
    columns: tuple[Column, ...]
    indexes: tuple[tuple[str, ...], ...] = ()  # existing secondary indexes


@dataclass(frozen=True)
class Schema:
    name: str
    domain: str
    seed: int
    tables: tuple[Table, ...] = field(default_factory=tuple)

    def table(self, name: str) -> Table:
        return next(t for t in self.tables if t.name == name)


def _u(salt: int) -> str:
    """Uniform [0, 1) for row g, deterministic in (g, salt)."""
    return f"((hashint8extended(g::bigint, {salt}) & 9007199254740991)::float8 / 9007199254740992)"


class _Builder:
    def __init__(self, rng: random.Random, names: dict[str, str]) -> None:
        self.rng = rng
        self.names = names
        self.salt = rng.randrange(1, 1 << 30)

    def next_salt(self) -> int:
        self.salt += 7919
        return self.salt

    def u(self) -> str:
        return _u(self.next_salt())

    def nullable(self, column: Column, null_frac: float) -> Column:
        if null_frac <= 0:
            return column
        sql = f"CASE WHEN {self.u()} < {null_frac:.3f} THEN NULL ELSE {column.sql} END"
        return Column(column.name, column.kind, sql, null_frac, column.references, column.role)

    def fk(self, parent: Table, skew: float) -> Column:
        sql = f"1 + floor({parent.rows} * power({self.u()}, {skew:.2f}))::bigint"
        return Column(f"{parent.name}_id", "bigint", sql, references=parent.name, role="fk")

    def category(self, key: str, values: int, skew: float) -> Column:
        sql = f"floor({values} * power({self.u()}, {skew:.2f}))::int"
        return Column(self.names[key], "int", sql, role="category")

    def status(self) -> Column:
        words = self.rng.sample(STATUS_WORDS, self.rng.randint(4, 8))
        array = "ARRAY[" + ", ".join(f"'{w}'" for w in words) + "]"
        skew = self.rng.uniform(1.0, 3.0)
        sql = f"({array})[1 + floor({len(words)} * power({self.u()}, {skew:.2f}))::int]"
        return Column(self.names["status"], "text", sql, role="status")

    def date(self, key: str, years: int, recency: float, timestamp: bool) -> Column:
        span = years * 365
        offset = f"floor({span} * power({self.u()}, {recency:.2f}))"
        if timestamp:
            seconds = f"({offset} * 86400 + floor(86400 * {self.u()}))"
            sql = f"TIMESTAMP '2025-12-31 23:59:59' - {seconds} * INTERVAL '1 second'"
            return Column(self.names[key], "timestamp", sql, role="date")
        return Column(self.names[key], "date", f"DATE '2025-12-31' - {offset}::int", role="date")

    def measure(self, key: str, mu: float, sigma: float) -> Column:
        z = f"sqrt(-2 * ln(1 - {self.u()})) * cos(2 * pi() * {self.u()})"  # Box-Muller normal
        return Column(
            self.names[key],
            "numeric",
            f"round(exp({mu:.2f} + {sigma:.2f} * {z})::numeric, 2)",
            role="measure",
        )

    def small_int(self, key: str, low: int, high: int) -> Column:
        return Column(
            self.names[key],
            "int",
            f"{low} + floor({high - low + 1} * {self.u()})::int",
            role="category",
        )

    def correlated(self, base: Column, name: str, divisor: int, noise: float) -> Column:
        """Mostly a function of `base` (base / divisor), sometimes random: breaks independence."""
        random_value = f"floor(50 * {self.u()})::int"
        derived = f"({base.sql}) / {divisor}"
        sql = f"CASE WHEN {self.u()} < {noise:.2f} THEN {random_value} ELSE {derived} END"
        return Column(name, "int", sql, role="category")

    def code(self) -> Column:
        return Column(
            self.names["code"],
            "text",
            f"substr(md5(g::text || '{self.next_salt()}'), 1, 12)",
            role="code",
        )

    def flag(self) -> Column:
        return Column(
            self.names["flag"],
            "bool",
            f"{self.u()} < {self.rng.uniform(0.05, 0.6):.2f}",
            role="flag",
        )

    def note(self) -> Column:
        return Column(
            self.names["note"],
            "text",
            f"md5(g::text || '{self.next_salt()}') || md5(g::text)",
            role="text",
        )


def generate(domain: str, seed: int, scale: float = 1.0) -> Schema:
    """A schema for `domain`. `scale` shrinks row counts (tests use about 0.01)."""
    rng = random.Random(f"{domain}:{seed}")
    dims, facts, children = DOMAINS[domain]
    names = {key: rng.choice(options) for key, options in SYNONYMS.items()}
    b = _Builder(rng, names)

    def rows(low: float, high: float) -> int:
        return max(10, int(scale * 10 ** rng.uniform(low, high)))

    target_gb = rng.uniform(0.3, 1.5)
    tables: list[Table] = []
    dim_count = rng.randint(2, min(5, len(dims)))
    for i, noun in enumerate(dims[:dim_count]):
        small = i > 0 and rng.random() < 0.35
        n = rows(1.7, 3.3) if small else rows(3.5, 5.3)
        cols = [Column("id", "bigint", "g", role="key"), b.code()]
        if not small:
            region = b.category("region", rng.choice([20, 50, 200]), rng.uniform(1.0, 2.5))
            cols += [
                region,
                b.correlated(
                    region, names["country"], rng.choice([5, 10, 25]), rng.uniform(0.02, 0.2)
                ),
                b.category("category", rng.randint(3, 40), rng.uniform(1.0, 3.0)),
                b.date("created", rng.randint(2, 8), rng.uniform(0.5, 2.0), timestamp=False),
                b.measure("score", rng.uniform(0, 4), rng.uniform(0.3, 1.2)),
                b.flag(),
            ]
            if tables and rng.random() < 0.4:  # snowflake: refer to an earlier dimension
                cols.append(b.fk(rng.choice(tables), rng.uniform(1.0, 2.0)))
        tables.append(Table(noun, n, tuple(cols)))

    dimensions = list(tables)
    fact_count = rng.randint(1, min(3, len(facts)))
    for noun in facts[:fact_count]:
        parents = rng.sample(dimensions, rng.randint(1, min(3, len(dimensions))))
        cols = [Column("id", "bigint", "g", role="key")]
        cols += [b.fk(p, rng.uniform(1.0, 3.5)) for p in parents]
        cols += [
            b.status(),
            b.category("category", rng.randint(2, 25), rng.uniform(1.0, 2.5)),
            b.date(
                "created", rng.randint(1, 6), rng.uniform(1.0, 3.0), timestamp=rng.random() < 0.5
            ),
            b.nullable(b.date("closed", 1, 1.0, timestamp=False), rng.uniform(0.2, 0.8)),
            b.measure("amount", rng.uniform(2, 6), rng.uniform(0.5, 1.5)),
            b.small_int("priority", 1, rng.choice([3, 5, 10])),
        ]
        if rng.random() < 0.5:
            cols.append(b.nullable(b.note(), rng.uniform(0.0, 0.5)))
        indexes = tuple((c.name,) for c in cols if c.role == "fk" and rng.random() < 0.3)
        tables.append(Table(noun, rows(5.3, 6.4), tuple(cols), indexes))

    if rng.random() < 0.6:
        fact = tables[-1]
        dim = rng.choice(dimensions)
        cols = [
            Column("id", "bigint", "g", role="key"),
            Column(
                f"{fact.name}_id",
                "bigint",
                f"1 + (g - 1) % {fact.rows}",
                references=fact.name,
                role="fk",
            ),
            b.fk(dim, rng.uniform(1.0, 2.0)),
            b.small_int("quantity", 1, rng.choice([5, 20, 100])),
            b.measure("amount", rng.uniform(1, 4), rng.uniform(0.3, 1.0)),
        ]
        tables.append(
            Table(
                children[0],
                min(int(fact.rows * rng.uniform(1.5, 3.0)), int(4e6 * scale) + 10),
                tuple(cols),
            )
        )

    # Scale fact and child tables so the schema lands near its size target.
    # Estimate is within about 10% of the loaded size (checked on syn_banking).
    def gigabytes(group: list[Table]) -> float:
        return sum(t.rows * (32 + 12 * len(t.columns)) for t in group) / 1e9

    if scale == 1.0:
        others = [t for t in tables if t not in dimensions]
        factor = max(target_gb - gigabytes(dimensions), 0.05) / gigabytes(others)
        tables = [
            t
            if t in dimensions
            else Table(t.name, min(MAX_ROWS, max(1000, int(t.rows * factor))), t.columns, t.indexes)
            for t in tables
        ]
        tables = _fix_fact_references(tables)
    return Schema(name=f"syn_{domain}", domain=domain, seed=seed, tables=tuple(tables))


def _fix_fact_references(tables: list[Table]) -> list[Table]:
    """Child tables reference facts by row number; keep that in range after rescaling."""
    sizes = {t.name: t.rows for t in tables}
    fixed = []
    for t in tables:
        cols = tuple(
            Column(
                c.name,
                c.kind,
                f"1 + (g - 1) % {sizes[c.references]}",
                c.null_frac,
                c.references,
                c.role,
            )
            if c.references and c.sql.startswith("1 + (g - 1) %")
            else c
            for c in t.columns
        )
        fixed.append(Table(t.name, t.rows, cols, t.indexes))
    return fixed


def all_schemas(seed: int = 2026, scale: float = 1.0) -> list[Schema]:
    return [generate(domain, seed, scale) for domain in DOMAINS]
