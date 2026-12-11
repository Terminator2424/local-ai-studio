# Construye el instalador: imagenes -> PyInstaller -> prueba de arranque -> Inno Setup.
# Uso (desde cualquier carpeta):  powershell -ExecutionPolicy Bypass -File installer\build_installer.ps1
param([switch]$SinExe)   # -SinExe reutiliza dist\LocalAIStudio ya construido
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root "venv\Scripts\python.exe"
$ver = (Select-String -Path "local_ai_studio\__init__.py" -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
"== Local AI Studio $ver =="

& $py installer\make_assets.py
if ($LASTEXITCODE -ne 0) { throw "make_assets.py fallo" }

if ($SinExe) { "Reutilizando dist\LocalAIStudio (sin reconstruir)" } else {
if (Test-Path dist\LocalAIStudio) { Remove-Item dist\LocalAIStudio -Recurse -Force }
cmd /c build_exe.bat
if (-not (Test-Path dist\LocalAIStudio\LocalAIStudio.exe)) { throw "PyInstaller no genero LocalAIStudio.exe" }

# Prueba de arranque en una copia con datos aislados (para no ensuciar dist\ ni el instalador)
$tmp = Join-Path $env:TEMP "las_smoke"
if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
Copy-Item dist\LocalAIStudio (Join-Path $tmp "app") -Recurse
New-Item -ItemType Directory (Join-Path $tmp "datos") | Out-Null
$env:LOCAL_AI_STUDIO_HOME = Join-Path $tmp "datos"
$p = Start-Process (Join-Path $tmp "app\LocalAIStudio.exe") -PassThru
Start-Sleep -Seconds 15
$vivo = -not $p.HasExited
if ($vivo) { Stop-Process -Id $p.Id -Force }
Remove-Item Env:LOCAL_AI_STUDIO_HOME
if (-not $vivo) { throw "La aplicacion empaquetada se cerro al arrancar (codigo $($p.ExitCode))" }
"Arranque del .exe: OK"
}

# Inno Setup
function Find-Iscc {
  @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
}
$iscc = Find-Iscc
if (-not $iscc) {
  winget install --id JRSoftware.InnoSetup -e --accept-source-agreements --accept-package-agreements
  $iscc = Find-Iscc
}
if (-not $iscc) { throw "No encuentro ISCC.exe (Inno Setup). Instalalo y repite." }
& $iscc "/DAppVersion=$ver" installer\LocalAIStudio.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup fallo" }

$f = Get-Item "installer\Output\LocalAIStudio-Setup-$ver.exe"
"Instalador: $($f.FullName)"
"Tamano: {0:N0} MB" -f ($f.Length / 1MB)
"SHA256: " + (Get-FileHash $f.FullName -Algorithm SHA256).Hash