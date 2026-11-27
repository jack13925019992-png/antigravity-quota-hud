$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$projDir = Split-Path -Parent $scriptDir
$vbsPath = Join-Path $scriptDir "start_windows.vbs"
$icoPath = Join-Path $projDir "assets\app_icon.ico"

if (-not (Test-Path $icoPath)) {
    $pyExe = Join-Path $projDir ".venv\Scripts\python.exe"
    if (-not (Test-Path $pyExe)) { $pyExe = "python" }
    $env:QT_QPA_PLATFORM = "offscreen"
    & $pyExe (Join-Path $scriptDir "generate_icons.py")
}

$desktop = [Environment]::GetFolderPath("Desktop")
$newLnk = Join-Path $desktop "Antigravity Quota HUD.lnk"
$legacyLnk = Join-Path $desktop "start_windows.vbs - 快捷方式.lnk"

$shell = New-Object -ComObject WScript.Shell
$sc = $shell.CreateShortcut($newLnk)
$sc.TargetPath = "wscript.exe"
$sc.Arguments = "`"$vbsPath`""
$sc.WorkingDirectory = $projDir
$sc.IconLocation = "$icoPath,0"
$sc.Description = "Antigravity Quota HUD - 顶栏居中磁吸算力胶囊"
$sc.Save()

if (Test-Path $legacyLnk) {
    Remove-Item -Path $legacyLnk -Force
    Write-Host "Removed legacy shortcut:" $legacyLnk
}

# 通知 Windows Explorer 立即刷新桌面图标缓存
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class ShellNotify {
    [DllImport("shell32.dll")]
    public static extern void SHChangeNotify(int wEventId, int uFlags, IntPtr dwItem1, IntPtr dwItem2);
}
"@
[ShellNotify]::SHChangeNotify(0x08000000, 0x0000, [IntPtr]::Zero, [IntPtr]::Zero)

Write-Host "Created desktop shortcut:" $newLnk
