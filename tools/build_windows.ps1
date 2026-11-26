$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Python = Join-Path $Root '.venv312\Scripts\python.exe'
if (-not (Test-Path $Python)) {
    $Python = 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1123-915-0_26.1123.915.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe'
}
if (-not (Test-Path $Python)) { throw '找不到 Python 3.12；请先按 README 安装依赖。' }
$env:PYTHONPATH = "$Root\.local\site;$Root\src;$Root"
& $Python -m PyInstaller --noconfirm --clean --onedir --windowed `
    --name EndfieldLuckAnalyzer `
    --paths "$Root\src" --paths "$Root\.local\site" `
    --add-data "$Root\src\endfield_luck\resources;endfield_luck\resources" `
    "$Root\desktop.py"
Write-Host "已生成: $Root\dist\EndfieldLuckAnalyzer\EndfieldLuckAnalyzer.exe"
