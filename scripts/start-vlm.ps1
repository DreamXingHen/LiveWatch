# Run the bundled LFM3-VL-2B service on loopback for local visual triage.

param([int]$Port = 9931, [int]$Ctx = 4096)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot

& (Join-Path $root 'runtime\python\python.exe') -B -m dsh_live_watch.runtime.local_model --port $Port --context $Ctx
exit $LASTEXITCODE
