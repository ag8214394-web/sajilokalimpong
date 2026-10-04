"""SQLite persistence for Sajilo. No demo identities or booking data are seeded."""
import os
import sqlite3
from pathlib import Path
from flask import g
from werkzeug.security import generate_password_hash

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.environ.get("SAJILO_DB_PATH", str(ROOT / ".data" / "sajilo.sqlite3")))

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


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=20000")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect()
    return g.db


def close_db(_error=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def initialize():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            description TEXT NOT NULL,
            icon TEXT NOT NULL,
            base_price REAL NOT NULL CHECK(base_price >= 0)
        );
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            mobile TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('customer','provider','admin')),
            status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected')),
            must_change_password INTEGER NOT NULL DEFAULT 0,
            auth_version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
        );
        CREATE TABLE IF NOT EXISTS provider_profiles (
            user_id INTEGER PRIMARY KEY REFERENCES users(id),
            category_id INTEGER NOT NULL REFERENCES categories(id),
            city TEXT NOT NULL,
            experience INTEGER NOT NULL CHECK(experience >= 0),
            bio TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL REFERENCES users(id),
            category_id INTEGER NOT NULL REFERENCES categories(id),
            provider_id INTEGER REFERENCES users(id),
            phone TEXT NOT NULL,
            address TEXT NOT NULL,
            city TEXT NOT NULL,
            scheduled_at TEXT NOT NULL,
            latitude REAL NOT NULL CHECK(latitude BETWEEN -90 AND 90),
            longitude REAL NOT NULL CHECK(longitude BETWEEN -180 AND 180),
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Pending'
                CHECK(status IN ('Pending','Approved','Accepted','Completed','Cancelled')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
        );
        CREATE INDEX IF NOT EXISTS bookings_customer_idx ON bookings(customer_id);
        CREATE INDEX IF NOT EXISTS bookings_provider_idx ON bookings(provider_id,status);
        CREATE TABLE IF NOT EXISTS login_attempts (
            key TEXT NOT NULL,
            attempted_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS login_attempts_key_idx ON login_attempts(key,attempted_at);
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """)
        if not conn.execute("SELECT 1 FROM settings WHERE key='initialized'").fetchone():
            conn.execute("BEGIN IMMEDIATE")
            for values in CATEGORIES:
                conn.execute(
                    "INSERT OR IGNORE INTO categories(name,description,icon,base_price) VALUES (?,?,?,?)",
                    values,
                )
            conn.execute("""
                INSERT OR IGNORE INTO users
                    (name,email,mobile,password_hash,role,status,must_change_password)
                VALUES (?,?,?,?,?,?,?)
            """, ("Sajilo Owner", "admin", "", generate_password_hash("ChangeMe123"), "admin", "approved", 1))
            conn.execute("INSERT OR IGNORE INTO settings VALUES ('initialized','1')")
            conn.commit()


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
                     WHERE p.category_id=c.id AND u.status='approved') AS provider_count
        FROM categories c ORDER BY c.id
    """).fetchall()
    return [dict(row) for row in rows]


def provider_record(provider_id, private=False):
    row = get_db().execute("""
        SELECT u.id,u.name,u.email,u.mobile,u.status,p.city,p.category_id,p.experience,p.bio,
               c.name AS category_name
        FROM users u JOIN provider_profiles p ON p.user_id=u.id
        JOIN categories c ON c.id=p.category_id WHERE u.id=?
    """, (provider_id,)).fetchone()
    if row is None:
        return None
    data = dict(row)
    if not private:
        data.pop("email")
        data.pop("mobile")
    return data


BOOKING_SELECT = """
    SELECT b.*, c.name AS category_name, u.name AS customer_name, p.name AS provider_name
    FROM bookings b JOIN categories c ON c.id=b.category_id
    JOIN users u ON u.id=b.customer_id LEFT JOIN users p ON p.id=b.provider_id
"""


def booking_record(booking_id):
    row = get_db().execute(BOOKING_SELECT + " WHERE b.id=?", (booking_id,)).fetchone()
    if row is None:
        return None
    return booking_data(row)


def booking_data(row):
    data = dict(row)
    data.pop("customer_id", None)
    data["reference"] = f"SJL-{data['id']:05d}"
    return data