# Builds the files the installer packs (WORKPLAN P2-8). Run on Windows from the repo root:
#   powershell -ExecutionPolicy Bypass -File installer\build.ps1
# Needs: Python 3.12 (x64) on PATH, internet (downloads the embeddable Python and the wheels), Inno Setup 6 (ISCC).
# Output: installer\build\ (python\, app\, launcher.py, ...) and installer\Output\AiFyn-MIS-Setup-<version>.exe
$ErrorActionPreference = "Stop"
$PyVer = "3.12.10"
$Root = Split-Path -Parent $PSScriptRoot
$B = Join-Path $PSScriptRoot "build"
if (Test-Path $B) { Remove-Item -Recurse -Force $B }
New-Item -ItemType Directory -Force -Path "$B\python" | Out-Null

# 1. Embeddable Python (official zip from python.org)
$zip = Join-Path $env:TEMP "python-$PyVer-embed-amd64.zip"
Invoke-WebRequest -Uri "https://www.python.org/ftp/python/$PyVer/python-$PyVer-embed-amd64.zip" -OutFile $zip
Expand-Archive -Path $zip -DestinationPath "$B\python" -Force
# let the embedded Python see Lib\site-packages and the app folder it is started in
$pth = Get-ChildItem "$B\python" -Filter "python*._pth" | Select-Object -First 1
@("python312.zip", ".", "Lib\site-packages", "import site") | Set-Content -Encoding ascii $pth.FullName

# 2. Wheels for the server and the licence check (exact pins from requirements.txt), for this Python
python -m pip install --only-binary=:all: --platform win_amd64 --python-version 3.12 --implementation cp `
  --target "$B\python\Lib\site-packages" fastapi==0.163.2 uvicorn==0.54.0 pydantic==2.14.3 cryptography==50.0.1 pip
if ($LASTEXITCODE -ne 0) { throw "pip could not fetch the wheels" }

# 3. The app (no data, tests, caches) - same rules as the update packages
python -c "import sys,zipfile,io; sys.path.insert(0, r'$Root\tools'); import build_release as B; zipfile.ZipFile(io.BytesIO(B.build_zip())).extractall(r'$B\app')"
if ($LASTEXITCODE -ne 0) { throw "could not pack the app" }
Copy-Item "$Root\app\launcher.py" "$B\launcher.py"
Copy-Item "$PSScriptRoot\migrate_old.py" "$B\migrate_old.py"
Copy-Item "$PSScriptRoot\register-task.ps1" "$B\register-task.ps1"
$ver = (python -c "import sys; sys.path.insert(0, r'$Root\tools'); import build_release as B; print(B.app_version())").Trim()
if ($LASTEXITCODE -ne 0 -or -not $ver) { throw "could not read the app version" }
Write-Host "App version $ver"

# 4. Compile the installer
$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { $iscc = "ISCC.exe" }
& $iscc "/DAppVersion=$ver" "$PSScriptRoot\aifyn-mis.iss"
if ($LASTEXITCODE -ne 0) { throw "ISCC failed" }
