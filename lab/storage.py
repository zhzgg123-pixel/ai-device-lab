"""SQLite persistence, migrations, and generic demo seed data."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .settings import DB, ROOT, dump, init_dirs, now, uid

MIGRATIONS = ROOT / "lab" / "migrations"


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("ascii"), n=2**14, r=8, p=1)
    return f"{salt}.{dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    if "." not in stored:
        return False
    salt = stored.split(".", 1)[0]
    return hmac.compare_digest(hash_password(password, salt), stored)


@contextmanager
def db(write: bool = False):
    DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB, timeout=15, isolation_level=None if write else "")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    try:
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        if write:
            conn.execute("COMMIT")
    except Exception:
        if write and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def one(conn: sqlite3.Connection, sql: str, args=()):
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row is not None else None


def rows(conn: sqlite3.Connection, sql: str, args=()):
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def insert(conn: sqlite3.Connection, table: str, **values):
    cols = ", ".join(values.keys())
    marks = ", ".join("?" for _ in values)
    conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(values.values()))


def change(conn: sqlite3.Connection, table: str, key: str, **values):
    sets = ", ".join(f"{k}=?" for k in values.keys())
    conn.execute(f"UPDATE {table} SET {sets} WHERE id=?", (*values.values(), key))


def event(conn: sqlite3.Connection, task_id: str, kind: str, title: str, detail: str = "", **extra):
    insert(
        conn,
        "events",
        task=task_id,
        created=now(),
        type=kind,
        title=title,
        detail=detail,
        data=dump(extra),
    )


def _apply_migrations(conn: sqlite3.Connection):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied REAL NOT NULL)"
    )
    done = {r[0] for r in conn.execute("SELECT version FROM migrations").fetchall()}
    for path in sorted(MIGRATIONS.glob("*.sql")):
        prefix = path.name.split("_", 1)[0]
        if not prefix.isdigit():
            continue
        ver = int(prefix)
        if ver in done:
            continue
        sql = path.read_text(encoding="utf-8")
        conn.execute("PRAGMA foreign_keys=OFF")
        for stmt in sql.split(";"):
            cleaned = stmt.strip()
            if cleaned:
                conn.execute(cleaned)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("INSERT INTO migrations(version, name, applied) VALUES(?,?,?)", (ver, path.name, now()))


def _seed_defaults(conn: sqlite3.Connection):
    t = now()
    if not one(conn, "SELECT id FROM users WHERE id='local'"):
        insert(
            conn,
            "users",
            id="local",
            name="local-admin",
            role="admin",
            password_hash=hash_password(secrets.token_urlsafe(32)),
            created=t,
            active=1,
        )
    if not one(conn, "SELECT id FROM projects WHERE id='demo'"):
        insert(
            conn,
            "projects",
            id="demo",
            name="PromoCart Demo Store",
            description="Built-in generic checkout demo for offline multi-viewport verification.",
            created=t,
            owner="local",
        )
    for tid, name, release, desc in (
        ("target-demo-v1", "PromoCart v1 (Clean)", "demo-v1", "Baseline checkout behavior without defects."),
        (
            "target-demo-v1-bug",
            "PromoCart v1 (Seeded Bug)",
            "demo-v1-bug",
            "Includes an intentional free-item split-pay pricing defect to demonstrate AI QA detection.",
        ),
    ):
        if not one(conn, "SELECT id FROM targets WHERE id=?", (tid,)):
            insert(
                conn,
                "targets",
                id=tid,
                project="demo",
                name=name,
                release=release,
                description=desc,
                active=1,
                created=t,
            )
    if conn.execute("SELECT count(*) FROM knowledge WHERE project='demo'").fetchone()[0] == 0:
        for ref, title, category, body in (
            (
                "RULE-PRICE-01",
                "Free item split-pay must stay zero",
                "pricing",
                "When an item unit price is 0.00, both solo pay and split pay participant amounts must remain 0.00 before and after reopening checkout.",
            ),
            (
                "RULE-COUPON-01",
                "Personal coupon applies only to owner",
                "coupon",
                "A personal fixed-amount voucher reduces only the coupon holder's payable balance and never drops below 0.00. Teammate price stays unchanged.",
            ),
        ):
            insert(
                conn,
                "knowledge",
                id=uid("k"),
                project="demo",
                ref=ref,
                title=title,
                category=category,
                origin="demo-seed",
                version="1.0",
                confirmed="confirmed",
                applies="demo-v1,demo-v1-bug",
                body=body,
                created=t,
                author="local",
                revision=1,
            )


def bootstrap():
    init_dirs()
    DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _apply_migrations(conn)
        _seed_defaults(conn)
        conn.commit()
    finally:
        conn.close()


def ensure_keypair(priv_path: Path, pub_path: Path):
    """Generate an Ed25519 archive signing keypair if missing (dev/demo only)."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization

    if priv_path.is_file() and pub_path.is_file():
        return
    priv_path.parent.mkdir(parents=True, exist_ok=True)
    pub_path.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    priv_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PrivateFormat.Raw,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    os.chmod(priv_path, 0o600)
    pub_path.write_bytes(
        key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
    )


def sign_manifest(manifest: dict, priv_path: Path) -> dict:
    import base64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.from_private_bytes(priv_path.read_bytes())
    sig = key.sign(dump(manifest).encode("utf-8"))
    return {"artifact": manifest, "signature": base64.b64encode(sig).decode("ascii")}


def load_json_file(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default
