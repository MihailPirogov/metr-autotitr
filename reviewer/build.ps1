# Сборка одного файла MetrReview.exe (PyInstaller --onefile).
# Перед сборкой положите рядом с app.py:
#   libmpv-2.dll  — libmpv x86_64 (например, mpv-dev от shinchiro: https://sourceforge.net/projects/mpv-player-windows/files/libmpv/)
#   vulkan-1.dll  — загрузчик Vulkan, нужен libmpv (скопируйте из C:\Windows\System32)
# Запуск:  powershell -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
python -m pip install -r requirements.txt
python -m PyInstaller --noconfirm --onefile --windowed --name MetrReview `
  --icon metrreview.ico --version-file version_info.txt `
  --add-data "metrreview.ico;." `
  --add-binary "libmpv-2.dll;." --add-binary "vulkan-1.dll;." `
  --paths . --hidden-import core --hidden-import review_guard --hidden-import mpv `
  --exclude-module numpy --exclude-module PIL `
  app.py
Write-Host "Готово: dist\MetrReview.exe"
