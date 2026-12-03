param(
  [switch]$WebOnly
)

$root = Split-Path -Parent $PSScriptRoot
$env:KESTREL_HOME = $root

if ($WebOnly) {
  Write-Host "Starting Kestrel Core + Web UI on http://127.0.0.1:17920 ..."
  python "$root\core\main.py"
} else {
  $exe = "$root\shell\bin\Release\net8.0-windows\Kestrel.exe"
  if (Test-Path $exe) {
    Start-Process $exe
  } else {
    Write-Host "Shell exe not built; starting Core + Web UI on http://127.0.0.1:17920 ..."
    $proc = Start-Process -FilePath "python" -ArgumentList "`"$root\core\main.py`"" -WorkingDirectory $root -PassThru
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline) {
      try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:17920/api/health" -TimeoutSec 2 -UseBasicParsing
        if ($resp.StatusCode -eq 200) { break }
      } catch {
        Start-Sleep -Milliseconds 300
      }
    }
    Start-Process "http://127.0.0.1:17920"
    Wait-Process -Id $proc.Id
  }
}
