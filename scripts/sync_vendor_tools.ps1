<#
.SYNOPSIS
  Sync ONLY the pure-Python FCore YAML schema converter, Chinese translator,
  and parity validator from sibling `..\FCoreEFI` into `FCore-OPEN\vendor\`.

  Zero firmware C++ code, zero board hardware definitions, and zero secrets are copied.
#>

param(
  [string]$SourceRepo = (Join-Path (Split-Path $PSScriptRoot -Parent) "..\FCoreEFI")
)

$ErrorActionPreference = "Stop"
$OpenRoot = Split-Path $PSScriptRoot -Parent
$VendorDir = Join-Path $OpenRoot "vendor"

$SrcRepoFull = (Resolve-Path $SourceRepo).Path
Write-Host "[INFO] Syncing pure-Python YAML tooling from: $SrcRepoFull -> $VendorDir"

if (Test-Path $VendorDir) {
  Remove-Item -Recurse -Force $VendorDir
}
New-Item -ItemType Directory -Force -Path $VendorDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $VendorDir "i18n") | Out-Null

# 1. tools/fcore_schema (INI -> YAML parser + YAML emitter)
Copy-Item -Recurse -Force `
  (Join-Path $SrcRepoFull "tools\fcore_schema") `
  (Join-Path $VendorDir "fcore_schema")

# 2. firmware/fcore_studio/i18n_translators + translate_yaml_zh.py + validate_yaml.py + lang.zh.json
$StudioDir = Join-Path $SrcRepoFull "firmware\fcore_studio"
Copy-Item -Recurse -Force `
  (Join-Path $StudioDir "i18n_translators") `
  (Join-Path $VendorDir "i18n_translators")

Copy-Item -Force (Join-Path $StudioDir "translate_yaml_zh.py") (Join-Path $VendorDir "translate_yaml_zh.py")
Copy-Item -Force (Join-Path $StudioDir "validate_yaml.py") (Join-Path $VendorDir "validate_yaml.py")
Copy-Item -Force (Join-Path $StudioDir "i18n\lang.zh.json") (Join-Path $VendorDir "i18n\lang.zh.json")

# Strip __pycache__
Get-ChildItem -Path $VendorDir -Directory -Recurse -Filter "__pycache__" | Remove-Item -Recurse -Force

Write-Host "[OK] FCore-OPEN/vendor synced cleanly (pure Python schema tools + lang.zh.json only)."
