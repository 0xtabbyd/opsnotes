$ErrorActionPreference = "Stop"

Set-Location $PSScriptRoot

Write-Host "==> OpsNotes.exe (folder mode) をビルドします..." -ForegroundColor Cyan

$staticDir = Join-Path $PSScriptRoot "static"
$iconPath = Join-Path $staticDir "favicon.ico"

uv run --with-requirements requirements.txt --with pyinstaller --with pystray --with pillow pyinstaller `
  --noconfirm `
  --clean `
  --onedir `
  --noconsole `
  --name OpsNotes `
  --icon "$iconPath" `
  --specpath build `
  --add-data "$staticDir;static" `
  --collect-data pyfiglet `
  --hidden-import pystray._win32 `
  --hidden-import PIL.Image `
  --hidden-import uvicorn.logging `
  --hidden-import uvicorn.loops `
  --hidden-import uvicorn.loops.auto `
  --hidden-import uvicorn.protocols `
  --hidden-import uvicorn.protocols.http `
  --hidden-import uvicorn.protocols.http.auto `
  --hidden-import uvicorn.protocols.websockets `
  --hidden-import uvicorn.protocols.websockets.auto `
  --hidden-import uvicorn.lifespan `
  --hidden-import uvicorn.lifespan.on `
  server.py

if ($LASTEXITCODE -ne 0) {
  throw "PyInstaller build failed with exit code $LASTEXITCODE"
}

$distDir = Join-Path $PSScriptRoot "dist\OpsNotes"

# カスタムテーマ用 styles フォルダを外出しコピー
$distStyles = Join-Path $distDir "styles"
if (Test-Path $distStyles) {
  Remove-Item $distStyles -Recurse -Force
}
Copy-Item (Join-Path $PSScriptRoot "styles") $distStyles -Recurse -Force

# .env.example を同梱
Copy-Item (Join-Path $PSScriptRoot ".env.example") (Join-Path $distDir ".env.example") -Force

Write-Host ""
Write-Host "==> ビルド完了: $distDir\OpsNotes.exe" -ForegroundColor Green
Write-Host "    既存のDBを引き継ぐ場合は data\opsnotes.db を $distDir\data\opsnotes.db へコピーしてください。"
