<#
.SYNOPSIS
    Backup, Verify, and Rollback tool for VANTA Clips 1.1.2 -> 1.2.0 upgrade.
.DESCRIPTION
    Creates a SHA-256 verified snapshot of installed application files, SQLite database
    (via SQLite Online Backup API for WAL safety), user settings/profile/templates/secrets,
    and MCP client configs (Codex & Antigravity), and supports verified rollback.
    Large project media files (source.mp4 / exports) are never deleted or overwritten.
#>
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet("Backup", "Verify", "Rollback")]
    [string]$Action,

    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "VANTA Clips"),
    [string]$DataDir = "",
    [string]$BackupDir = "",
    [string]$AntigravityConfig = (Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json"),
    [string]$CodexConfig = (Join-Path $env:USERPROFILE ".codex\config.toml"),
    [string]$PythonExe = "",
    [switch]$SkipRegistry
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($DataDir)) {
    $DataDir = Join-Path $InstallDir "data"
}

if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    $venvPy = Join-Path $InstallDir ".venv\Scripts\python.exe"
    if (Test-Path $venvPy) { $PythonExe = $venvPy }
    else { $PythonExe = "python" }
}

function Get-FileSha256([string]$Path) {
    return (Get-FileHash -Path $Path -Algorithm SHA256).Hash
}

function Copy-TrackedFile([string]$Src, [string]$Dst, [string]$Category, [System.Collections.ArrayList]$Manifest) {
    if (-not (Test-Path $Src -PathType Leaf)) { return }
    $parent = Split-Path -Parent $Dst
    if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
    Copy-Item -Path $Src -Destination $Dst -Force
    $null = $Manifest.Add([ordered]@{
        category = $Category
        relative = $Dst
        source = $Src
        sha256 = (Get-FileSha256 $Dst)
        size = (Get-Item $Dst).Length
    })
}

function Copy-TrackedTree([string]$SrcDir, [string]$DstDir, [string]$Category, [System.Collections.ArrayList]$Manifest) {
    if (-not (Test-Path $SrcDir -PathType Container)) { return }
    $files = Get-ChildItem -Path $SrcDir -Recurse -File | Where-Object { $_.FullName -notmatch "\\__pycache__\\" }
    foreach ($f in $files) {
        $rel = $f.FullName.Substring($SrcDir.Length).TrimStart('\')
        $dst = Join-Path $DstDir $rel
        Copy-TrackedFile -Src $f.FullName -Dst $dst -Category $Category -Manifest $Manifest
    }
}

function Test-BackupManifest([string]$Root) {
    $mPath = Join-Path $Root "manifest.json"
    if (-not (Test-Path $mPath)) { throw "Manifest not found: $mPath" }
    $m = Get-Content -Path $mPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $checked = 0
    foreach ($item in $m.files) {
        $full = Join-Path $Root $item.backup_rel
        if (-not (Test-Path $full)) { throw "Missing backup file: $($item.backup_rel)" }
        $actual = Get-FileSha256 $full
        if ($actual -ne $item.sha256) {
            throw "Checksum mismatch for $($item.backup_rel): expected $($item.sha256), got $actual"
        }
        $checked++
    }
    # Verify SQLite backup integrity
    $dbBak = Join-Path $Root "data\vanta.db"
    if (Test-Path $dbBak) {
        $res = & $PythonExe -c "import sqlite3, sys; c=sqlite3.connect(sys.argv[1]); r=c.execute('PRAGMA integrity_check').fetchone()[0]; print(r); sys.exit(0 if r=='ok' else 1)" $dbBak
        if ($LASTEXITCODE -ne 0) { throw "SQLite integrity_check failed on backup DB: $res" }
    }
    Write-Host "Backup verified OK ($checked files, SQLite integrity_check=ok): $Root" -ForegroundColor Green
    return $m
}

if ($Action -eq "Backup") {
    if ([string]::IsNullOrWhiteSpace($BackupDir)) {
        $ts = Get-Date -Format "yyyyMMdd_HHmmss"
        $BackupDir = Join-Path (Split-Path -Parent $InstallDir) "VANTA_Clips_Backup_$ts"
    }
    if (Test-Path $BackupDir) { throw "Backup directory already exists: $BackupDir" }
    New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null

    $entries = New-Object System.Collections.ArrayList

    # 1. Application files (1.1.2 / current install)
    $appRoot = Join-Path $BackupDir "app"
    foreach ($f in @("VANTA-Clips.exe", "vanta.py", "vanta_mcp.py", "requirements.txt", "vanta_icon.ico", "Uninstall-VANTA-Clips.cmd", "portable.flag")) {
        Copy-TrackedFile -Src (Join-Path $InstallDir $f) -Dst (Join-Path $appRoot $f) -Category "app" -Manifest $entries
    }
    Copy-TrackedTree -SrcDir (Join-Path $InstallDir "vanta_backend") -DstDir (Join-Path $appRoot "vanta_backend") -Category "app" -Manifest $entries
    Copy-TrackedTree -SrcDir (Join-Path $InstallDir "frontend") -DstDir (Join-Path $appRoot "frontend") -Category "app" -Manifest $entries

    # 2. User data metadata, secrets, and consistent SQLite online backup
    $dataOut = Join-Path $BackupDir "data"
    New-Item -ItemType Directory -Force -Path $dataOut | Out-Null
    foreach ($f in @("settings.json", "streamer_profile.json", "user_templates.json", "secrets.dpapi", "agents.json", "client_tokens.dpapi")) {
        Copy-TrackedFile -Src (Join-Path $DataDir $f) -Dst (Join-Path $dataOut $f) -Category "data" -Manifest $entries
    }

    $srcDb = Join-Path $DataDir "vanta.db"
    if (Test-Path $srcDb) {
        $dstDb = Join-Path $dataOut "vanta.db"
        & $PythonExe -c "import sqlite3, sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" $srcDb $dstDb
        if ($LASTEXITCODE -ne 0) { throw "SQLite online backup failed" }
        $null = $entries.Add([ordered]@{
            category = "data"
            relative = $dstDb
            source = $srcDb
            sha256 = (Get-FileSha256 $dstDb)
            size = (Get-Item $dstDb).Length
        })
    }

    # 3. MCP client configs (Codex & Antigravity)
    $cfgOut = Join-Path $BackupDir "mcp_configs"
    Copy-TrackedFile -Src $AntigravityConfig -Dst (Join-Path $cfgOut "mcp_config.json") -Category "mcp_config" -Manifest $entries
    Copy-TrackedFile -Src $CodexConfig -Dst (Join-Path $cfgOut "config.toml") -Category "mcp_config" -Manifest $entries

    # 4. Registry Uninstall key (optional)
    $regData = $null
    if (-not $SkipRegistry) {
        $regPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\VANTAClips"
        if (Test-Path $regPath) {
            $props = Get-ItemProperty -Path $regPath
            $regData = [ordered]@{}
            foreach ($k in @("DisplayName", "DisplayVersion", "Publisher", "InstallLocation", "DisplayIcon", "UninstallString", "NoModify", "NoRepair")) {
                if ($null -ne $props.$k) { $regData[$k] = $props.$k }
            }
        }
    }

    # Normalize relative paths inside manifest
    $manifestFiles = @()
    foreach ($e in $entries) {
        $rel = $e.relative.Substring($BackupDir.Length).TrimStart('\')
        $manifestFiles += [ordered]@{
            category = $e.category
            backup_rel = $rel
            source = $e.source
            sha256 = $e.sha256
            size = $e.size
        }
    }

    $manifest = [ordered]@{
        schema_version = 1
        created_at = (Get-Date).ToString("o")
        install_dir = $InstallDir
        data_dir = $DataDir
        antigravity_config = $AntigravityConfig
        codex_config = $CodexConfig
        registry = $regData
        files = $manifestFiles
    }
    $manifest | ConvertTo-Json -Depth 6 | Set-Content -Path (Join-Path $BackupDir "manifest.json") -Encoding UTF8

    Test-BackupManifest -Root $BackupDir | Out-Null
    Write-Output $BackupDir
}
elseif ($Action -eq "Verify") {
    if ([string]::IsNullOrWhiteSpace($BackupDir)) { throw "-BackupDir is required for Verify" }
    Test-BackupManifest -Root $BackupDir | Out-Null
}
elseif ($Action -eq "Rollback") {
    if ([string]::IsNullOrWhiteSpace($BackupDir)) { throw "-BackupDir is required for Rollback" }
    $m = Test-BackupManifest -Root $BackupDir

    if ((Test-Path -LiteralPath (Join-Path $InstallDir "runtime.sha256")) -or
        (Test-Path -LiteralPath (Join-Path $InstallDir ".updating")) -or
        (Test-Path -LiteralPath (Join-Path $InstallDir "bin\vanta-stream-worker.exe"))) {
        throw "Legacy 1.1.2 rollback cannot safely restore 1.4 runtime. See RC3_HANDOFF.md."
    }

    # Remove 1.2-only code directories before restoring 1.1.2 app files (never touch data/projects or data/exports!)
    foreach ($sub in @("vanta_backend", "frontend")) {
        $target = Join-Path $InstallDir $sub
        if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Recurse -Force }
    }
    foreach ($extra in @("vanta_mcp.py", ".venv")) {
        $target = Join-Path $InstallDir $extra
        if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Recurse -Force }
    }

    # Remove SQLite WAL/SHM sidecars before restoring vanta.db
    foreach ($sidecar in @("vanta.db-wal", "vanta.db-shm")) {
        $p = Join-Path $DataDir $sidecar
        if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue }
    }

    # Restore all backed-up files
    foreach ($item in $m.files) {
        $src = Join-Path $BackupDir $item.backup_rel
        $dst = $item.source
        $parent = Split-Path -Parent $dst
        if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
        Copy-Item -Path $src -Destination $dst -Force
        $restoredHash = Get-FileSha256 $dst
        if ($restoredHash -ne $item.sha256) {
            throw "Post-rollback checksum mismatch for $dst"
        }
    }

    # Restore Registry key if backed up
    if (-not $SkipRegistry -and $null -ne $m.registry) {
        $regPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\VANTAClips"
        if (-not (Test-Path $regPath)) { New-Item -Path $regPath -Force | Out-Null }
        foreach ($prop in $m.registry.PSObject.Properties) {
            Set-ItemProperty -Path $regPath -Name $prop.Name -Value $prop.Value
        }
    }

    # Verify restored SQLite DB integrity
    $restoredDb = Join-Path $DataDir "vanta.db"
    if (Test-Path $restoredDb) {
        $res = & $PythonExe -c "import sqlite3, sys; c=sqlite3.connect(sys.argv[1]); r=c.execute('PRAGMA integrity_check').fetchone()[0]; print(r); sys.exit(0 if r=='ok' else 1)" $restoredDb
        if ($LASTEXITCODE -ne 0) { throw "Restored SQLite integrity_check failed: $res" }
    }

    Write-Host "Rollback completed and verified successfully from: $BackupDir" -ForegroundColor Green
}
