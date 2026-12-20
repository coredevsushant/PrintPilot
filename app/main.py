import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import BackgroundTasks, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from app.db import BASE_DIR, get_conn, get_shop_with_printers, init_db, utc_now
from app.pdf_utils import (
    combine_two_pdfs_to_id_card,
    extract_subset_pdf,
    normalize_uploaded_file,
    parse_selected_pages,
    unlock_pdf_file,
)

STORAGE_DIR = BASE_DIR / "storage"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
STORAGE_DIR.mkdir(parents=True, exist_ok=True)

init_db()

app = FastAPI(title="PrintPilot — WhatsApp Xerox on Autopilot", version="2.0.0")


# ---------- Pydantic Models ----------

class StartSessionRequest(BaseModel):
    shop_id: str = "SHOP_01"
    customer_phone: str = "919876543210"
    customer_name: str = "Ramesh Patil"


class UnlockPdfRequest(BaseModel):
    password: str


class CombineIdCardRequest(BaseModel):
    file_id_1: str
    file_id_2: str


class FileConfigItem(BaseModel):
    file_id: str
    color_mode: str = Field(pattern="^(bw|color)$")
    copies: int = Field(ge=1, le=50)
    duplex: bool = False
    rotation_deg: int = 0
    selected_pages: str = "ALL"


class SubmitConfigRequest(BaseModel):
    items: List[FileConfigItem]


class ShopToggleRequest(BaseModel):
    printer_name: Optional[str] = None
    owner_enabled: Optional[bool] = None
    allow_duplex: Optional[bool] = None


class RechargeRequest(BaseModel):
    credits: int = Field(ge=100, le=10000)


class PrinterHeartbeatItem(BaseModel):
    printer_name: str
    display_name: str
    is_color: bool = False
    supports_duplex: bool = False
    paper_sizes: List[str] = ["A4"]
    is_online: bool = True
    queue_depth: int = 0


class AgentHeartbeatRequest(BaseModel):
    shop_id: str = "SHOP_01"
    printers: List[PrinterHeartbeatItem]


class AgentJobStatusRequest(BaseModel):
    status: str = Field(pattern="^(PRINTING|COMPLETED|FAILED)$")
    output_path: Optional[str] = None


class AgentPairRequest(BaseModel):
    pairing_code: str = Field(min_length=4, max_length=12)


# ---------- Helper Functions ----------

def next_token_code(conn, shop_id: str) -> str:
    row = conn.execute("SELECT token_counter FROM shops WHERE shop_id = ?", (shop_id,)).fetchone()
    n = (row["token_counter"] if row else 0) + 1
    conn.execute("UPDATE shops SET token_counter = ? WHERE shop_id = ?", (n, shop_id))
    return f"A{n:02d}"


def build_printer_status_text(shop: Dict[str, Any]) -> str:
    parts = []
    if shop["bw_available"]:
        duplex_note = " + Front & Back" if shop["bw_duplex_available"] else ""
        parts.append(f"B&W ₹{shop['bw_rate']:.0f}/pg{duplex_note}")
    if shop["color_available"]:
        parts.append(f"Color ₹{shop['color_rate']:.0f}/pg")
    if not parts:
        return "All printers are currently paused. Please check with the counter."
    return " | ".join(parts)


def compute_line_cost(
    shop: Dict[str, Any], page_count: int, color_mode: str, copies: int, duplex: bool, selected_pages: str
) -> float:
    pages = len(parse_selected_pages(selected_pages, max(1, page_count)))
    effective_duplex = duplex and pages > 1
    if color_mode == "color":
        rate = shop["color_duplex_rate"] if (effective_duplex and shop["color_duplex_available"]) else shop["color_rate"]
    else:
        rate = shop["bw_duplex_rate"] if (effective_duplex and shop["bw_duplex_available"]) else shop["bw_rate"]
    return round(pages * copies * rate, 2)


# ---------- HTML UI Routes ----------

@app.get("/", response_class=HTMLResponse)
def simulator_ui():
    return (TEMPLATES_DIR / "simulator.html").read_text(encoding="utf-8")


@app.get("/configure/{session_id}", response_class=HTMLResponse)
def configure_ui(session_id: str):
    return (TEMPLATES_DIR / "configure.html").read_text(encoding="utf-8")


@app.get("/shop/{shop_id}", response_class=HTMLResponse)
def shop_dashboard_ui(shop_id: str):
    return (TEMPLATES_DIR / "shop_dashboard.html").read_text(encoding="utf-8")


# ---------- Customer / WhatsApp Flow APIs ----------

@app.post("/api/sessions/start")
def start_session(payload: StartSessionRequest):
    shop = get_shop_with_printers(payload.shop_id)
    if not shop:
        raise HTTPException(status_code=404, detail="Shop not found")

    if shop["credits_remaining"] <= 0:
        return {
            "ok": False,
            "bot_message_1": f"{shop['name']}: Self-service print credits exhausted. Please share your file directly at the counter.",
            "shop": shop,
        }

    if not shop["bw_available"] and not shop["color_available"]:
        return {
            "ok": False,
            "bot_message_1": f"{shop['name']}: Printers are currently paused or offline. Please check with the counter.",
            "shop": shop,
        }

    session_id = uuid.uuid4().hex[:12]
    now = utc_now()
    conn = get_conn()
    token_code = next_token_code(conn, payload.shop_id)
    conn.execute(
        """
        INSERT INTO sessions
            (session_id, shop_id, customer_phone, customer_name, status, token_code, outbound_msg_count, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'STARTED', ?, 1, ?, ?)
        """,
        (session_id, payload.shop_id, payload.customer_phone, payload.customer_name or "Walk-in", token_code, now, now),
    )
    conn.commit()
    conn.close()

    status_summary = build_printer_status_text(shop)
    msg1 = (
        f"Welcome to {shop['name']}! (Token #{token_code})\n"
        f"Printers Ready: {status_summary}\n\n"
        f"Forward or upload your PDFs, Photos, Word, PPT, or Excel files now."
    )
    return {
        "ok": True,
        "session_id": session_id,
        "token_code": token_code,
        "outbound_msg_count": 1,
        "bot_message_1": msg1,
        "shop": shop,
    }


@app.post("/api/sessions/{session_id}/files")
async def upload_session_files(session_id: str, files: List[UploadFile] = File(...)):
    conn = get_conn()
    sess = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    if not sess:
        conn.close()
        raise HTTPException(status_code=404, detail="Session not found")

    session_dir = STORAGE_DIR / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    uploaded = []
    skipped = []

    for f in files:
        file_id = uuid.uuid4().hex[:10]
        raw_name = Path(f.filename or f"doc_{file_id}.pdf").name
        raw_path = session_dir / f"{file_id}_raw_{raw_name}"
        pdf_path = session_dir / f"{file_id}.pdf"

        with open(raw_path, "wb") as out:
            shutil.copyfileobj(f.file, out)

        try:
            meta = normalize_uploaded_file(raw_path, pdf_path)
        except Exception as exc:
            raw_path.unlink(missing_ok=True)
            pdf_path.unlink(missing_ok=True)
            skipped.append({"file_name": raw_name, "reason": str(exc)})
            continue
        finally:
            if raw_path.exists() and raw_path != pdf_path:
                raw_path.unlink(missing_ok=True)

        conn.execute(
            """
            INSERT INTO uploaded_files
                (file_id, session_id, original_name, source_type, stored_pdf_path, page_count, is_locked, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                file_id,
                session_id,
                raw_name,
                meta["source_type"],
                str(pdf_path),
                meta["page_count"],
                int(meta["is_locked"]),
                utc_now(),
            ),
        )
        uploaded.append(
            {
                "file_id": file_id,
                "original_name": raw_name,
                "page_count": meta["page_count"],
                "is_locked": meta["is_locked"],
            }
        )

    if uploaded:
        next_status = sess["status"] if sess["status"] in {"WAITING_APPROVAL", "PRINTING", "COMPLETED"} else "RECEIVED_DOCS"
        conn.execute(
            "UPDATE sessions SET status = ?, updated_at = ? WHERE session_id = ?",
            (next_status, utc_now(), session_id),
        )
        conn.commit()

    total_files = conn.execute(
        "SELECT COUNT(*) AS c FROM uploaded_files WHERE session_id = ?", (session_id,)
    ).fetchone()["c"]
    conn.close()

    return {"ok": True, "uploaded": uploaded, "skipped": skipped, "total_files": total_files}


@app.post("/api/sessions/{session_id}/files/{file_id}/unlock")
def unlock_session_pdf(session_id: str, file_id: str, payload: UnlockPdfRequest):
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM uploaded_files WHERE file_id = ? AND session_id = ?", (file_id, session_id)
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="File not found")

    try:
        page_count = unlock_pdf_file(Path(row["stored_pdf_path"]), payload.password)
    except ValueError as exc:
        conn.close()
        raise HTTPException(status_code=400, detail=str(exc))

    conn.execute(
        "UPDATE uploaded_files SET is_locked = 0, page_count = ? WHERE file_id = ?",
        (page_count, file_id),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "file_id": file_id, "page_count": page_count}


@app.post("/api/sessions/{session_id}/combine-id-card")
def combine_id_card(session_id: str, payload: CombineIdCardRequest):
    conn = get_conn()
    f1 = conn.execute(
        "SELECT * FROM uploaded_files WHERE file_id = ? AND session_id = ?", (payload.file_id_1, session_id)
    ).fetchone()
    f2 = conn.execute(
        "SELECT * FROM uploaded_files WHERE file_id = ? AND session_id = ?", (payload.file_id_2, session_id)
    ).fetchone()
    if not f1 or not f2:
        conn.close()
        raise HTTPException(status_code=404, detail="Both files must exist in this session.")

    new_id = uuid.uuid4().hex[:10]
    out_pdf = STORAGE_DIR / session_id / f"{new_id}.pdf"
    combine_two_pdfs_to_id_card(Path(f1["stored_pdf_path"]), Path(f2["stored_pdf_path"]), out_pdf)

    conn.execute("DELETE FROM uploaded_files WHERE file_id IN (?, ?)", (payload.file_id_1, payload.file_id_2))
    conn.execute(
        """
        INSERT INTO uploaded_files
            (file_id, session_id, original_name, source_type, stored_pdf_path, page_count, is_locked, created_at)
        VALUES (?, ?, 'ID_Card_2in1_Combined.pdf', 'image', ?, 1, 0, ?)
        """,
        (new_id, session_id, str(out_pdf), utc_now()),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "combined_file_id": new_id}


@app.get("/api/sessions/{session_id}/files/{file_id}/preview")
def preview_session_file(session_id: str, file_id: str):
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM uploaded_files WHERE file_id = ? AND session_id = ?", (file_id, session_id)
    ).fetchone()
    conn.close()
    if not row or not Path(row["stored_pdf_path"]).exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(row["stored_pdf_path"], media_type="application/pdf")


@app.post("/api/sessions/{session_id}/ready-to-configure")
def mark_ready_to_configure(session_id: str, request: Request):
    conn = get_conn()
    sess = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    if not sess:
        conn.close()
        raise HTTPException(status_code=404, detail="Session not found")

    files = conn.execute("SELECT * FROM uploaded_files WHERE session_id = ?", (session_id,)).fetchall()
    if not files:
        conn.close()
        raise HTTPException(status_code=400, detail="Please upload at least one supported file first.")

    new_msg_count = max(2, sess["outbound_msg_count"])
    conn.execute(
        "UPDATE sessions SET status = 'RECEIVED_DOCS', outbound_msg_count = ?, updated_at = ? WHERE session_id = ?",
        (new_msg_count, utc_now(), session_id),
    )
    conn.commit()
    conn.close()

    base_url = os.getenv("PUBLIC_BASE_URL", str(request.base_url).rstrip("/"))
    config_url = f"{base_url}/configure/{session_id}"
    count = len(files)
    plural = "file" if count == 1 else "files"
    msg2 = (
        f"Received {count} {plural} for Token #{sess['token_code']}!\n"
        f"Tap below to select B&W / Color, Copies & Front-Back:\n"
        f"{config_url}"
    )
    return {
        "ok": True,
        "outbound_msg_count": new_msg_count,
        "file_count": count,
        "configure_url": config_url,
        "bot_message_2": msg2,
    }


@app.get("/api/sessions/{session_id}")
def get_session_details(session_id: str):
    conn = get_conn()
    sess = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    if not sess:
        conn.close()
        raise HTTPException(status_code=404, detail="Session not found")

    files = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM uploaded_files WHERE session_id = ? ORDER BY created_at ASC", (session_id,)
        ).fetchall()
    ]
    for f in files:
        f["is_locked"] = bool(f["is_locked"])
    jobs = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM print_jobs WHERE session_id = ? ORDER BY created_at ASC", (session_id,)
        ).fetchall()
    ]
    conn.close()

    shop = get_shop_with_printers(sess["shop_id"])
    return {"session": dict(sess), "shop": shop, "files": files, "jobs": jobs}


@app.post("/api/sessions/{session_id}/submit")
def submit_print_config(session_id: str, payload: SubmitConfigRequest):
    conn = get_conn()
    sess = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    if not sess:
        conn.close()
        raise HTTPException(status_code=404, detail="Session not found")

    shop = get_shop_with_printers(sess["shop_id"])
    if not shop:
        conn.close()
        raise HTTPException(status_code=404, detail="Shop not found")

    # Picks the least-busy available printer matching color/duplex (supports multiple printers per shop)
    def pick_printer(color_mode: str, want_duplex: bool) -> Optional[str]:
        want_color = color_mode == "color"
        candidates = [p for p in shop["printers"] if p["is_color"] == want_color and p["available"]]
        if not candidates:
            return None
        if want_duplex:
            duplex_ones = [p for p in candidates if p["supports_duplex"]]
            if duplex_ones:
                return duplex_ones[0]["printer_name"]
        return candidates[0]["printer_name"]

    token_code = sess["token_code"]
    total_amount = 0.0
    now = utc_now()

    conn.execute("DELETE FROM print_jobs WHERE session_id = ? AND status = 'WAITING_APPROVAL'", (session_id,))

    for item in payload.items:
        f_row = conn.execute(
            "SELECT * FROM uploaded_files WHERE file_id = ? AND session_id = ?",
            (item.file_id, session_id),
        ).fetchone()
        if not f_row:
            continue
        if f_row["is_locked"]:
            conn.close()
            raise HTTPException(
                status_code=400, detail=f"Please unlock password-protected PDF '{f_row['original_name']}' first."
            )

        can_duplex = shop["color_duplex_available"] if item.color_mode == "color" else shop["bw_duplex_available"]
        final_duplex = bool(item.duplex and can_duplex and f_row["page_count"] > 1)
        target_printer = pick_printer(item.color_mode, final_duplex)
        if not target_printer:
            conn.close()
            raise HTTPException(status_code=400, detail=f"{item.color_mode.upper()} printer is currently unavailable.")

        rot = int(item.rotation_deg or 0) % 360
        line_cost = compute_line_cost(
            shop, f_row["page_count"], item.color_mode, item.copies, final_duplex, item.selected_pages
        )
        total_amount += line_cost

        conn.execute(
            """
            UPDATE uploaded_files
            SET color_mode = ?, copies = ?, duplex = ?, rotation_deg = ?, selected_pages = ?, line_cost = ?
            WHERE file_id = ?
            """,
            (item.color_mode, item.copies, int(final_duplex), rot, item.selected_pages, line_cost, item.file_id),
        )

        job_id = uuid.uuid4().hex[:10]
        conn.execute(
            """
            INSERT INTO print_jobs
                (job_id, session_id, shop_id, token_code, file_id, original_name,
                 printer_name, color_mode, copies, duplex, rotation_deg, selected_pages, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'WAITING_APPROVAL', ?, ?)
            """,
            (
                job_id,
                session_id,
                sess["shop_id"],
                token_code,
                item.file_id,
                f_row["original_name"],
                target_printer,
                item.color_mode,
                item.copies,
                int(final_duplex),
                rot,
                item.selected_pages,
                now,
                now,
            ),
        )

    total_amount = round(total_amount, 2)
    conn.execute(
        "UPDATE sessions SET status = 'WAITING_APPROVAL', total_amount = ?, updated_at = ? WHERE session_id = ?",
        (total_amount, now, session_id),
    )
    conn.commit()
    conn.close()

    return {
        "ok": True,
        "token_code": token_code,
        "total_amount": total_amount,
        "status": "WAITING_APPROVAL",
    }


# ---------- Shop Owner Dashboard & Recharge Wallet APIs ----------

@app.get("/api/shops/{shop_id}/dashboard")
def get_shop_dashboard(shop_id: str):
    shop = get_shop_with_printers(shop_id)
    if not shop:
        raise HTTPException(status_code=404, detail="Shop not found")

    conn = get_conn()
    sessions = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM sessions WHERE shop_id = ? ORDER BY updated_at DESC LIMIT 40", (shop_id,)
        ).fetchall()
    ]
    for s in sessions:
        s["files"] = [
            dict(f)
            for f in conn.execute(
                "SELECT file_id, original_name, page_count, is_locked FROM uploaded_files WHERE session_id = ? ORDER BY created_at ASC",
                (s["session_id"],),
            ).fetchall()
        ]
        s["jobs"] = [
            dict(j)
            for j in conn.execute(
                "SELECT * FROM print_jobs WHERE session_id = ? ORDER BY created_at ASC", (s["session_id"],)
            ).fetchall()
        ]
    conn.close()
    return {"shop": shop, "orders": sessions}


@app.post("/api/shops/{shop_id}/toggle")
def toggle_shop_setting(shop_id: str, payload: ShopToggleRequest):
    conn = get_conn()
    if payload.allow_duplex is not None:
        conn.execute("UPDATE shops SET allow_duplex = ? WHERE shop_id = ?", (int(payload.allow_duplex), shop_id))
    if payload.printer_name and payload.owner_enabled is not None:
        conn.execute(
            "UPDATE printers SET owner_enabled = ? WHERE shop_id = ? AND printer_name = ?",
            (int(payload.owner_enabled), shop_id, payload.printer_name),
        )
    conn.commit()
    conn.close()
    return {"ok": True, "shop": get_shop_with_printers(shop_id)}


@app.post("/api/shops/{shop_id}/recharge")
def recharge_shop_credits(shop_id: str, payload: RechargeRequest):
    """
    Prepaid Print Credit Recharge (e.g. +500 for ₹299, +1000 for ₹599, +3000 for ₹1699).
    """
    conn = get_conn()
    conn.execute(
        "UPDATE shops SET credits_remaining = credits_remaining + ? WHERE shop_id = ?",
        (payload.credits, shop_id),
    )
    conn.commit()
    row = conn.execute("SELECT credits_remaining FROM shops WHERE shop_id = ?", (shop_id,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Shop not found")
    return {"ok": True, "credits_remaining": row["credits_remaining"]}


@app.post("/api/shops/{shop_id}/orders/{session_id}/approve")
def approve_order_for_printing(shop_id: str, session_id: str):
    conn = get_conn()
    sess = conn.execute("SELECT status FROM sessions WHERE session_id = ? AND shop_id = ?", (session_id, shop_id)).fetchone()
    if not sess:
        conn.close()
        raise HTTPException(status_code=404, detail="Order not found")

    now = utc_now()
    # Deduct 1 prepaid credit only on first approval (reprints after paper jam are FREE!)
    if sess["status"] == "WAITING_APPROVAL":
        conn.execute(
            "UPDATE shops SET credits_remaining = MAX(0, credits_remaining - 1) WHERE shop_id = ?",
            (shop_id,),
        )

    conn.execute(
        "UPDATE print_jobs SET status = 'QUEUED_FOR_PRINT', updated_at = ? WHERE session_id = ? AND shop_id = ?",
        (now, session_id, shop_id),
    )
    conn.execute(
        "UPDATE sessions SET status = 'PRINTING', updated_at = ? WHERE session_id = ? AND shop_id = ?",
        (now, session_id, shop_id),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "status": "PRINTING"}


@app.post("/api/shops/{shop_id}/orders/{session_id}/reject")
def reject_order(shop_id: str, session_id: str):
    conn = get_conn()
    now = utc_now()
    conn.execute(
        "UPDATE print_jobs SET status = 'CANCELLED', updated_at = ? WHERE session_id = ? AND shop_id = ?",
        (now, session_id, shop_id),
    )
    conn.execute(
        "UPDATE sessions SET status = 'CANCELLED', updated_at = ? WHERE session_id = ? AND shop_id = ?",
        (now, session_id, shop_id),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "status": "CANCELLED"}


# ---------- Health & Agent Auth Helpers ----------

REQUIRE_AGENT_AUTH = os.getenv("REQUIRE_AGENT_AUTH", "false").lower() == "true"


def verify_agent_auth(shop_id: str, x_agent_token: Optional[str]) -> None:
    if not REQUIRE_AGENT_AUTH:
        return
    conn = get_conn()
    row = conn.execute("SELECT agent_token FROM shops WHERE shop_id = ?", (shop_id,)).fetchone()
    conn.close()
    if not row or not x_agent_token or x_agent_token != row["agent_token"]:
        raise HTTPException(status_code=401, detail="Invalid or missing X-Agent-Token")


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "PrintPilot", "version": "2.0.0", "timestamp": utc_now()}


# ---------- Windows Print Agent APIs ----------


@app.post("/api/agent/pair")
def agent_pair(payload: AgentPairRequest):
    conn = get_conn()
    shop = conn.execute(
        "SELECT shop_id, name, agent_token FROM shops WHERE pairing_code = ?",
        (payload.pairing_code.strip(),),
    ).fetchone()
    conn.close()
    if not shop:
        raise HTTPException(status_code=404, detail="Invalid pairing code")
    return {
        "ok": True,
        "shop_id": shop["shop_id"],
        "shop_name": shop["name"],
        "agent_token": shop["agent_token"],
    }


@app.get("/api/agent/latest-version")
def agent_latest_version():
    return {
        "version": os.getenv("AGENT_LATEST_VERSION", "1.0.0"),
        "download_url": os.getenv("AGENT_DOWNLOAD_URL", ""),
        "mandatory": False,
    }


@app.get("/api/agent/jobs/{job_id}/print-pdf")
def agent_download_ready_print_pdf(
    job_id: str,
    background_tasks: BackgroundTasks,
    x_agent_token: Optional[str] = Header(default=None),
):
    conn = get_conn()
    job = conn.execute("SELECT * FROM print_jobs WHERE job_id = ?", (job_id,)).fetchone()
    if not job:
        conn.close()
        raise HTTPException(status_code=404, detail="Job not found")
    verify_agent_auth(job["shop_id"], x_agent_token)
    file_row = conn.execute("SELECT * FROM uploaded_files WHERE file_id = ?", (job["file_id"],)).fetchone()
    conn.close()

    verify_agent_auth(job["shop_id"], x_agent_token)

    if not file_row or not Path(file_row["stored_pdf_path"]).exists():
        raise HTTPException(status_code=404, detail="Source PDF not found")

    render_dir = STORAGE_DIR / "rendered_jobs"
    render_dir.mkdir(parents=True, exist_ok=True)
    out_pdf = render_dir / f"{job_id}_{uuid.uuid4().hex[:8]}.pdf"
    extract_subset_pdf(
        Path(file_row["stored_pdf_path"]),
        out_pdf,
        job["selected_pages"],
        rotation_deg=int(job["rotation_deg"] or 0),
    )

    def _cleanup(p: Path) -> None:
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass

    background_tasks.add_task(_cleanup, out_pdf)
    safe_name = f"Token_{job['token_code']}_{Path(job['original_name']).stem}.pdf"
    return FileResponse(out_pdf, media_type="application/pdf", filename=safe_name)

@app.post("/api/agent/heartbeat")
def agent_heartbeat(payload: AgentHeartbeatRequest, x_agent_token: Optional[str] = Header(default=None)):
    verify_agent_auth(payload.shop_id, x_agent_token)
    conn = get_conn()
    now = utc_now()
    conn.execute("UPDATE shops SET last_heartbeat = ? WHERE shop_id = ?", (now, payload.shop_id))
    for p in payload.printers:
        conn.execute(
            """
            INSERT INTO printers
                (shop_id, printer_name, display_name, is_color, supports_duplex, paper_sizes, is_online, owner_enabled, queue_depth)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(shop_id, printer_name) DO UPDATE SET
                is_online = excluded.is_online,
                queue_depth = excluded.queue_depth,
                supports_duplex = excluded.supports_duplex,
                paper_sizes = excluded.paper_sizes
            """,
            (
                payload.shop_id,
                p.printer_name,
                p.display_name,
                int(p.is_color),
                int(p.supports_duplex),
                json.dumps(p.paper_sizes),
                int(p.is_online),
                p.queue_depth,
            ),
        )
    conn.commit()
    conn.close()
    return {"ok": True, "timestamp": now}


@app.get("/api/agent/jobs/next")
def agent_poll_jobs(shop_id: str = "SHOP_01", x_agent_token: Optional[str] = Header(default=None)):
    verify_agent_auth(shop_id, x_agent_token)
    conn = get_conn()
    jobs = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM print_jobs WHERE shop_id = ? AND status = 'QUEUED_FOR_PRINT' ORDER BY created_at ASC LIMIT 5",
            (shop_id,),
        ).fetchall()
    ]
    conn.close()
    return {"jobs": jobs}


@app.get("/api/agent/files/{file_id}/download")
def agent_download_file(file_id: str):
    conn = get_conn()
    row = conn.execute("SELECT * FROM uploaded_files WHERE file_id = ?", (file_id,)).fetchone()
    conn.close()
    if not row or not Path(row["stored_pdf_path"]).exists():
        raise HTTPException(status_code=404, detail="File not found")
    safe_name = Path(row["original_name"]).stem + ".pdf"
    return FileResponse(row["stored_pdf_path"], media_type="application/pdf", filename=safe_name)


@app.post("/api/agent/jobs/{job_id}/status")
def agent_update_job_status(job_id: str, payload: AgentJobStatusRequest, x_agent_token: Optional[str] = Header(default=None)):
    conn = get_conn()
    job = conn.execute("SELECT * FROM print_jobs WHERE job_id = ?", (job_id,)).fetchone()
    if not job:
        conn.close()
        raise HTTPException(status_code=404, detail="Job not found")

    now = utc_now()
    conn.execute(
        "UPDATE print_jobs SET status = ?, output_path = ?, updated_at = ? WHERE job_id = ?",
        (payload.status, payload.output_path, now, job_id),
    )

    remaining = conn.execute(
        "SELECT COUNT(*) AS c FROM print_jobs WHERE session_id = ? AND status != 'COMPLETED'",
        (job["session_id"],),
    ).fetchone()["c"]
    if remaining == 0:
        conn.execute(
            "UPDATE sessions SET status = 'COMPLETED', updated_at = ? WHERE session_id = ?",
            (now, job["session_id"]),
        )

    conn.commit()
    conn.close()
    return {"ok": True, "session_completed": remaining == 0}


# ---------- Real Meta WhatsApp Cloud API Webhook ----------

@app.get("/webhook/whatsapp")
def verify_whatsapp_webhook(
    hub_mode: str = Query(default="", alias="hub.mode"),
    hub_verify_token: str = Query(default="", alias="hub.verify_token"),
    hub_challenge: str = Query(default="", alias="hub.challenge"),
):
    expected = os.getenv("WHATSAPP_VERIFY_TOKEN", "printpilot_verify_token")
    if hub_mode == "subscribe" and hub_verify_token == expected:
        return PlainTextResponse(hub_challenge)
    raise HTTPException(status_code=403, detail="Webhook verification failed")


@app.post("/webhook/whatsapp")
async def receive_whatsapp_webhook(request: Request):
    body = await request.json()
    entries = body.get("entry", [])
    handled = 0
    for entry in entries:
        for change in entry.get("changes", []):
            value = change.get("value", {})
            contacts = value.get("contacts", [])
            profile_name = contacts[0].get("profile", {}).get("name", "Walk-in") if contacts else "Walk-in"
            for msg in value.get("messages", []):
                handled += 1
                msg_type = msg.get("type")
                sender = msg.get("from", "unknown")
                if msg_type == "text":
                    text = msg.get("text", {}).get("body", "").strip()
                    if text.lower().startswith("/start"):
                        parts = text.split()
                        shop_id = parts[1] if len(parts) > 1 else "SHOP_01"
                        start_session(
                            StartSessionRequest(shop_id=shop_id, customer_phone=sender, customer_name=profile_name)
                        )
    return {"status": "ok", "handled_messages": handled}
