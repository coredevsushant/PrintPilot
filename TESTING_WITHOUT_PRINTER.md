# Testing PrintPilot Without a Physical Printer

You can test the entire PrintPilot flow end-to-end on any laptop without owning a Xerox machine or physical printer.

## Option A: Built-In Mock Mode (Fastest — 0 Extra Installs)
1. Start the FastAPI backend: `uvicorn app.main:app --reload --port 8000`
2. Run either:
   - `python agent/windows_print_agent.py` (defaults to `PRINT_MODE=mock`), **or**
   - `PrintPilotAgent.exe` with `"PrintMode": "mock"` in `config.json`.
3. Open `http://127.0.0.1:8000/` (WhatsApp Simulator) and `http://127.0.0.1:8000/shop/SHOP_01` (Shop Dashboard) side by side.
4. Upload PDFs/photos, unlock encrypted PDFs, combine 2-in-1 ID cards, pick pages/rotation, submit, and click **Approve & Print** on the Shop Dashboard.
5. Check `mock_printer_output/` — every printed job appears as a real, already-rotated, page-sliced PDF named `Token_A01_<Printer>_<File>.pdf`.

## Option B: Real Windows Print Spooler Test via ClawPDF + SumatraPDF
Want to verify the real Windows print spooler + `.NET 8` printer auto-discovery + `SumatraPDF.exe` without paper?
1. Install **ClawPDF** (free open-source virtual PDF printer for Windows) and set it to auto-save printed PDFs to `C:\PrintPilotTestOutput\`.
2. Download portable 64-bit **SumatraPDF.exe** into `C:\Program Files\PrintPilot\SumatraPDF.exe`.
3. Pair the `.NET 8` agent:
   ```cmd
   PrintPilotAgent.exe --pair 123456 --server http://127.0.0.1:8000 --mode sumatra
   ```
4. Run `PrintPilotAgent.exe` — `PrinterDiscovery.cs` automatically detects `clawPDF` (while filtering out Microsoft Print to PDF / OneNote / Fax) and sends real silent print jobs through the Windows Print Spooler.
