"""PostgreSQL persistence for Sajilo. No demo identities or booking data are seeded.

The schema lives in schema.sql (applied to the development database; Publish carries it
to production). Startup only seeds the required service categories and the owner login.
"""
import os
import re
import psycopg
from pathlib import Path
from flask import g
from werkzeug.security import generate_password_hash

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_FILE = Path(__file__).with_name("schema.sql")
IntegrityError = psycopg.errors.IntegrityError
ID_TABLES = ("users", "bookings", "categories")

CATEGORIES = [
    ("Plumbing", "Leaking taps, blocked drains and everything in between.", "wrench", 500),
    ("Carpenter", "Furniture repairs, custom woodwork and fittings.", "hammer", 800),
    ("Electrician", "Safe wiring, light installations and electrical repairs.", "zap", 500),
    ("AC Repair", "Cooling, servicing and air conditioner installation.", "snowflake", 1000),
    ("Mechanic", "Reliable vehicle diagnostics, maintenance and repair.", "car", 700),
    ("Painting", "Fresh walls and careful finishes for your space.", "paintbrush", 1200),
    ("Home Cleaning", "A cleaner home, without the extra work.", "sparkles", 800),
    ("Appliance Repair", "Get your everyday appliances working again.", "settings", 600),
]


class Row(dict):
    """Dict row that also supports positional access, e.g. fetchone()[0]."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _row_factory(cursor):
    names = [column.name for column in cursor.description] if cursor.description else []
    return lambda values: Row(zip(names, values))


class Cursor:
    def __init__(self, cursor, lastrowid=None):
        self._cursor = cursor
        self.lastrowid = lastrowid

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    def __iter__(self):
        return iter(self._cursor)


class Connection:
    """Small sqlite-style wrapper: ? placeholders, lastrowid, `with db:` commits/rolls back."""

    def __init__(self, conn, close_on_exit=True):
        self._conn = conn
        self._close_on_exit = close_on_exit

    def execute(self, sql, params=()):
        statement = sql.strip()
        if statement.upper() == "BEGIN IMMEDIATE":
            # Serialise write transactions, as SQLite's BEGIN IMMEDIATE did.
            return Cursor(self._conn.execute("SELECT pg_advisory_xact_lock(727401)"))
        wants_id = re.match(r"INSERT\s+INTO\s+(\w+)", statement, re.I)
        wants_id = bool(wants_id and wants_id.group(1).lower() in ID_TABLES)
        if params:
            statement = statement.replace("%", "%%").replace("?", "%s")
        if wants_id:
            statement += " RETURNING id"
        cursor = self._conn.execute(statement, tuple(params) if params else None)
        if wants_id:
            return Cursor(cursor, cursor.fetchone()["id"])
        return Cursor(cursor)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, _exc, _tb):
        if exc_type is None:
            self._conn.commit()
        else:
            self._conn.rollback()
        if self._close_on_exit:
            self._conn.close()
        return False


def connect():
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL must be configured before starting Sajilo.")
    options = {}
    schema = os.environ.get("SAJILO_DB_SCHEMA")  # isolated schema, used by tests
    if schema:
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
            raise RuntimeError("Invalid SAJILO_DB_SCHEMA.")
        options["options"] = f"-c search_path={schema}"
    return Connection(psycopg.connect(url, row_factory=_row_factory, **options))


def get_db():
    if "db" not in g:
        g.db = connect()
        g.db._close_on_exit = False  # request-scoped; closed by close_db
    return g.db


def close_db(_error=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.rollback()
        conn.close()


def initialize():
    """Seed required reference data and the owner login. Schema comes from schema.sql."""
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(727402)")
        if conn.execute("SELECT 1 FROM settings WHERE key='initialized'").fetchone():
            seeded = True
        else:
            seeded = False
    if seeded:
        return backfill_phone_keys()
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(727402)")
        for values in CATEGORIES:
            conn.execute("INSERT INTO categories(name,description,icon,base_price) VALUES (?,?,?,?) "
                         "ON CONFLICT DO NOTHING", values)
        conn.execute("""
            INSERT INTO users(name,email,mobile,password_hash,role,status,must_change_password)
            VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING
        """, ("Sajilo Owner", "admin", "", generate_password_hash("ChangeMe123"), "admin", "approved", 1))
        conn.execute("INSERT INTO settings VALUES ('initialized','1') ON CONFLICT DO NOTHING")


def backfill_phone_keys():
    """Give accounts created before mobile login existed a normalised phone key (data only)."""
    from .security import phone_key
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(727403)")
        rows = conn.execute("SELECT id,mobile FROM users WHERE phone_key IS NULL AND role<>'admin'").fetchall()
        for row in rows:
            try:
                with conn._conn.transaction():
                    conn.execute("UPDATE users SET phone_key=? WHERE id=?", (phone_key(row["mobile"]), row["id"]))
            except IntegrityError:
                pass  # duplicate mobile on same role: that account keeps signing in with email


def public_user(row):
    if row is None:
        return None
    return {
        "id": row["id"], "name": row["name"], "email": row["email"],
        "mobile": row["mobile"], "role": row["role"], "status": row["status"],
        "must_change_password": bool(row["must_change_password"]),
    }


def categories():
    rows = get_db().execute("""
        SELECT c.*, (SELECT COUNT(*) FROM provider_profiles p JOIN users u ON u.id=p.user_id
                     WHERE p.category_id=c.id AND u.status='approved') AS provider_count,
               (SELECT version FROM category_images i WHERE i.category_id=c.id) AS image_version
        FROM categories c ORDER BY c.id
    """).fetchall()
    return [dict(row) for row in rows]


def commission_for(db, provider_id):
    row = db.execute("""SELECT COALESCE(p.commission_percent,(SELECT value::float FROM settings WHERE key='commission_percent'),0) AS pct
                         FROM provider_profiles p WHERE p.user_id=?""", (provider_id,)).fetchone()
    return row["pct"] if row else 0


def membership_fees():
    rows = get_db().execute("SELECT key,value FROM settings WHERE key IN ('membership_monthly_fee','membership_annual_fee')").fetchall()
    values = {row["key"]: float(row["value"]) for row in rows}
    return {"monthly": values.get("membership_monthly_fee"), "annual": values.get("membership_annual_fee")}


def provider_record(provider_id, private=False):
    row = get_db().execute("""
        SELECT u.id,u.name,u.email,u.mobile,u.status,p.city,p.category_id,p.experience,p.bio,
               c.name AS category_name,p.business_phone,
               (SELECT ROUND(AVG(rating)::numeric,1)::float FROM bookings WHERE provider_id=u.id AND rating IS NOT NULL) AS avg_rating,
               (SELECT COUNT(rating) FROM bookings WHERE provider_id=u.id) AS rating_count,
               (SELECT id FROM provider_photos WHERE user_id=u.id AND kind='profile' ORDER BY id DESC LIMIT 1) AS profile_photo,
               COALESCE((SELECT array_agg(id ORDER BY id) FROM provider_photos WHERE user_id=u.id AND kind='work'),'{}') AS work_photos,
               (SELECT expires_on FROM provider_memberships WHERE user_id=u.id ORDER BY expires_on DESC LIMIT 1) AS membership_expires,
               (SELECT plan FROM provider_memberships WHERE user_id=u.id ORDER BY expires_on DESC LIMIT 1) AS membership_plan,
               EXISTS(SELECT 1 FROM provider_memberships WHERE user_id=u.id
                      AND expires_on >= to_char(now() AT TIME ZONE 'Asia/Kolkata','YYYY-MM-DD')) AS membership_active,
               p.commission_percent AS commission_override,
               COALESCE(p.commission_percent, (SELECT value::float FROM settings WHERE key='commission_percent'), 0) AS commission_percent
        FROM users u JOIN provider_profiles p ON p.user_id=u.id
        JOIN categories c ON c.id=p.category_id WHERE u.id=?
    """, (provider_id,)).fetchone()
    if row is None:
        return None
    data = dict(row)
    if not private:
        data.pop("email")
        data.pop("mobile")
        data.pop("business_phone")
        data.pop("commission_override")
        data.pop("commission_percent")
    return data


BOOKING_SELECT = """
    SELECT b.*, c.name AS category_name, u.name AS customer_name,
           COALESCE(p.name,b.provider_name_snapshot) AS provider_name,
           COALESCE((SELECT SUM(r.amount_paise)::bigint FROM credit_redemptions r
                     WHERE r.booking_id=b.id AND r.status='reserved'),0) AS credit_reserved_paise,
           (SELECT l.short_url FROM booking_payment_links l WHERE l.booking_id=b.id
            ORDER BY l.created_at DESC,l.id DESC LIMIT 1) AS payment_link_url,
           (SELECT l.status FROM booking_payment_links l WHERE l.booking_id=b.id
            ORDER BY l.created_at DESC,l.id DESC LIMIT 1) AS payment_link_status,
           (SELECT l.razorpay_payment_id FROM booking_payment_links l WHERE l.booking_id=b.id
            ORDER BY l.created_at DESC,l.id DESC LIMIT 1) AS razorpay_payment_id
    FROM bookings b JOIN categories c ON c.id=b.category_id
    JOIN users u ON u.id=b.customer_id LEFT JOIN users p ON p.id=b.provider_id
"""


def booking_record(booking_id, keep_code=False):
    row = get_db().execute(BOOKING_SELECT + " WHERE b.id=?", (booking_id,)).fetchone()
    if row is None:
        return None
    return booking_data(row, keep_code)


def booking_data(row, keep_code=False):
    """The completion code is only included for the customer and the admin (keep_code)."""
    data = dict(row)
    code = data.pop("completion_code", None)
    data["code_issued"] = code is not None
    if keep_code:
        data["completion_code"] = code
    data.pop("customer_id", None)
    viewer = getattr(g, "user", None)
    if not viewer or viewer["role"] not in ("admin", "provider"):
        data.pop("commission_percent", None)
    if not viewer or viewer["role"] == "provider":
        data.pop("whatsapp_phone", None)
        data.pop("whatsapp_opt_in", None)
        data.pop("payment_link_url", None)
        data.pop("payment_link_status", None)
        data.pop("razorpay_payment_id", None)
    data["price_set"] = data["price"] is not None
    data["reference"] = f"SJL-{data['id']:05d}"
    return data