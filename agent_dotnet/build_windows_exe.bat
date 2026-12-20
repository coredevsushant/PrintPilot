@echo off
setlocal
echo =========================================================
echo  PrintPilot .NET 8 Self-Contained Single-File EXE Builder
echo =========================================================
echo.

where dotnet >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] .NET 8 SDK is not installed on this build PC.
    echo Download from: https://dotnet.microsoft.com/en-us/download/dotnet/8.0
    pause
    exit /b 1
)

echo Building self-contained win-x64 PrintPilotAgent.exe...
dotnet publish PrintPilot.Agent.csproj ^
    -c Release ^
    -r win-x64 ^
    --self-contained true ^
    -p:PublishSingleFile=true ^
    -p:IncludeNativeLibrariesForSelfExtract=true ^
    -o dist\win-x64

if %errorlevel% neq 0 (
    echo [ERROR] Build failed!
    pause
    exit /b 1
)

echo.
echo [SUCCESS] Standalone EXE built at:
echo   agent_dotnet\dist\win-x64\PrintPilotAgent.exe
echo.
echo Next step (optional):
echo   1. Copy portable SumatraPDF.exe into agent_dotnet\dist\win-x64\
echo   2. Compile agent_dotnet\installer\PrintPilotSetup.iss with Inno Setup
echo      to produce PrintPilotAgent-Setup.exe for shopkeeper PCs!
pause
