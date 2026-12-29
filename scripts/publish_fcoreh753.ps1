<#
.SYNOPSIS
  Validate, pack, register into schema_manifest.json, and optionally upload
  FCoreH753 dual-language YAML schemas to GitHub Releases.
#>

param(
  [string]$Board = "FCoreH753",
  [string]$Repo = "FFGG10-29/FCore-OPEN",
  [string]$ReleaseTag = "schemas-latest",
  [switch]$Upload
)

$ErrorActionPreference = "Stop"
$Script = Join-Path $PSScriptRoot "publish_local_board_schema.py"
$ArgsList = @($Script, "--board", $Board, "--repo", $Repo, "--release-tag", $ReleaseTag)
if ($Upload) {
  $ArgsList += "--upload"
}
python @ArgsList
