"""
PrintPilot Cross-Platform Dev Print Agent (Mock Mode + SumatraPDF Support)
For production Windows shop PCs, use the self-contained .NET 8 agent in agent_dotnet/.
"""

import os
import subprocess
import tempfile
import time
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent

SERVER_URL = os.getenv("SERVER_URL", "http://127.0.0.1:8000").rstrip("/")
SHOP_ID = os.getenv("SHOP_ID", "SHOP_01")
AGENT_TOKEN = os.getenv("AGENT_TOKEN", "pp_demo_token_shop01")
PRINT_MODE = os.getenv("PRINT_MODE", "mock").lower()
SUMATRA_PATH = os.getenv("SUMATRA_PATH", r"C:\Program Files\PrintPilot\SumatraPDF.exe")
MOCK_OUT_DIR = PROJECT_ROOT / "mock_printer_output"
MOCK_OUT_DIR.mkdir(parents=True, exist_ok=True)

HEADERS = {"X-Agent-Token": AGENT_TOKEN} if AGENT_TOKEN else {}


def get_local_printers():
    return [
        {
            "printer_name": "Mock_Canon_BW",
            "display_name": "Canon imageRUNNER (B&W A4)",
            "is_color": False,
            "supports_duplex": True,
            "paper_sizes": ["A4", "Legal", "A3"],
            "is_online": True,
            "queue_depth": 0,
        },
        {
            "printer_name": "Mock_Epson_Color",
            "display_name": "Epson EcoTank (Color A4)",
            "is_color": True,
            "supports_duplex": False,
            "paper_sizes": ["A4"],
            "is_online": True,
            "queue_depth": 0,
        },
    ]


def send_heartbeat():
    try:
        requests.post(
            f"{SERVER_URL}/api/agent/heartbeat",
            json={"shop_id": SHOP_ID, "printers": get_local_printers()},
            headers=HEADERS,
            timeout=5,
        )
    except Exception as exc:
        print(f"[Heartbeat warning] {exc}")


def execute_job(job: dict):
    job_id = job["job_id"]
    token = job["token_code"]
    printer = job["printer_name"]
    copies = int(job["copies"])
    duplex = bool(job["duplex"])
    color_mode = job["color_mode"]
    rotation_deg = int(job.get("rotation_deg", 0))
    selected_pages = job["selected_pages"]

    print(
        f"[Job {job_id}] Token #{token} | {job['original_name']} -> {printer} "
        f"({color_mode.upper()}, {copies}x, {'Duplex' if duplex else 'One-Side'}, rot={rotation_deg}, pages={selected_pages})"
    )

    requests.post(
        f"{SERVER_URL}/api/agent/jobs/{job_id}/status",
        json={"status": "PRINTING"},
        headers=HEADERS,
        timeout=5,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        ready_pdf = Path(tmpdir) / f"{job_id}_ready.pdf"
        # Server returns already page-sliced & rotated ready-to-print PDF
        r = requests.get(f"{SERVER_URL}/api/agent/jobs/{job_id}/print-pdf", headers=HEADERS, timeout=20)
        r.raise_for_status()
        ready_pdf.write_bytes(r.content)

        if PRINT_MODE == "sumatra":
            settings = ["fit", f"{copies}x", "monochrome" if color_mode == "bw" else "color"]
            settings.append("duplexlong" if duplex else "simplex")
            cmd = [
                SUMATRA_PATH,
                "-print-to",
                printer,
                "-print-settings",
                ",".join(settings),
                "-silent",
                str(ready_pdf),
            ]
            subprocess.run(cmd, check=True, timeout=60)
            out_label = f"Printed to {printer} ({copies}x)"
        else:
            safe_name = Path(job["original_name"]).stem.replace(" ", "_")
            mode_tag = f"{color_mode}_{'duplex' if duplex else 'oneside'}_{copies}x_rot{rotation_deg}"
            out_file = MOCK_OUT_DIR / f"Token_{token}_{printer}_{safe_name}_{mode_tag}.pdf"
            out_file.write_bytes(ready_pdf.read_bytes())
            time.sleep(0.6)
            out_label = str(out_file)
            print(f"   -> [MOCK PRINTED] Saved ready PDF to {out_file.name}")

    requests.post(
        f"{SERVER_URL}/api/agent/jobs/{job_id}/status",
        json={"status": "COMPLETED", "output_path": out_label},
        headers=HEADERS,
        timeout=5,
    )
    print(f"[Job {job_id}] COMPLETED (Token #{token})")


def main():
    print(f"PrintPilot Dev Print Agent started | Shop: {SHOP_ID} | Mode: {PRINT_MODE} | Server: {SERVER_URL}")
    last_hb = 0.0
    while True:
        now = time.time()
        if now - last_hb >= 15:
            send_heartbeat()
            last_hb = now

        try:
            resp = requests.get(
                f"{SERVER_URL}/api/agent/jobs/next",
                params={"shop_id": SHOP_ID},
                headers=HEADERS,
                timeout=5,
            )
            if resp.ok:
                for job in resp.json().get("jobs", []):
                    execute_job(job)
        except Exception as exc:
            print(f"[Poll warning] {exc}")

        time.sleep(2)


if __name__ == "__main__":
    main()
