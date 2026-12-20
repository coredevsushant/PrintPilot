# PrintPilot — WhatsApp Xerox on Autopilot (Production-Ready Package)

Complete multi-tenant WhatsApp print automation stack built for Indian Xerox centers:
- **Cloud Backend (`app/`):** FastAPI + SQLite (or Dockerized with LibreOffice headless), 60+ friendly EN/मराठी/हिंदी web configurator, 5-stage Counter PC Table, Prepaid Print Credit Wallet, server-side PDF page slicing/rotation, and Meta WhatsApp Cloud API webhook.
- **Production Shop PC Agent (`agent_dotnet/`):** Self-contained **.NET 8 C# Windows Service** (`PrintPilotAgent.exe`) with native Windows printer auto-detection (`PrinterSettings` + WMI), 6-digit Shop Pairing Code, dual `_BW`/`_Color` queue handling, silent `SumatraPDF.exe` printing, plus an **Inno Setup** script (`PrintPilotSetup.iss`) to generate `PrintPilotAgent-Setup.exe`.
- **Cross-Platform Dev Agent (`agent/windows_print_agent.py`):** Quick Python mock/Sumatra agent for testing locally without compiling `.NET`.

## 1. Run the Backend Locally (2 Minutes)

```bash
python -m venv venv
# Windows: venv\Scripts\activate  |  Mac/Linux: source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Open in Chrome:
- **WhatsApp Simulator (Test without Meta API):** `http://127.0.0.1:8000/`
- **Shopkeeper Counter PC Dashboard:** `http://127.0.0.1:8000/shop/SHOP_01`
- **Health Check:** `http://127.0.0.1:8000/health`

## 2. Run the Dev Print Agent (Zero Hardware Mock Mode)

In a second terminal:
```bash
python agent/windows_print_agent.py
```
Approved print jobs are saved as ready-to-print PDFs inside `mock_printer_output/`.

## 3. Build the Production .NET 8 Windows Agent (`PrintPilotAgent.exe` & Installer)

On any Windows 10/11 PC with the [.NET 8 SDK](https://dotnet.microsoft.com/en-us/download/dotnet/8.0):
1. Double-click `agent_dotnet\build_windows_exe.bat` → outputs a single self-contained `agent_dotnet\dist\win-x64\PrintPilotAgent.exe` (shopkeeper PCs need **neither Python nor .NET installed**).
2. *(Optional full installer)* Copy portable 64-bit `SumatraPDF.exe` into `agent_dotnet\dist\win-x64\` and compile `agent_dotnet\installer\PrintPilotSetup.iss` using [Inno Setup](https://jrsoftware.org/isinfo.php) to produce **`PrintPilotAgent-Setup.exe`**.
3. On a shopkeeper PC, run `PrintPilotAgent-Setup.exe`, enter their **6-digit Pairing Code** (demo default: `123456`), and the Windows Service auto-starts and registers all connected USB/LAN printers automatically.

## 4. Deploy Backend with Docker

```bash
cp .env.example .env
# Edit .env with your Meta WhatsApp Cloud API tokens and set REQUIRE_AGENT_AUTH=true
docker build -t printpilot-backend .
docker run -d -p 8000:8000 --env-file .env -v printpilot_data:/data printpilot-backend
```
