# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
<#
.SYNOPSIS
    Creates a "Batch Studio" desktop shortcut, with the app icon, that starts
    the R Shiny edition (run_batch_studio.R).

.DESCRIPTION
    Finds Rscript.exe from R 4.2.3 or later (PATH, the R-core registry keys, or
    the usual install folders), checks the R packages the app needs, then
    writes a shortcut to the desktop that runs:

        "<Rscript.exe>" "<this folder>\run_batch_studio.R" [--port N] [--data-dir "<folder>"] [--engine r|python|auto]

    with this folder as the working directory and assets\batch-studio.ico as
    its icon. Double-click it: Batch Studio starts in a minimised console
    window and opens your browser. Close that window, or use the menu's
    "Exit Batch Studio", to stop it.

    Unlike the Python edition, the R edition needs packages from CRAN: shiny,
    jsonlite, digest, processx, ps and later (the list in tools\check_env.R).
    Missing ones are reported; pass -InstallPackages to install them into your
    personal R library. No admin rights are needed. Run the script again after
    moving the folder or changing R versions.

.PARAMETER Rscript
    Full path to Rscript.exe. Default: found automatically.

.PARAMETER Name
    Shortcut name. Default: "Batch Studio".

.PARAMETER Port
    A fixed port (passed as --port). Default: the first free port 8840-8859.

.PARAMETER DataDir
    A data folder (passed as --data-dir). A relative path is taken from the
    folder you run setup from. Default: the per-user data folder.

.PARAMETER Engine
    r, python or auto (passed as --engine). "python" answers with the Python
    edition's code through reticulate, which this script then also requires.
    Default: the app's own default (r, or BATCH_STUDIO_ENGINE).

.PARAMETER InstallPackages
    Install missing or outdated R packages from CRAN (or your configured repos).

.PARAMETER StartMenu
    Also add the shortcut to the Start menu.

.PARAMETER Check
    Run tools\check_env.R after creating the shortcut.

.PARAMETER Uninstall
    Remove the shortcut(s) instead.

.EXAMPLE
    .\setup.cmd

.EXAMPLE
    .\setup.cmd -InstallPackages -StartMenu -Check

.EXAMPLE
    .\setup.cmd -Rscript "C:\Program Files\R\R-4.5.1\bin\Rscript.exe" -Port 8850

.EXAMPLE
    .\setup.cmd -Uninstall
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$Rscript,
    [string]$Name = 'Batch Studio',
    [ValidateRange(0, 65535)][int]$Port = 0,
    [string]$DataDir,
    [ValidateSet('r', 'python', 'auto')][string]$Engine,
    [switch]$InstallPackages,
    [switch]$StartMenu,
    [switch]$Check,
    [switch]$Uninstall
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$MinR        = [version]'4.2.3'
$AppDir      = $PSScriptRoot
$Launcher    = Join-Path $AppDir 'run_batch_studio.R'
$Icon        = Join-Path $AppDir 'assets\batch-studio.ico'
$CheckScript = Join-Path $AppDir 'tools\check_env.R'

# Package floors, as in tools\check_env.R. reticulate only for -Engine python.
$Packages = [ordered]@{ shiny = '1.7.0'; jsonlite = '1.8.0'; digest = '0.6.0'; processx = '3.5.0'; ps = '1.6.0'; later = '1.3.0' }
if ($Engine -eq 'python') { $Packages['reticulate'] = '1.0' }

function Write-Step([string]$Text) { Write-Host "  $Text" }
function Write-Warn([string]$Text) { Write-Host "  WARNING: $Text" -ForegroundColor Yellow }
function Fail([string]$Text) { Write-Host ''; Write-Host "ERROR: $Text" -ForegroundColor Red; exit 1 }

function Get-ShortcutPaths {
    $paths = @()
    $desktop = [Environment]::GetFolderPath('Desktop')      # follows OneDrive desktop redirection
    if (-not $desktop) { Fail 'Could not find your Desktop folder.' }
    $paths += Join-Path $desktop "$Name.lnk"
    if ($StartMenu) {
        $programs = [Environment]::GetFolderPath('Programs')
        if ($programs) { $paths += Join-Path $programs "$Name.lnk" }
    }
    return ,$paths
}

# -DataDir as an absolute path, quoted for the shortcut's command line.
# Rscript.exe splits its command line with the Windows C runtime rules, where
# backslashes before a closing quote must be doubled, and then re-quotes any
# argument with a space for R itself, so a trailing backslash is dropped.
# A drive root keeps it: D:\ must stay D:\ (D: alone means "the current
# folder on drive D").
function Format-DataDirArg([string]$Path) {
    $full = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
    $root = [System.IO.Path]::GetPathRoot($full)
    if ($full.Length -gt $root.Length) { $full = $full.TrimEnd('\', '/') }
    return '"' + ($full -replace '(\\+)$', '$1$1') + '"'
}

# Run R code from a temporary file (no quoting problems with -e). With -Capture
# the standard output lines are returned; otherwise output goes to the console
# and the exit code is returned.
function Invoke-RCode([string]$Exe, [string]$Code, [switch]$Capture) {
    # Local: under 'Stop', Windows PowerShell 5.1 turns R's stderr (package
    # start-up messages, download progress) into a terminating error.
    $ErrorActionPreference = 'Continue'
    $file = Join-Path ([System.IO.Path]::GetTempPath()) ('batch-studio-setup-' + [guid]::NewGuid().ToString('N') + '.R')
    [System.IO.File]::WriteAllText($file, $Code, (New-Object System.Text.UTF8Encoding($false)))
    try {
        if ($Capture) { return ,@(& $Exe $file 2>$null) }
        & $Exe $file | Out-Host
        return $LASTEXITCODE
    } finally {
        Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    }
}

# Ask a candidate Rscript.exe for its version. Returns $null if it does not run
# or is too old.
function Test-Rscript([string]$Exe) {
    if (-not $Exe -or -not (Test-Path -LiteralPath $Exe -PathType Leaf)) { return $null }
    # Local to this function: see Invoke-RCode.
    $ErrorActionPreference = 'Continue'
    try {
        $path = (Get-Item -LiteralPath $Exe).FullName
        # No double quotes in the code: Windows PowerShell 5.1 strips them from native-command arguments.
        $out = & $path --vanilla -e 'cat(as.character(getRversion()))' 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
        $ver = [version]("$out".Trim())
    } catch {
        return $null
    }
    if ($ver -lt $MinR) {
        Write-Step "Skipping R $ver at $path (needs $MinR or later)."
        return $null
    }
    return [pscustomobject]@{ Path = $path; Version = $ver }
}

function Find-Rscript {
    if ($Rscript) {
        if (-not (Test-Path -LiteralPath $Rscript -PathType Leaf)) { Fail "Rscript not found: $Rscript" }
        $found = Test-Rscript $Rscript
        if (-not $found) { Fail "$Rscript is not a working Rscript.exe from R $MinR or later." }
        return $found
    }
    foreach ($hit in @(Get-Command Rscript.exe -CommandType Application -All -ErrorAction SilentlyContinue)) {
        $found = Test-Rscript $hit.Path
        if ($found) { return $found }
    }
    # The installer records the current R under R-core (machine-wide or per-user).
    foreach ($key in 'HKLM:\SOFTWARE\R-core\R', 'HKLM:\SOFTWARE\WOW6432Node\R-core\R', 'HKCU:\SOFTWARE\R-core\R') {
        $install = Get-ItemProperty -LiteralPath $key -Name InstallPath -ErrorAction SilentlyContinue
        if ($install -and $install.InstallPath) {
            $found = Test-Rscript (Join-Path $install.InstallPath 'bin\Rscript.exe')
            if ($found) { return $found }
        }
    }
    # Otherwise the newest working R under Program Files\R or the per-user install folder.
    $folders = @()
    if ($env:ProgramFiles) { $folders += Join-Path $env:ProgramFiles 'R' }
    if ($env:LOCALAPPDATA) { $folders += Join-Path $env:LOCALAPPDATA 'Programs\R' }
    $found = foreach ($folder in $folders) {
        Get-ChildItem -LiteralPath $folder -Directory -Filter 'R-*' -ErrorAction SilentlyContinue |
            ForEach-Object { Test-Rscript (Join-Path $_.FullName 'bin\Rscript.exe') }
    }
    $found = @($found | Where-Object { $_ } | Sort-Object Version -Descending)
    if ($found.Count) { return $found[0] }
    Fail ("R $MinR or later was not found. Install it from https://cran.r-project.org/bin/windows/base/, " +
          "or pass -Rscript 'C:\path\to\Rscript.exe'.")
}

# Returns the packages below their floor (missing or too old), and lists them all.
function Get-MissingPackages([string]$Exe) {
    $req = ($Packages.GetEnumerator() | ForEach-Object { "$($_.Key) = '$($_.Value)'" }) -join ', '
    $code = @'
req <- c({{PACKAGES}})
for (p in names(req)) {
  v <- tryCatch(as.character(packageVersion(p)), error = function(e) '')
  ok <- nzchar(v) && package_version(v) >= package_version(req[[p]])
  cat('BSPKG', p, if (nzchar(v)) v else '-', if (ok) 'ok' else 'missing', sep = '\t')
  cat('\n')
}
'@.Replace('{{PACKAGES}}', $req)
    # The leading comma keeps each split line as one row (the pipeline would unroll it).
    $rows = @(Invoke-RCode $Exe $code -Capture | Where-Object { "$_" -like "BSPKG`t*" } |
              ForEach-Object { ,("$_".Trim().Split("`t")) })
    if ($rows.Count -ne $Packages.Count) { return $null }
    $missing = @()
    $have = @()
    foreach ($row in $rows) {
        if ($row[3] -eq 'ok') { $have += "$($row[1]) $($row[2])" }
        else {
            $missing += $row[1]
            $state = if ($row[2] -eq '-') { 'not installed' } else { "$($row[2]), needs $($Packages[$row[1]])" }
            Write-Step "R package $($row[1]): $state"
        }
    }
    if ($have.Count) { Write-Step ('R packages ok: ' + ($have -join ', ')) }
    return ,$missing
}

function Install-Packages([string]$Exe, [string[]]$Names) {
    $list = ($Names | ForEach-Object { "'$_'" }) -join ', '
    $code = @'
pkgs <- c({{NAMES}})
repos <- getOption('repos')
if (is.null(repos) || !length(repos) || any(repos == '@CRAN@')) repos <- c(CRAN = 'https://cloud.r-project.org')
lib <- .libPaths()[1]
if (file.access(lib, 2) != 0) {
  lib <- path.expand(strsplit(Sys.getenv('R_LIBS_USER'), .Platform$path.sep, fixed = TRUE)[[1]][1])
  dir.create(lib, recursive = TRUE, showWarnings = FALSE)
  .libPaths(c(lib, .libPaths()))
}
cat('Installing into', lib, '\n')
install.packages(pkgs, lib = lib, repos = repos)
'@.Replace('{{NAMES}}', $list)
    [void](Invoke-RCode $Exe $code)
}

Write-Host ''
Write-Host 'Batch Studio (R Shiny edition) - desktop shortcut setup'
Write-Host ''

$shortcuts = Get-ShortcutPaths

if ($Uninstall) {
    foreach ($lnk in $shortcuts) {
        if (Test-Path -LiteralPath $lnk) {
            if ($PSCmdlet.ShouldProcess($lnk, 'Remove shortcut')) {
                Remove-Item -LiteralPath $lnk -Force
                Write-Step "Removed $lnk"
            }
        } else {
            Write-Step "Not found: $lnk"
        }
    }
    exit 0
}

if (-not (Test-Path -LiteralPath $Launcher -PathType Leaf)) {
    Fail "run_batch_studio.R not found next to setup.ps1 (looked in $AppDir)."
}

$r = Find-Rscript
Write-Step "R $($r.Version): $($r.Path)"
Write-Step "App folder: $AppDir"

# R packages: the one setup step the Python edition does not have.
$missing = Get-MissingPackages $r.Path
if ($null -eq $missing) {
    Write-Warn 'Could not check the R packages; run with -Check to see why.'
    $missing = @()
} elseif ($missing.Count -and $InstallPackages) {
    if ($PSCmdlet.ShouldProcess(($missing -join ', '), 'Install R packages')) {
        Write-Host ''
        Install-Packages $r.Path $missing
        Write-Host ''
        $missing = Get-MissingPackages $r.Path
        if ($null -eq $missing -or $missing.Count) { Fail 'Some R packages could not be installed (see the R output above).' }
    }
}


$arguments = '"' + $Launcher + '"'
if ($Port -gt 0) { $arguments += " --port $Port" }
if ($DataDir) {
    $dataArg = Format-DataDirArg $DataDir
    $arguments += " --data-dir $dataArg"
    Write-Step "Data folder: $dataArg"
}
if ($Engine) {
    $arguments += " --engine $Engine"
    Write-Step "Engine: $Engine"
}

$iconLocation = "$($r.Path),0"
if (Test-Path -LiteralPath $Icon -PathType Leaf) {
    $iconLocation = "$Icon,0"
} else {
    Write-Step "Icon not found ($Icon); using the Rscript icon."
}

foreach ($lnk in $shortcuts) {
    if ($PSCmdlet.ShouldProcess($lnk, 'Create shortcut')) {
        $shell = New-Object -ComObject WScript.Shell
        try {
            $sc = $shell.CreateShortcut($lnk)
            $sc.TargetPath       = $r.Path
            $sc.Arguments        = $arguments
            $sc.WorkingDirectory = $AppDir
            $sc.IconLocation     = $iconLocation
            $sc.Description      = 'Start Batch Studio (R Shiny edition)'
            $sc.WindowStyle      = 7          # minimised console; closing it stops Batch Studio
            $sc.Save()
            $written = $shell.CreateShortcut($lnk)
            if ($written.TargetPath -ne $r.Path) { Fail "The shortcut was written but does not point at $($r.Path)." }
        } finally {
            [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($shell)
        }
        Write-Step "Created $lnk"
    }
}

if ($Check -and $PSCmdlet.ShouldProcess($CheckScript, 'Run environment check')) {
    Write-Host ''
    Write-Host 'Environment check (tools\check_env.R):'
    & $r.Path $CheckScript
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

if ($missing.Count) {
    Write-Host ''
    Write-Warn ('The shortcut will not start Batch Studio until these R packages are installed: ' + ($missing -join ', ') + '.')
    Write-Warn 'Run setup again with -InstallPackages, or install them in R with install.packages().'
    exit 1
}

if (-not $WhatIfPreference) {
    Write-Host ''
    Write-Host "Done. Double-click '$Name' on your desktop to start Batch Studio."
    Write-Host 'It opens in your browser; close the minimised console window (or use Exit Batch Studio) to stop it.'
}
exit 0
