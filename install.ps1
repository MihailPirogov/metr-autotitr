<#
  METR AutoTitr 2.0 — установка конвейера на Windows.

  Запуск из корня распакованного пакета (или репозитория):
      powershell -ExecutionPolicy Bypass -File .\install.ps1

  Что делает:
    * проверяет Python 3.10+, ffmpeg и видеокарту NVIDIA;
    * создаёт pipeline\venv и ставит зависимости из pipeline\requirements.txt;
    * создаёт config.ini, settings.ini, glossary.txt, backlog_exclude.txt из примеров (существующие не трогает);
    * скачивает словарь русских слов для проверки языка (tools\get_ru_words.py);
    * создаёт папки logs, state, work;
    * проверяет настройки (autotitr.py --check-config).

  Параметры:
    -Python <путь>       какой python.exe использовать (по умолчанию python из PATH)
    -SkipModels          не скачивать словарь русских слов
    -RegisterTasks       создать задачи планировщика для текущего пользователя:
                           METR-AutoTitr-NaTitr   — «На титр», каждые 5 минут
                           METR-AutoTitr-Archive  — архивный обработчик, при входе в систему
    -SkipCheck           не запускать проверку настроек в конце
#>
param(
    [string]$Python = "python",
    [switch]$SkipModels,
    [switch]$RegisterTasks,
    [switch]$SkipCheck
)
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$Root = $PSScriptRoot
$Pipe = Join-Path $Root "pipeline"
if (-not (Test-Path (Join-Path $Pipe "autotitr.py"))) { throw "Не найдена папка pipeline рядом с install.ps1" }

Write-Host "METR AutoTitr 2.0 — установка" -ForegroundColor Cyan

# ── Python ──
$pyver = & $Python -c "import sys; print('%d.%d' % sys.version_info[:2])"
if (-not $pyver) { throw "Python не найден. Установите Python 3.10 или новее с https://www.python.org/ и отметьте «Add to PATH»." }
$parts = $pyver.Split('.')
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 10)) { throw "Нужен Python 3.10 или новее, найден $pyver" }
Write-Host "Python $pyver"

# ── видеокарта ──
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    & nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
} else {
    Write-Warning "nvidia-smi не найден: для распознавания нужна видеокарта NVIDIA с драйвером CUDA 12."
}

# ── окружение ──
$Venv = Join-Path $Pipe "venv"
$VPy = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path $VPy)) {
    Write-Host "Создаю виртуальное окружение pipeline\venv…"
    & $Python -m venv $Venv
}
Write-Host "Ставлю зависимости (может занять несколько минут)…"
& $VPy -m pip install --upgrade pip --quiet
& $VPy -m pip install -r (Join-Path $Pipe "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Не удалось установить зависимости" }

# ── настройки ──
$pairs = @(
    @("config.example.ini", "config.ini"),
    @("settings.example.ini", "settings.ini"),
    @("glossary.example.txt", "glossary.txt"),
    @("backlog_exclude.example.txt", "backlog_exclude.txt")
)
foreach ($p in $pairs) {
    $src = Join-Path $Pipe $p[0]; $dst = Join-Path $Pipe $p[1]
    if ((Test-Path $src) -and -not (Test-Path $dst)) {
        Copy-Item $src $dst
        Write-Host "Создан pipeline\$($p[1])"
    }
}
foreach ($d in "logs", "state", "work", "work_backlog", "models") {
    New-Item -ItemType Directory -Force -Path (Join-Path $Pipe $d) | Out-Null
}

# ── словарь для проверки языка ──
$ru = Join-Path $Pipe "ru_words_cp1251.txt"
if (-not $SkipModels -and -not (Test-Path $ru)) {
    Write-Host "Скачиваю словарь русских слов…"
    try { & $VPy (Join-Path $Root "tools\get_ru_words.py") } catch { Write-Warning "Не удалось скачать словарь: $_" }
}

# ── ffmpeg ──
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue) -and -not (Test-Path "C:\Program Files\FFmpeg\bin\ffmpeg.exe")) {
    Write-Warning "ffmpeg не найден. Установите его и укажите путь в config.ini, раздел [программы]."
}

# ── задачи планировщика (по желанию) ──
if ($RegisterTasks) {
    $pythonw = Join-Path $Venv "Scripts\pythonw.exe"
    $a1 = New-ScheduledTaskAction -Execute $VPy -Argument ('"' + (Join-Path $Pipe "autotitr.py") + '"') -WorkingDirectory $Pipe
    $t1 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
    Register-ScheduledTask -TaskName "METR-AutoTitr-NaTitr" -Action $a1 -Trigger $t1 -Description "METR AutoTitr: папка «На титр»" -Force | Out-Null
    $a2 = New-ScheduledTaskAction -Execute $pythonw -Argument ('"' + (Join-Path $Pipe "backlog.py") + '"') -WorkingDirectory $Pipe
    $t2 = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    Register-ScheduledTask -TaskName "METR-AutoTitr-Archive" -Action $a2 -Trigger $t2 -Description "METR AutoTitr: архивный обработчик" -Force | Out-Null
    Write-Host "Задачи планировщика созданы: METR-AutoTitr-NaTitr, METR-AutoTitr-Archive"
}

Write-Host ""
Write-Host "Дальше:" -ForegroundColor Cyan
Write-Host "  1. Откройте pipeline\config.ini и укажите свои папки, путь к ffmpeg и путь к файлу с ключом DeepSeek."
Write-Host "  2. Проверьте: pipeline\venv\Scripts\python.exe pipeline\autotitr.py --check-config"
Write-Host "  3. Окно статуса: pipeline\venv\Scripts\pythonw.exe pipeline\backlog_gui.py"
Write-Host "  Подробно: docs\INSTALL_RU.md"

if (-not $SkipCheck) {
    Write-Host ""
    & $VPy (Join-Path $Pipe "autotitr.py") --check-config
}
