<#
.SYNOPSIS
  Gets the SparkCade auto-installer ISO on Windows.

.DESCRIPTION
  By default, downloads the ISO from the newest successful "Installer ISO" GitHub
  Actions run (needs the GitHub CLI, gh, signed in). The CI builds from what is
  pushed to main, so push your changes first.

  -Build  starts a new CI build of main, waits for it, then downloads it.
  -Local  builds on this PC with WSL instead (needs a working WSL distro).

.EXAMPLE
  .\installer\Get-InstallerIso.ps1
.EXAMPLE
  .\installer\Get-InstallerIso.ps1 -Build
#>
[CmdletBinding()]
param(
    [switch]$Build,
    [switch]$Local,
    [string]$OutDir = (Join-Path (Split-Path $PSScriptRoot -Parent) 'out')
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path $PSScriptRoot -Parent
$workflow = 'installer-iso.yml'
$artifact = 'sparkcade-installer-iso'
$iso = Join-Path $OutDir 'sparkcade-installer.iso'
New-Item -ItemType Directory -Force $OutDir | Out-Null

if ($Local) {
    $wslRepo = (wsl wslpath -a ($repoRoot -replace '\\', '/')).Trim()
    if ($LASTEXITCODE) { throw 'WSL is not working on this PC. Use the CI build instead (run without -Local).' }
    wsl -u root -- sh -c 'command -v xorriso >/dev/null || (apt-get update && apt-get install -y xorriso curl openssl)'
    wsl -- bash "$wslRepo/installer/build-iso.sh"
    if ($LASTEXITCODE) { throw 'Local build failed.' }
}
else {
    if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { throw 'Install the GitHub CLI first: winget install GitHub.cli' }
    Push-Location $repoRoot
    try {
        if ($Build) {
            $before = (Get-Date).ToUniversalTime()
            gh workflow run $workflow --ref main
            if ($LASTEXITCODE) { throw 'Could not start the workflow.' }
            Write-Host 'Waiting for the build to start...'
            $runId = $null
            for ($i = 0; $i -lt 30 -and -not $runId; $i++) {
                Start-Sleep -Seconds 3
                $runId = gh run list --workflow $workflow --event workflow_dispatch --limit 5 --json databaseId,createdAt |
                    ConvertFrom-Json | Where-Object { [datetime]$_.createdAt -ge $before.AddSeconds(-5) } |
                    Select-Object -First 1 -ExpandProperty databaseId
            }
            if (-not $runId) { throw 'The build did not show up. Check the Actions tab on GitHub.' }
            gh run watch $runId --exit-status
            if ($LASTEXITCODE) { throw "Build $runId failed: gh run view $runId --log-failed" }
        }
        else {
            $runId = gh run list --workflow $workflow --status success --limit 1 --json databaseId |
                ConvertFrom-Json | Select-Object -First 1 -ExpandProperty databaseId
            if (-not $runId) { throw 'No successful build yet. Run again with -Build.' }
        }
        Remove-Item $iso -ErrorAction SilentlyContinue
        Write-Host "Downloading the ISO from run $runId..."
        gh run download $runId --name $artifact --dir $OutDir
        if ($LASTEXITCODE) { throw 'Download failed (artifacts expire after 30 days; run again with -Build).' }
    }
    finally { Pop-Location }
}

$size = '{0:N0} MB' -f ((Get-Item $iso).Length / 1MB)
Write-Host ""
Write-Host "Ready: $iso ($size)" -ForegroundColor Green
Write-Host "Next: write it to a USB stick with Rufus (choose 'DD Image' mode) or balenaEtcher,"
Write-Host "plug the stick into the mini PC (no network needed), and boot from USB."
