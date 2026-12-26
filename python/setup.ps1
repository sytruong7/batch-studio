# Copyright (c) 2026 Meta-Xceed, Inc.
# SPDX-License-Identifier: Apache-2.0
<#
.SYNOPSIS
    Creates a "Batch Studio" desktop shortcut, with the app icon, that starts
    the Python edition (run_batch_studio.py).

.DESCRIPTION
    Finds Python 3.9 or later (the py launcher, python on PATH, or the usual
    install folders), then writes a shortcut to the desktop that runs:

        "<python.exe>" "<this folder>\run_batch_studio.py" [--port N] [--data-dir "<folder>"]

    with this folder as the working directory and assets\batch-studio.ico as
    its icon. Double-click it: Batch Studio starts in a minimised console
    window and opens your browser. Close that window, or use the menu's
    "Exit Batch Studio", to stop it.

    The Python edition uses the standard library only: there are no packages
    to install. Nothing is installed and no admin rights are needed. Run the
    script again after moving the folder or changing Python.

.PARAMETER Python
    Full path to python.exe. Default: found automatically.

.PARAMETER Name
    Shortcut name. Default: "Batch Studio".

.PARAMETER Port
    A fixed port (passed as --port). Default: the first free port 8840-8859.

.PARAMETER DataDir
    A data folder (passed as --data-dir). A relative path is taken from the
    folder you run setup from. Default: the per-user data folder.

.PARAMETER StartMenu
    Also add the shortcut to the Start menu.

.PARAMETER Check
    Run "run_batch_studio.py --check" (tools\check_env.py) after creating the shortcut.

.PARAMETER Uninstall
    Remove the shortcut(s) instead.

.EXAMPLE
    .\setup.cmd

.EXAMPLE
    .\setup.cmd -StartMenu -Check

.EXAMPLE
    .\setup.cmd -Python "C:\Program Files\Python312\python.exe" -Port 8850

.EXAMPLE
    .\setup.cmd -Uninstall
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$Python,
    [string]$Name = 'Batch Studio',
    [ValidateRange(0, 65535)][int]$Port = 0,
    [string]$DataDir,
    [switch]$StartMenu,
    [switch]$Check,
    [switch]$Uninstall
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$MinPython = [version]'3.9'
$AppDir    = $PSScriptRoot
$Launcher  = Join-Path $AppDir 'run_batch_studio.py'
$Icon      = Join-Path $AppDir 'assets\batch-studio.ico'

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
# python.exe splits its command line with the Windows C runtime rules, where
# backslashes before a closing quote must be doubled. A trailing backslash is
# dropped, except on a drive root: D:\ must stay D:\ (D: alone means "the
# current folder on drive D").
function Format-DataDirArg([string]$Path) {
    $full = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
    $root = [System.IO.Path]::GetPathRoot($full)
    if ($full.Length -gt $root.Length) { $full = $full.TrimEnd('\', '/') }
    return '"' + ($full -replace '(\\+)$', '$1$1') + '"'
}

# Ask a candidate interpreter for its real path and version. Returns $null if it
# does not run (for example the Microsoft Store "python" stub) or is too old.
function Test-Python([string]$Exe, [string[]]$PrefixArgs) {
    # Local to this function: under 'Stop', Windows PowerShell 5.1 turns any stderr
    # line from a native command (even a harmless warning) into a terminating error,
    # which would make a working Python look broken.
    $ErrorActionPreference = 'Continue'
    try {
        # No double quotes in the code: Windows PowerShell 5.1 strips them from native-command arguments.
        $code = "import sys; print(sys.executable); print('.'.join(map(str, sys.version_info[:3])))"
        $out = & $Exe @PrefixArgs -c $code 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
        $lines = @($out | Where-Object { $_ -and $_.Trim() })
        if ($lines.Count -lt 2) { return $null }
        $path = $lines[0].Trim()
        $ver = [version]$lines[1].Trim()
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $null }
        if ($ver -lt $MinPython) {
            Write-Step "Skipping Python $ver at $path (needs $MinPython or later)."
            return $null
        }
        return [pscustomobject]@{ Path = $path; Version = $ver }
    } catch {
        return $null
    }
}

function Find-Python {
    if ($Python) {
        if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { Fail "Python not found: $Python" }
        $found = Test-Python $Python @()
        if (-not $found) { Fail "$Python is not a working Python $MinPython or later." }
        return $found
    }
    $candidates = New-Object System.Collections.Generic.List[object]
    $py = Get-Command py -CommandType Application -ErrorAction SilentlyContinue
    if ($py) { $candidates.Add(@($py[0].Path, @('-3'))) }
    foreach ($cmd in 'python', 'python3') {
        foreach ($hit in @(Get-Command $cmd -CommandType Application -ErrorAction SilentlyContinue)) {
            $candidates.Add(@($hit.Path, @()))
        }
    }
    $folders = @()
    if ($env:LOCALAPPDATA) { $folders += Join-Path $env:LOCALAPPDATA 'Programs\Python' }
    if ($env:ProgramFiles) { $folders += $env:ProgramFiles }
    foreach ($folder in $folders) {
        if (Test-Path -LiteralPath $folder) {
            # Newest first by number: Python313 before Python39 (a name sort would put 39 first).
            Get-ChildItem -LiteralPath $folder -Directory -Filter 'Python3*' -ErrorAction SilentlyContinue |
                Sort-Object { if ($_.Name -match '^Python3(\d+)') { [int]$Matches[1] } else { 0 } } -Descending |
                ForEach-Object {
                    $exe = Join-Path $_.FullName 'python.exe'
                    if (Test-Path -LiteralPath $exe) { $candidates.Add(@($exe, @())) }
                }
        }
    }
    foreach ($c in $candidates) {
        $found = Test-Python $c[0] $c[1]
        if ($found) { return $found }
    }
    Fail ("Python $MinPython or later was not found. Install it from https://www.python.org/downloads/ " +
          "(tick 'Add python.exe to PATH'), or pass -Python 'C:\path\to\python.exe'.")
}

Write-Host ''
Write-Host 'Batch Studio (Python edition) - desktop shortcut setup'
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
    Fail "run_batch_studio.py not found next to setup.ps1 (looked in $AppDir)."
}

$py = Find-Python
Write-Step "Python $($py.Version): $($py.Path)"
Write-Step "App folder: $AppDir"


$arguments = '"' + $Launcher + '"'
if ($Port -gt 0) { $arguments += " --port $Port" }
if ($DataDir) {
    $dataArg = Format-DataDirArg $DataDir
    $arguments += " --data-dir $dataArg"
    Write-Step "Data folder: $dataArg"
}

$iconLocation = "$($py.Path),0"
if (Test-Path -LiteralPath $Icon -PathType Leaf) {
    $iconLocation = "$Icon,0"
} else {
    Write-Step "Icon not found ($Icon); using the Python icon."
}

foreach ($lnk in $shortcuts) {
    if ($PSCmdlet.ShouldProcess($lnk, 'Create shortcut')) {
        $shell = New-Object -ComObject WScript.Shell
        try {
            $sc = $shell.CreateShortcut($lnk)
            $sc.TargetPath       = $py.Path
            $sc.Arguments        = $arguments
            $sc.WorkingDirectory = $AppDir
            $sc.IconLocation     = $iconLocation
            $sc.Description      = 'Start Batch Studio (Python edition)'
            $sc.WindowStyle      = 7          # minimised console; closing it stops Batch Studio
            $sc.Save()
            $written = $shell.CreateShortcut($lnk)
            if ($written.TargetPath -ne $py.Path) { Fail "The shortcut was written but does not point at $($py.Path)." }
        } finally {
            [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($shell)
        }
        Write-Step "Created $lnk"
    }
}

if ($Check -and $PSCmdlet.ShouldProcess($Launcher, 'Run environment check')) {
    Write-Host ''
    Write-Host 'Environment check (run_batch_studio.py --check):'
    & $py.Path $Launcher --check
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

if (-not $WhatIfPreference) {
    Write-Host ''
    Write-Host "Done. Double-click '$Name' on your desktop to start Batch Studio."
    Write-Host 'It opens in your browser; close the minimised console window (or use Exit Batch Studio) to stop it.'
}
exit 0
