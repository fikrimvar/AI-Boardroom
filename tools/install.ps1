param(
    [switch]$NonInteractive,
    [switch]$Shortcut,
    [switch]$SkipShortcut,
    [switch]$SkipPipInstall,
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$VenvDir = Join-Path $RepoRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$LockFile = Join-Path $RepoRoot "requirements-lock.txt"
$ReqFile = Join-Path $RepoRoot "requirements.txt"

Write-Host ""
Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "  AI-Boardroom — Sifirdan Kurulum Yardimcisi" -ForegroundColor Cyan
Write-Host "==================================================" -ForegroundColor Cyan
Write-Host "Calisma dizini: $RepoRoot"
Write-Host ""

function Find-Python312 {
    param([string]$Explicit)
    if ($Explicit) {
        if (-not (Test-Path -LiteralPath $Explicit)) {
            throw "Belirtilen Python yolu bulunamadi: $Explicit"
        }
        $ver = & $Explicit -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $ver) {
            throw "Belirtilen Python calistirilamadi: $Explicit"
        }
        $parts = $ver.Trim().Split(".")
        if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 12)) {
            throw "Python 3.12 veya uzeri gerekli (bulunan: $ver)."
        }
        return @{ Cmd = $Explicit; Args = @(); Version = $ver.Trim() }
    }

    $candidates = @(
        @{ Cmd = "py"; Args = @("-3.12") },
        @{ Cmd = "py"; Args = @("-3") },
        @{ Cmd = "python"; Args = @() },
        @{ Cmd = "python3"; Args = @() }
    )
    foreach ($cand in $candidates) {
        $found = Get-Command $cand.Cmd -ErrorAction SilentlyContinue
        if (-not $found) { continue }
        try {
            $ver = & $cand.Cmd @($cand.Args + @("-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")) 2>$null
            if ($LASTEXITCODE -eq 0 -and $ver) {
                $parts = $ver.Trim().Split(".")
                if ([int]$parts[0] -gt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 12)) {
                    return @{ Cmd = $cand.Cmd; Args = $cand.Args; Version = $ver.Trim() }
                }
            }
        } catch {
            continue
        }
    }
    throw "Python 3.12+ bulunamadi. Lutfen https://www.python.org/downloads/ adresinden Python 3.12 kurup 'Add python.exe to PATH' secenegini isaretleyin."
}

# 1. Python 3.12+ check
$py = Find-Python312 -Explicit $PythonExe
Write-Host "[1/5] Python $($py.Version) dogrulandi ($($py.Cmd))." -ForegroundColor Green

# 2. Create or repair .venv idempotently (preserves valid .venv and ~/.yz_panel settings)
$venvHealthy = $false
if (Test-Path -LiteralPath $VenvPython) {
    try {
        & $VenvPython -E -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) {
            $venvHealthy = $true
        }
    } catch {
        $venvHealthy = $false
    }
}
if (-not $venvHealthy) {
    if (Test-Path -LiteralPath $VenvDir) {
        Write-Host "[2/5] Mevcut .venv bozuk veya Python < 3.12; yeniden olusturuluyor..." -ForegroundColor Yellow
        & $py.Cmd @($py.Args + @("-m", "venv", "--clear", $VenvDir))
    } else {
        Write-Host "[2/5] Proje sanal ortami (.venv) olusturuluyor..." -ForegroundColor Yellow
        & $py.Cmd @($py.Args + @("-m", "venv", $VenvDir))
    }
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $VenvPython)) {
        throw "Sanal ortam (.venv) olusturulamadi."
    }
    Write-Host "      .venv hazir." -ForegroundColor Green
} else {
    Write-Host "[2/5] Mevcut .venv dogrulandi (Python 3.12+) — korunuyor (kullanici ayarlariniz etkilenmez)." -ForegroundColor Green
}

# 3. Install pinned dependencies
if ($SkipPipInstall) {
    Write-Host "[3/5] Paket kurulumu (-SkipPipInstall) atlandi." -ForegroundColor Yellow
} else {
    $targetReq = if (Test-Path -LiteralPath $LockFile) { $LockFile } else { $ReqFile }
    Write-Host "[3/5] Bagimliliklar yukleniyor ($(Split-Path -Leaf $targetReq))..." -ForegroundColor Yellow
    & $VenvPython -E -X utf8 -m pip install -r $targetReq
    if ($LASTEXITCODE -ne 0) {
        throw "Python bagimliliklari yuklenirken hata olustu."
    }
    Write-Host "      Bagimliliklar hazir." -ForegroundColor Green
}

# 4. Health check (import core + web app)
Write-Host "[4/5] Uygulama saglik kontrolu yapiliyor..." -ForegroundColor Yellow
& $VenvPython -E -X utf8 -c "import ai_boardroom, ai_boardroom.web.app; print('OK')"
if ($LASTEXITCODE -ne 0) {
    throw "ai_boardroom modulu yuklenemedi."
}
Write-Host "      Cekirdek ve modern web arayuzu dogrulandi." -ForegroundColor Green

# 5. Read-only environment check for optional CLI agents & local LLM servers
Write-Host "[5/5] Istege bagli CLI ajanlari ve yerel LLM durumu (salt okunur kontrol):" -ForegroundColor Cyan

$codexCmd = Get-Command "codex.exe", "codex.cmd", "codex" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $codexCmd -and $env:APPDATA) {
    $cand = Join-Path $env:APPDATA "npm\codex.cmd"
    if (Test-Path -LiteralPath $cand) { $codexCmd = $cand }
}
if ($codexCmd) {
    Write-Host "  [HAZIR]   Codex CLI bulundu (oturum kontrolu icin: codex login status)" -ForegroundColor Green
} else {
    Write-Host "  [YOK]     Codex CLI kurulu degil (istege bagli: npm install -g @openai/codex && codex login)" -ForegroundColor DarkYellow
}

$agyCmd = Get-Command "agy.exe", "agy.cmd", "agy" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $agyCmd -and $env:LOCALAPPDATA) {
    $cand = Join-Path $env:LOCALAPPDATA "agy\bin\agy.exe"
    if (Test-Path -LiteralPath $cand) { $agyCmd = $cand }
}
if ($agyCmd) {
    Write-Host "  [HAZIR]   Antigravity CLI (agy) bulundu" -ForegroundColor Green
} else {
    Write-Host "  [YOK]     Antigravity CLI kurulu degil (istege bagli: https://antigravity.google)" -ForegroundColor DarkYellow
}

$ollamaCmd = Get-Command "ollama.exe", "ollama" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($ollamaCmd) {
    Write-Host "  [HAZIR]   Ollama bulundu (Ayarlar -> Yerel/Ozel Saglayici ile baglayabilirsiniz)" -ForegroundColor Green
} else {
    Write-Host "  [BILGI]   Ollama bulunamadi (yerel LLM icin istege bagli: https://ollama.com)" -ForegroundColor Gray
}

# Optional desktop shortcut
$createShortcut = $false
if ($Shortcut) {
    $createShortcut = $true
} elseif (-not $SkipShortcut -and -not $NonInteractive) {
    Write-Host ""
    $ans = Read-Host "Masaustune simgeli AI-Boardroom kisayolu olusturulsun mu? (E/H)"
    if ($ans -match '^(e|evet|y|yes)$') {
        $createShortcut = $true
    }
}

if ($createShortcut) {
    $shortcutScript = Join-Path $RepoRoot "tools\create_windows_shortcut.ps1"
    if (Test-Path -LiteralPath $shortcutScript) {
        & $shortcutScript
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[UYARI] Masaustu kisayolu olusturulamadi; daha sonra 'Baslat.bat --kisayol' ile deneyebilirsiniz." -ForegroundColor Yellow
        }
    }
}

Write-Host ""
Write-Host "Kurulum tamamlandi! Uygulamayi baslatmak icin 'Baslat.bat' dosyasina cift tiklayin." -ForegroundColor Green
if (-not $NonInteractive) {
    Write-Host ""
    $launch = Read-Host "Uygulamayi simdi baslatmak ister misiniz? (E/H)"
    if ($launch -match '^(e|evet|y|yes)$') {
        Start-Process -FilePath (Join-Path $RepoRoot "Baslat.bat")
    }
}
exit 0
