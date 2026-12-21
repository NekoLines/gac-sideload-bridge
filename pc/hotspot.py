"""移动热点：优先用 Windows 自带的移动热点（WinRT），失败回落 netsh。"""
import os
import subprocess
import tempfile

PS = r"""
param([string]$Ssid, [string]$Pass, [switch]$Stop)
$ErrorActionPreference = 'Stop'
if ($Stop) {
  try {
    $mgr = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager,Windows.Networking.NetworkOperators,ContentType=WindowsRuntime]::CreateFromNetworkAccountId('Wi-Fi')
    $null = $mgr.StartTetheringAsync().GetResults()
  } catch {}
  exit 0
}
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
try {
  $conn = [Windows.Networking.Connectivity.NetworkInformation,Windows.Networking.Connectivity,ContentType=WindowsRuntime]::GetInternetConnectionProfile()
  $mgr = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager,Windows.Networking.NetworkOperators,ContentType=WindowsRuntime]::CreateFromConnectionProfile($conn)
  $cfg = $mgr.GetCurrentAccessPointConfiguration()
  $cfg.Ssid = $Ssid
  $cfg.Passphrase = $Pass
  Await ($mgr.ConfigureAccessPointAsync($cfg)) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult])
  Await ($mgr.StartTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult])
  Write-Output 'hotspot-started'
} catch {
  Write-Output ('hotspot-failed: ' + $_.Exception.Message)
  exit 1
}
"""


def _decode(b):
    """PowerShell 在中文 Windows 上按 GBK/OEM 输出；Python 3.15 默认 UTF-8 解码会炸，这里逐个试。"""
    for enc in ("utf-8", "mbcs", "gbk"):
        try:
            return b.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return b.decode("utf-8", "replace")


def start(ssid, password, timeout=40):
    fd, path = tempfile.mkstemp(suffix=".ps1")
    os.close(fd)
    try:
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write(PS)
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path,
             "-Ssid", ssid, "-Pass", password],
            capture_output=True, timeout=timeout)
        out = _decode(r.stdout) + _decode(r.stderr)
        return (r.returncode == 0 and "hotspot-started" in out), out.strip()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def stop():
    fd, path = tempfile.mkstemp(suffix=".ps1")
    os.close(fd)
    try:
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write(PS)
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path,
                        "-Ssid", "x", "-Pass", "x", "-Stop"], capture_output=True, timeout=20)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
