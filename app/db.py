import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("PRINTPILOT_DB_PATH", str(BASE_DIR / "printpilot.db")))


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_column(cur: sqlite3.Cursor, table: str, column: str, ddl: str) -> None:
    cols = {row["name"] for row in cur.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = get_conn()
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS shops (
            shop_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            bw_rate REAL NOT NULL DEFAULT 2.0,
            bw_duplex_rate REAL NOT NULL DEFAULT 1.5,
            color_rate REAL NOT NULL DEFAULT 10.0,
            color_duplex_rate REAL NOT NULL DEFAULT 9.0,
            allow_duplex INTEGER NOT NULL DEFAULT 1,
            credits_remaining INTEGER NOT NULL DEFAULT 100,
            pairing_code TEXT NOT NULL DEFAULT '123456',
            agent_token TEXT NOT NULL DEFAULT '',
            last_heartbeat TEXT,
            token_counter INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS printers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id TEXT NOT NULL,
            printer_name TEXT NOT NULL,
            display_name TEXT NOT NULL,
            is_color INTEGER NOT NULL DEFAULT 0,
            supports_duplex INTEGER NOT NULL DEFAULT 0,
            paper_sizes TEXT NOT NULL DEFAULT '["A4"]',
            is_online INTEGER NOT NULL DEFAULT 1,
            owner_enabled INTEGER NOT NULL DEFAULT 1,
            queue_depth INTEGER NOT NULL DEFAULT 0,
            UNIQUE(shop_id, printer_name)
        );

        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            shop_id TEXT NOT NULL,
            customer_phone TEXT NOT NULL,
            customer_name TEXT NOT NULL DEFAULT 'Walk-in Customer',
            status TEXT NOT NULL DEFAULT 'STARTED',
            token_code TEXT NOT NULL,
            total_amount REAL NOT NULL DEFAULT 0.0,
            outbound_msg_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS uploaded_files (
            file_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            original_name TEXT NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'pdf',
            stored_pdf_path TEXT NOT NULL,
            page_count INTEGER NOT NULL DEFAULT 1,
            is_locked INTEGER NOT NULL DEFAULT 0,
            color_mode TEXT NOT NULL DEFAULT 'bw',
            copies INTEGER NOT NULL DEFAULT 1,
            duplex INTEGER NOT NULL DEFAULT 0,
            rotation_deg INTEGER NOT NULL DEFAULT 0,
            selected_pages TEXT NOT NULL DEFAULT 'ALL',
            line_cost REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS print_jobs (
            job_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            shop_id TEXT NOT NULL,
            token_code TEXT NOT NULL,
            file_id TEXT NOT NULL,
            original_name TEXT NOT NULL,
            printer_name TEXT NOT NULL,
            color_mode TEXT NOT NULL,
            copies INTEGER NOT NULL,
            duplex INTEGER NOT NULL,
            rotation_deg INTEGER NOT NULL DEFAULT 0,
            selected_pages TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'WAITING_APPROVAL',
            output_path TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )

    # Safe migrations for pre-existing databases
    _ensure_column(cur, "shops", "pairing_code", "pairing_code TEXT NOT NULL DEFAULT '123456'")
    _ensure_column(cur, "shops", "agent_token", "agent_token TEXT NOT NULL DEFAULT ''")

    cur.execute(
        """
        INSERT OR IGNORE INTO shops
            (shop_id, name, bw_rate, bw_duplex_rate, color_rate, color_duplex_rate,
             allow_duplex, credits_remaining, pairing_code, agent_token, last_heartbeat, token_counter)
        VALUES
            ('SHOP_01', 'Shree Ganesh Xerox (Demo)', 2.0, 1.5, 10.0, 9.0,
             1, 100, '123456', 'pp_demo_token_shop01', ?, 0)
        """,
        (utc_now(),),
    )

    # Backfill empty agent_token on existing rows
    for row in cur.execute("SELECT shop_id FROM shops WHERE agent_token = '' OR agent_token IS NULL").fetchall():
        cur.execute(
            "UPDATE shops SET agent_token = ? WHERE shop_id = ?",
            (f"pp_{secrets.token_urlsafe(24)}", row["shop_id"]),
        )

    cur.execute(
        """
        INSERT OR IGNORE INTO printers
            (shop_id, printer_name, display_name, is_color, supports_duplex, paper_sizes, is_online, owner_enabled, queue_depth)
        VALUES
            ('SHOP_01', 'Mock_Canon_BW', 'Canon imageRUNNER (B&W A4)', 0, 1, '["A4","Legal","A3"]', 1, 1, 0),
            ('SHOP_01', 'Mock_Epson_Color', 'Epson EcoTank (Color A4)', 1, 0, '["A4"]', 1, 1, 0)
        """
    )

    conn.commit()
    conn.close()


def get_shop_with_printers(shop_id: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    shop = conn.execute("SELECT * FROM shops WHERE shop_id = ?", (shop_id,)).fetchone()
    if not shop:
        conn.close()
        return None
    printers = conn.execute(
        "SELECT * FROM printers WHERE shop_id = ? ORDER BY is_color ASC, queue_depth ASC", (shop_id,)
    ).fetchall()
    conn.close()

    shop_dict = dict(shop)
    shop_dict["allow_duplex"] = bool(shop_dict["allow_duplex"])
    # Never expose raw agent_token to browser templates
    shop_dict.pop("agent_token", None)

    printer_list: List[Dict[str, Any]] = []
    for p in printers:
        d = dict(p)
        d["is_color"] = bool(d["is_color"])
        d["supports_duplex"] = bool(d["supports_duplex"])
        d["is_online"] = bool(d["is_online"])
        d["owner_enabled"] = bool(d["owner_enabled"])
        d["paper_sizes"] = json.loads(d["paper_sizes"])
        d["available"] = d["is_online"] and d["owner_enabled"]
        printer_list.append(d)

    shop_dict["printers"] = printer_list
    shop_dict["bw_available"] = any(not p["is_color"] and p["available"] for p in printer_list)
    shop_dict["color_available"] = any(p["is_color"] and p["available"] for p in printer_list)
    shop_dict["bw_duplex_available"] = shop_dict["allow_duplex"] and any(
        not p["is_color"] and p["available"] and p["supports_duplex"] for p in printer_list
    )
    shop_dict["color_duplex_available"] = shop_dict["allow_duplex"] and any(
        p["is_color"] and p["available"] and p["supports_duplex"] for p in printer_list
    )
    return shop_dict
