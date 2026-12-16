#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$SkipSampleGeneration
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $ProjectDir

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Fuzzy-ZUGFeRD - Complete Windows Environment Installer" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

function Refresh-SessionPath {
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $combined = @($userPath, $machinePath) -join ";"
    $env:Path = $combined
}

function Add-ToUserPathIfMissing([string]$DirPath) {
    if (-not $DirPath -or -not (Test-Path $DirPath)) { return }
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $parts = if ($userPath) { $userPath -split ";" } else { @() }
    $exists = $false
    foreach ($p in $parts) {
        if ($p.TrimEnd("\") -ieq $DirPath.TrimEnd("\")) {
            $exists = $true
            break
        }
    }
    if (-not $exists) {
        $newUserPath = if ($userPath) { "$userPath;$DirPath" } else { $DirPath }
        [Environment]::SetEnvironmentVariable("Path", $newUserPath, "User")
        Write-Host "  Added to User PATH: $DirPath" -ForegroundColor DarkGray
    }
    if (($env:Path -split ";") -notcontains $DirPath) {
        $env:Path = "$DirPath;$env:Path"
    }
}

function Install-WingetPackage([string]$PackageId, [string]$DisplayName) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "winget (Windows Package Manager) was not found. Please install $DisplayName manually and re-run install_windows.bat."
    }
    Write-Host "  Installing $DisplayName ($PackageId) via winget..." -ForegroundColor Yellow
    & winget install --exact --id $PackageId --accept-package-agreements --accept-source-agreements --disable-interactivity
    Refresh-SessionPath
}

function Find-RealPython {
    # Test py launcher and python executables while ignoring the empty WindowsApps Microsoft Store stub
    $candidates = @(
        @("py", "-3.12"),
        @("py", "-3.11"),
        @("py", "-3.13"),
        @("py", "-3"),
        @("python", $null),
        @("python3", $null)
    )
    foreach ($cand in $candidates) {
        $exe = $cand[0]
        $arg = $cand[1]
        if (Get-Command $exe -ErrorAction SilentlyContinue) {
            try {
                $checkCode = "import sys; assert sys.version_info >= (3, 11); print(sys.executable)"
                $out = if ($arg) { & $exe $arg -c $checkCode 2>$null } else { & $exe -c $checkCode 2>$null }
                if ($LASTEXITCODE -eq 0 -and $out -and ($out -notmatch "WindowsApps")) {
                    return $out.Trim()
                }
            } catch {}
        }
    }
    # Check standard per-user / system Python install folders
    $searchRoots = @("$env:LOCALAPPDATA\Programs\Python", "$env:ProgramFiles")
    foreach ($root in $searchRoots) {
        if (Test-Path $root) {
            $found = Get-ChildItem -Path $root -Filter "python.exe" -Recurse -Depth 2 -ErrorAction SilentlyContinue |
                Where-Object { $_.FullName -match "Python31[123]" } |
                Sort-Object FullName -Descending |
                Select-Object -First 1
            if ($found) { return $found.FullName }
        }
    }
    return $null
}

function Find-Ghostscript {
    foreach ($cmd in @("gswin64c", "gswin32c", "gs")) {
        $c = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($c) { return $c.Source }
    }
    foreach ($root in @("$env:ProgramFiles\gs", "${env:ProgramFiles(x86)}\gs")) {
        if (Test-Path $root) {
            $found = Get-ChildItem -Path $root -Filter "gswin*c.exe" -Recurse -Depth 3 -ErrorAction SilentlyContinue |
                Sort-Object FullName -Descending |
                Select-Object -First 1
            if ($found) { return $found.FullName }
        }
    }
    return $null
}

function Find-Qpdf {
    $c = Get-Command qpdf -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    foreach ($root in @("$env:ProgramFiles", "${env:ProgramFiles(x86)}", "$env:LOCALAPPDATA")) {
        if ($root -and (Test-Path $root)) {
            $found = Get-ChildItem -Path $root -Filter "qpdf.exe" -Recurse -Depth 3 -ErrorAction SilentlyContinue |
                Sort-Object FullName -Descending |
                Select-Object -First 1
            if ($found) { return $found.FullName }
        }
    }
    return $null
}

function Find-Tesseract {
    $c = Get-Command tesseract -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    $paths = @(
        "$env:ProgramFiles\Tesseract-OCR\tesseract.exe",
        "${env:ProgramFiles(x86)}\Tesseract-OCR\tesseract.exe",
        "$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe"
    )
    foreach ($p in $paths) {
        if (Test-Path $p) { return $p }
    }
    return $null
}

function Find-Java {
    $c = Get-Command java -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    if ($env:JAVA_HOME -and (Test-Path (Join-Path $env:JAVA_HOME "bin\java.exe"))) {
        return (Join-Path $env:JAVA_HOME "bin\java.exe")
    }
    foreach ($vendor in @("Eclipse Adoptium", "Microsoft", "Java")) {
        $root = Join-Path $env:ProgramFiles $vendor
        if (Test-Path $root) {
            $found = Get-ChildItem -Path $root -Filter "java.exe" -Recurse -Depth 3 -ErrorAction SilentlyContinue |
                Sort-Object FullName -Descending |
                Select-Object -First 1
            if ($found) { return $found.FullName }
        }
    }
    return $null
}

Refresh-SessionPath

# ------------------------------------------------------------
# [1/6] Python 3.11+
# ------------------------------------------------------------
Write-Host "`n[1/6] Checking Python 3.11+..." -ForegroundColor Cyan
$PythonExe = Find-RealPython
if (-not $PythonExe) {
    Install-WingetPackage -PackageId "Python.Python.3.12" -DisplayName "Python 3.12"
    $PythonExe = Find-RealPython
}
if (-not $PythonExe) {
    throw "Python 3.11+ could not be found after installation. Install Python 3.12 from https://www.python.org/downloads/ (check 'Add python.exe to PATH') and re-run."
}
Write-Host "  Found Python: $PythonExe" -ForegroundColor Green

# ------------------------------------------------------------
# [2/6] Ghostscript + QPDF (for PDF/A-3b conversion & ocrmypdf)
# ------------------------------------------------------------
Write-Host "`n[2/6] Checking Ghostscript & QPDF (PDF/A-3b conversion)..." -ForegroundColor Cyan
$GsExe = Find-Ghostscript
if (-not $GsExe) {
    Install-WingetPackage -PackageId "ArtifexSoftware.Ghostscript" -DisplayName "Ghostscript"
    $GsExe = Find-Ghostscript
}
if ($GsExe) {
    Add-ToUserPathIfMissing (Split-Path -Parent $GsExe)
    Write-Host "  Found Ghostscript: $GsExe" -ForegroundColor Green
} else {
    Write-Warning "Ghostscript was not detected automatically. Install Artifex Ghostscript (64-bit) if PDF/A-3 conversion fails."
}

$QpdfExe = Find-Qpdf
if (-not $QpdfExe) {
    try {
        Install-WingetPackage -PackageId "QPDF.QPDF" -DisplayName "QPDF"
        $QpdfExe = Find-Qpdf
    } catch {
        Write-Host "  Note: QPDF optional install skipped (Ghostscript fallback will be used)." -ForegroundColor DarkYellow
    }
}
if ($QpdfExe) {
    Add-ToUserPathIfMissing (Split-Path -Parent $QpdfExe)
    Write-Host "  Found QPDF: $QpdfExe" -ForegroundColor Green
}

# ------------------------------------------------------------
# [3/6] Tesseract OCR + German/English language models (deu+eng)
# ------------------------------------------------------------
Write-Host "`n[3/6] Checking Tesseract OCR + German/English language packs..." -ForegroundColor Cyan
$TessExe = Find-Tesseract
if (-not $TessExe) {
    Install-WingetPackage -PackageId "UB-Mannheim.TesseractOCR" -DisplayName "Tesseract OCR"
    $TessExe = Find-Tesseract
}
if ($TessExe) {
    Add-ToUserPathIfMissing (Split-Path -Parent $TessExe)
    Write-Host "  Found Tesseract: $TessExe" -ForegroundColor Green
} else {
    throw "Tesseract OCR could not be located. Install from https://github.com/UB-Mannheim/tesseract/wiki and re-run."
}

# Ensure both 'deu' and 'eng' traineddata are available in a single valid tessdata directory
$LocalTessdata = Join-Path $ProjectDir "tools\tessdata"
$SysTessdata = Join-Path (Split-Path -Parent $TessExe) "tessdata"
$SysHasDeu = (Test-Path (Join-Path $SysTessdata "deu.traineddata")) -and ((Get-Item (Join-Path $SysTessdata "deu.traineddata")).Length -gt 50000)
$SysHasEng = (Test-Path (Join-Path $SysTessdata "eng.traineddata")) -and ((Get-Item (Join-Path $SysTessdata "eng.traineddata")).Length -gt 50000)

if (-not ($SysHasDeu -and $SysHasEng)) {
    New-Item -ItemType Directory -Force -Path $LocalTessdata | Out-Null
    foreach ($lang in @("deu", "eng", "osd")) {
        $destFile = Join-Path $LocalTessdata "$lang.traineddata"
        $needLang = $true
        if (Test-Path $destFile) {
            if ((Get-Item $destFile).Length -gt 50000) {
                $needLang = $false
            } else {
                Remove-Item -Force $destFile
            }
        }
        if ($needLang) {
            $sysCopy = Join-Path $SysTessdata "$lang.traineddata"
            if ((Test-Path $sysCopy) -and ((Get-Item $sysCopy).Length -gt 50000)) {
                Copy-Item -Path $sysCopy -Destination $destFile -Force
                Write-Host "  Copied '$lang.traineddata' into tools\tessdata" -ForegroundColor DarkGray
            } else {
                $url = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/$lang.traineddata"
                Write-Host "  Downloading Tesseract '$lang.traineddata' into tools\tessdata..." -ForegroundColor Yellow
                Invoke-WebRequest -Uri $url -OutFile $destFile -UseBasicParsing
            }
        }
    }
    $env:TESSDATA_PREFIX = $LocalTessdata
    Write-Host "  Verified local German + English tessdata in $LocalTessdata" -ForegroundColor Green
} else {
    Write-Host "  German (deu) and English (eng) OCR languages are installed in $SysTessdata." -ForegroundColor Green
}

# ------------------------------------------------------------
# [4/6] Java 17+ Runtime & Mustang-CLI-2.26.0.jar
# ------------------------------------------------------------
Write-Host "`n[4/6] Checking Java Runtime & Mustang-CLI Validator..." -ForegroundColor Cyan
$JavaExe = Find-Java
if (-not $JavaExe) {
    Install-WingetPackage -PackageId "EclipseAdoptium.Temurin.21.JRE" -DisplayName "Eclipse Temurin Java 21 JRE"
    $JavaExe = Find-Java
}
if ($JavaExe) {
    Add-ToUserPathIfMissing (Split-Path -Parent $JavaExe)
    Write-Host "  Found Java: $JavaExe" -ForegroundColor Green
} else {
    Write-Warning "Java runtime not found. Install Java 17+ (Temurin JRE) to enable offline Mustang-CLI validation."
}

$ToolsDir = Join-Path $ProjectDir "tools"
New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null
$MustangJar = Join-Path $ToolsDir "Mustang-CLI-2.26.0.jar"
$ExpectedSha = "42D7868CB68264874A7B8CAB4C3587B03B23CCC7CD72373DA917F66758BB9736"

$NeedDownload = $true
if (Test-Path $MustangJar) {
    $CurrentSha = (Get-FileHash -Algorithm SHA256 $MustangJar).Hash
    if ($CurrentSha -ieq $ExpectedSha) {
        $NeedDownload = $false
    } else {
        Remove-Item -Force $MustangJar
    }
}
if ($NeedDownload) {
    Write-Host "  Downloading Mustang-CLI-2.26.0.jar (~56 MB)..." -ForegroundColor Yellow
    Invoke-WebRequest -Uri "https://www.mustangproject.org/deploy/Mustang-CLI-2.26.0.jar" -OutFile $MustangJar -UseBasicParsing
    $ActualSha = (Get-FileHash -Algorithm SHA256 $MustangJar).Hash
    if ($ActualSha -ine $ExpectedSha) {
        Remove-Item -Force $MustangJar
        throw "SHA-256 verification failed for Mustang-CLI-2.26.0.jar (got $ActualSha)"
    }
}
Write-Host "  Verified Mustang-CLI-2.26.0.jar (SHA-256 OK)" -ForegroundColor Green

# ------------------------------------------------------------
# [5/6] Python Virtual Environment (.venv) & Dependencies
# ------------------------------------------------------------
Write-Host "`n[5/6] Setting up Python virtual environment (.venv) and packages..." -ForegroundColor Cyan
$VenvDir = Join-Path $ProjectDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"

if (Test-Path $VenvDir) {
    $venvOk = $false
    if (Test-Path $VenvPython) {
        try {
            & $VenvPython -c "import sys" 2>$null
            if ($LASTEXITCODE -eq 0) { $venvOk = $true }
        } catch {}
    }
    if (-not $venvOk) {
        Write-Host "  Removing broken .venv directory..." -ForegroundColor Yellow
        Remove-Item -Recurse -Force $VenvDir
    }
}

if (-not (Test-Path $VenvPython)) {
    & $PythonExe -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "Failed to create Python virtual environment in .venv" }
}

& $VenvPython -m pip install --upgrade pip setuptools wheel
if ($LASTEXITCODE -ne 0) { throw "Failed to upgrade pip/setuptools/wheel" }

& $VenvPython -m pip install -e ".[dev]"
if ($LASTEXITCODE -ne 0) { throw "Failed to install Fuzzy-ZUGFeRD Python dependencies" }

# ------------------------------------------------------------
# [6/6] Sample Fixtures & Environment Doctor Check
# ------------------------------------------------------------
Write-Host "`n[6/6] Generating sample invoices & running ZUGFeRD Doctor check..." -ForegroundColor Cyan
if (-not $SkipSampleGeneration) {
    & $VenvPython (Join-Path $ProjectDir "scripts\generate_sample_fixtures.py")
}

$ZugferdCli = Join-Path $VenvDir "Scripts\zugferd-map.exe"
& $ZugferdCli doctor
if ($LASTEXITCODE -ne 0) {
    throw "Environment doctor reported missing required components."
}

Write-Host "`n============================================================" -ForegroundColor Green
Write-Host "  Windows installation complete! Run start_server.bat now." -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
