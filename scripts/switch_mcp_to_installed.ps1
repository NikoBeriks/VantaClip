<#
.SYNOPSIS
    Switch Codex and Antigravity MCP configurations to the permanent installed VANTA Clips 1.2.0.
.DESCRIPTION
    Removes any temporary QA-worktree or temp data dir references, points both clients to
    <InstallDir>\.venv\Scripts\python.exe -E <InstallDir>\vanta_mcp.py, and injects each
    client's unique cryptographic VANTA_MCP_CLIENT_TOKEN from DPAPI storage.
    All other MCP servers in mcp_config.json and config.toml are preserved intact.
#>
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "VANTA Clips"),
    [string]$DataDir = "",
    [string]$AntigravityConfig = (Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json"),
    [string]$CodexConfig = (Join-Path $env:USERPROFILE ".codex\config.toml"),
    [switch]$Apply
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($DataDir)) {
    $DataDir = Join-Path $InstallDir "data"
}

$VenvPy = Join-Path $InstallDir ".venv\Scripts\python.exe"
$McpPy = Join-Path $InstallDir "vanta_mcp.py"

if (-not (Test-Path $VenvPy)) {
    throw "Isolated VANTA .venv python not found: $VenvPy. Install VANTA Clips 1.2.0 first."
}
if (-not (Test-Path $McpPy)) {
    throw "vanta_mcp.py not found in install directory: $McpPy"
}

# Verify MCP SDK 2.3.0 in installed .venv and obtain/initialize per-client DPAPI tokens
$pyScript = @"
import json, os, sys
from pathlib import Path
import importlib.metadata as m
assert m.version('mcp') == '2.3.0', f'Expected mcp==2.3.0, got {m.version(\"mcp\")}'
os.environ['VANTA_DATA_DIR'] = sys.argv[1]
sys.path.insert(0, sys.argv[2])
from vanta_backend.native.service import CLIENT_TOKENS_PATH, _load_or_init_client_tokens
tokens = _load_or_init_client_tokens(CLIENT_TOKENS_PATH)
print(json.dumps(tokens))
"@

$tokensJson = & $VenvPy -E -c $pyScript $DataDir $InstallDir
if ($LASTEXITCODE -ne 0) { throw "Failed to verify .venv or load per-client tokens" }
$tokens = $tokensJson | ConvertFrom-Json

$ts = Get-Date -Format "yyyyMMdd_HHmmss"

# Prepare Antigravity JSON update
$agyHelper = @"
import json, sys
from pathlib import Path
cfg_path = Path(sys.argv[1])
py_exe, mcp_py, token, apply_flag, ts = sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] == '1', sys.argv[6]
data = json.loads(cfg_path.read_text(encoding='utf-8-sig')) if cfg_path.exists() else {}
servers = data.setdefault('mcpServers', {})
servers['vanta_clips'] = {
    'command': py_exe,
    'args': ['-E', mcp_py],
    'env': {'VANTA_MCP_CLIENT_TOKEN': token},
}
rendered = json.dumps(data, ensure_ascii=False, indent=2) + '\n'
if apply_flag:
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    if cfg_path.exists():
        cfg_path.with_name(cfg_path.name + f'.bak_{ts}').write_text(cfg_path.read_text(encoding='utf-8'), encoding='utf-8')
    cfg_path.write_text(rendered, encoding='utf-8')
    print(f'UPDATED Antigravity: {cfg_path}')
else:
    print(f'DRY-RUN Antigravity ({cfg_path}):')
    print(json.dumps({'mcpServers': {'vanta_clips': {'command': py_exe, 'args': ['-E', mcp_py], 'env': {'VANTA_MCP_CLIENT_TOKEN': '<redacted>'}}}}, ensure_ascii=False, indent=2))
"@

& $VenvPy -E -c $agyHelper $AntigravityConfig $VenvPy $McpPy $tokens.antigravity ($(if ($Apply) { "1" } else { "0" })) $ts
if ($LASTEXITCODE -ne 0) { throw "Antigravity config update failed" }

# Prepare Codex TOML update (preserves all other sections and comments)
$codexHelper = @'
import json, re, sys
from pathlib import Path
cfg_path = Path(sys.argv[1])
py_exe, mcp_py, token, apply_flag, ts = sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] == '1', sys.argv[6]
args_list = ['-E', mcp_py]
block = (
    '[mcp_servers.vanta_clips]\n'
    f'command = {json.dumps(py_exe, ensure_ascii=False)}\n'
    f'args = {json.dumps(args_list, ensure_ascii=False)}\n'
    'startup_timeout_sec = 75\n'
    f'env = {{ VANTA_MCP_CLIENT_TOKEN = {json.dumps(token, ensure_ascii=False)} }}\n'
)
raw = cfg_path.read_text(encoding='utf-8-sig') if cfg_path.exists() else ''
pattern = re.compile(r'(?ms)^\[mcp_servers\.vanta_clips\]\r?\n.*?(?=^\[|\Z)')
if pattern.search(raw):
    updated = pattern.sub(lambda _m: block + '\n', raw, count=1)
else:
    sep = '\n' if raw and not raw.endswith('\n') else ''
    updated = raw + sep + ('\n' if raw else '') + block
if apply_flag:
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    if cfg_path.exists():
        cfg_path.with_name(cfg_path.name + f'.bak_{ts}').write_text(raw, encoding='utf-8')
    cfg_path.write_text(updated, encoding='utf-8')
    print(f'UPDATED Codex: {cfg_path}')
else:
    print(f'DRY-RUN Codex ({cfg_path}):')
    print(block.replace(token, '<redacted>'))
'@

& $VenvPy -E -c $codexHelper $CodexConfig $VenvPy $McpPy $tokens.codex ($(if ($Apply) { "1" } else { "0" })) $ts
if ($LASTEXITCODE -ne 0) { throw "Codex config update failed" }

if (-not $Apply) {
    Write-Host "Dry-run complete. Re-run with -Apply after user approval and 1.2.0 installation." -ForegroundColor Yellow
}
