<#
.SYNOPSIS
  Upload FCoreTuner installers (Windows / Linux / macOS / Android / HarmonyOS / iOS)
  to GitHub Releases on FCore-OPEN and update `downloads_manifest.json` automatically.

.EXAMPLE
  .\scripts\publish_tuner_release.ps1 `
    -Version "2.0.8" `
    -WindowsFile "..\FCoreTuner\desktop_flutter\installer\FCoreTuner-2.0.8-Setup.exe" `
    -AndroidFile "..\FCoreTuner\desktop_flutter\build\app\outputs\flutter-apk\app-release.apk" `
    -Upload
#>

param(
  [Parameter(Mandatory = $true)]
  [string]$Version,
  [string]$Repo = "FFGG10-29/FCore-OPEN",
  [string]$RollingTag = "tuner-latest",
  [string]$WindowsFile = "",
  [string]$LinuxFile = "",
  [string]$MacOSFile = "",
  [string]$AndroidFile = "",
  [string]$HarmonyFile = "",
  [string]$HarmonyStoreUrl = "",
  [string]$IosFile = "",
  [string]$IosStoreUrl = "",
  [string[]]$MirrorPrefixes = @(),
  [switch]$Upload
)

$ErrorActionPreference = "Stop"
$OpenRoot = Split-Path $PSScriptRoot -Parent
$ManifestPath = Join-Path $OpenRoot "downloads_manifest.json"
$Manifest = Get-Content -Raw -Encoding UTF8 $ManifestPath | ConvertFrom-Json

$VersionTag = "tuner-v$Version"
$GhHost = "github.com"
$ReleaseBase = "https://$GhHost/$Repo/releases/download/$VersionTag"
$FilesToUpload = New-Object System.Collections.Generic.List[string]

function Register-PlatformFile {
  param(
    [string]$Key,
    [string]$FilePath
  )
  if ([string]::IsNullOrWhiteSpace($FilePath)) { return }
  $Full = (Resolve-Path $FilePath).Path
  $Item = Get-Item $Full
  $Hash = (Get-FileHash -Algorithm SHA256 -Path $Full).Hash.ToLowerInvariant()
  $Ext = $Item.Extension.TrimStart('.')

  $Entry = $Manifest.fcore_tuner.platforms.$Key
  $Entry.format = if ($Ext) { $Ext } else { $Entry.format }
  $Entry.file_name = $Item.Name
  $Entry.size_bytes = [int64]$Item.Length
  $Entry.sha256 = $Hash
  $Entry.download_url = "$ReleaseBase/$($Item.Name)"

  $FilesToUpload.Add($Full) | Out-Null
  Write-Host "[OK] $Key -> $($Item.Name) ($([math]::Round($Item.Length / 1MB, 2)) MB, sha256=$($Hash.Substring(0,12))...)"
}

Register-PlatformFile -Key "windows"   -FilePath $WindowsFile
Register-PlatformFile -Key "linux"     -FilePath $LinuxFile
Register-PlatformFile -Key "macos"     -FilePath $MacOSFile
Register-PlatformFile -Key "android"   -FilePath $AndroidFile
Register-PlatformFile -Key "harmonyos" -FilePath $HarmonyFile
Register-PlatformFile -Key "ios"       -FilePath $IosFile

if (-not [string]::IsNullOrWhiteSpace($HarmonyStoreUrl)) {
  $Manifest.fcore_tuner.platforms.harmonyos.store_url = $HarmonyStoreUrl
}
if (-not [string]::IsNullOrWhiteSpace($IosStoreUrl)) {
  $Manifest.fcore_tuner.platforms.ios.store_url = $IosStoreUrl
}

$Manifest.repo = $Repo
$Manifest.updated_at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
if ($MirrorPrefixes -and $MirrorPrefixes.Count -gt 0) {
  $Manifest.mirror_prefixes = @($MirrorPrefixes)
}
$Manifest.fcore_tuner.latest_version = $Version
$Manifest.fcore_tuner.release_tag = $VersionTag

$jsonText = ($Manifest | ConvertTo-Json -Depth 10) + "`n"
[System.IO.File]::WriteAllText($ManifestPath, $jsonText, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "[OK] Updated $ManifestPath (version=$Version, tag=$VersionTag)"

if ($Upload -and $FilesToUpload.Count -gt 0) {
  foreach ($Tag in @($VersionTag, $RollingTag)) {
    $null = & gh release view $Tag --repo $Repo 2>$null
    if ($LASTEXITCODE -ne 0) {
      & gh release create $Tag --repo $Repo `
        --title "FCoreTuner v$Version ($Tag)" `
        --notes "FCoreTuner v$Version multi-platform installers with SHA-256 verification."
      if ($LASTEXITCODE -ne 0) { throw "Failed to create GitHub Release $Tag" }
    }
    & gh release upload $Tag @FilesToUpload --repo $Repo --clobber
    if ($LASTEXITCODE -ne 0) { throw "Failed to upload assets to $Tag" }
    Write-Host "[OK] Uploaded $($FilesToUpload.Count) installer(s) to $Repo@$Tag"
  }
}
