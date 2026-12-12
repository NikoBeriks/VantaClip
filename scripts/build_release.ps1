# Build Windows x64 Native Desktop EXE, GUI Installer (Setup.exe), and Portable ZIP for VANTA Clips 1.4.0-rc.3-dev
param([switch]$WithRustWorker = $true)
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$DistRoot = Join-Path $Root "dist\1.4.0-rc.3-dev"
if (Test-Path -LiteralPath $DistRoot) { throw "Use a fresh build workspace to preserve earlier artifacts." }
$PortableDir = Join-Path $DistRoot "VANTA-Clips-Portable-win64"
$ZipPath = Join-Path $DistRoot "VANTA-Clips-Portable-win64.zip"
$SetupExePath = Join-Path $DistRoot "VANTA-Clips-Setup.exe"
$IconPath = Join-Path $Root "scripts\vanta_icon.ico"
$Csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"

if (-not (Test-Path $Csc)) {
    throw "csc.exe not found at $Csc"
}

Write-Host "[1/5] Generating custom Obsidian-Platinum VANTA icon..." -ForegroundColor Cyan
$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
$PyExe = if (Test-Path $VenvPy) { $VenvPy } else { "python" }
& $PyExe (Join-Path $Root "scripts\make_icon.py")
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed" }

Write-Host "[2/5] Preparing Portable directory..." -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $PortableDir | Out-Null

Copy-Item -Path (Join-Path $Root "runtime_guard.py") -Destination $PortableDir
Copy-Item -Path (Join-Path $Root "vanta.py") -Destination $PortableDir
Copy-Item -Path (Join-Path $Root "vanta_mcp.py") -Destination $PortableDir
Copy-Item -Path (Join-Path $Root "requirements.txt") -Destination $PortableDir
Copy-Item -Path $IconPath -Destination (Join-Path $PortableDir "vanta_icon.ico")
Copy-Item -Recurse -Path (Join-Path $Root "vanta_backend") -Destination (Join-Path $PortableDir "vanta_backend")
Get-ChildItem -Path (Join-Path $PortableDir "vanta_backend") -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force

$FeDist = Join-Path $PortableDir "frontend\dist"
New-Item -ItemType Directory -Force -Path $FeDist | Out-Null
Copy-Item -Recurse -Path (Join-Path $Root "frontend\dist\*") -Destination $FeDist

if ($WithRustWorker) {
    & cargo build --release --locked --manifest-path (Join-Path $Root "hybrid\Cargo.toml")
    if ($LASTEXITCODE -ne 0) { throw "Rust worker build failed" }
    $HybridBin = Join-Path $PortableDir "bin"
    New-Item -ItemType Directory -Path $HybridBin | Out-Null
    Copy-Item -LiteralPath (Join-Path $Root "hybrid\target\release\vanta-stream-worker.exe") -Destination $HybridBin
}

# Portable marker so Portable build keeps vanta_data next to VANTA-Clips.exe
Set-Content -Path (Join-Path $PortableDir "portable.flag") -Value "portable=1" -Encoding ASCII

$Version = "1.4.0-rc.3-dev"
if (!(Get-ChildItem "$FeDist\assets\*.js" | Select-String -SimpleMatch $Version -Quiet)) { throw "Rebuild frontend for $Version" }
if (!(Select-String -Path "$Root\vanta_backend\config.py" -SimpleMatch "APP_VERSION = ""$Version""" -Quiet)) { throw "Wrong backend version" }
$Manifest = Join-Path $PortableDir "runtime.sha256"
$Rows = @($Version) + @(Get-ChildItem $PortableDir -File -Recurse | Where-Object Name -ne 'portable.flag' | Sort-Object FullName | ForEach-Object {
    (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash + "  " + $_.FullName.Substring($PortableDir.Length + 1).Replace('\','/')
})
Set-Content -LiteralPath $Manifest -Value $Rows -Encoding UTF8
$Repair = Join-Path $DistRoot "repair.zip"
Compress-Archive -Path "$PortableDir\*" -DestinationPath $Repair
$Digest = Join-Path $DistRoot "payload.digest"
Set-Content -LiteralPath $Digest -Value (Get-FileHash $Repair).Hash -Encoding ASCII

Write-Host "[3/5] Compiling native Windows GUI launcher VANTA-Clips.exe..." -ForegroundColor Cyan
$ExePath = Join-Path $PortableDir "VANTA-Clips.exe"
& $Csc /nologo /codepage:65001 /target:winexe /optimize+ "/win32icon:$IconPath" "/out:$ExePath" `
    /r:System.Windows.Forms.dll /r:System.Drawing.dll `
    "/resource:$Repair,payload" "/resource:$Digest,digest" "/resource:$Manifest,manifest" `
    /r:System.Management.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll `
    (Join-Path $Root "scripts\RuntimeFiles.cs") (Join-Path $Root "scripts\VantaLauncher.cs")
if ($LASTEXITCODE -ne 0) { throw "Failed to compile VANTA-Clips.exe" }

Write-Host "[4/5] Creating Portable ZIP package..." -ForegroundColor Cyan
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
Compress-Archive -Path "$PortableDir\*" -DestinationPath $ZipPath -CompressionLevel Optimal
$ZipHash = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash
Set-Content -Path "$ZipPath.sha256" -Value "$ZipHash  VANTA-Clips-Portable-win64.zip" -Encoding ASCII

Set-Content -LiteralPath $Digest -Value $ZipHash -Encoding ASCII
Write-Host "[5/5] Compiling native Windows GUI Installer VANTA-Clips-Setup.exe..." -ForegroundColor Cyan
if (Test-Path $SetupExePath) { Remove-Item -Force $SetupExePath }
& $Csc /nologo /codepage:65001 /target:winexe /optimize+ "/win32icon:$IconPath" "/out:$SetupExePath" `
    "/resource:$ZipPath,payload" "/resource:$Digest,digest" "/resource:$Manifest,manifest" `
    /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll /r:Microsoft.CSharp.dll `
    /r:System.Management.dll (Join-Path $Root "scripts\RuntimeFiles.cs") (Join-Path $Root "scripts\VantaSetup.cs")
if ($LASTEXITCODE -ne 0) { throw "Failed to compile VANTA-Clips-Setup.exe" }

$SetupHash = (Get-FileHash -Path $SetupExePath -Algorithm SHA256).Hash
Set-Content -Path "$SetupExePath.sha256" -Value "$SetupHash  VANTA-Clips-Setup.exe" -Encoding ASCII

Write-Host "BUILD COMPLETE:" -ForegroundColor Green
Write-Host "  EXE:      $ExePath"
Write-Host "  SETUP:    $SetupExePath ($SetupHash)"
Write-Host "  PORTABLE: $ZipPath ($ZipHash)"
Get-Item $ExePath, $SetupExePath, $ZipPath | Select-Object Name, Length | Format-Table -AutoSize
