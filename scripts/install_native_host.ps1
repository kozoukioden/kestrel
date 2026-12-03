param(
  [string]$ExtensionOrigin = "",
  [string]$FirefoxExtensionId = "kestrel@downloader.local"
)

$root = Split-Path -Parent $PSScriptRoot
$hostExe = "$root\shell\NativeHost\bin\Release\net8.0\Kestrel.NativeHost.exe"
if (-not (Test-Path $hostExe)) {
  Write-Error "NativeHost executable not found at $hostExe. Build Release binary first."
  exit 1
}

New-Item -ItemType Directory -Path "$root\data" -Force | Out-Null

if (-not $ExtensionOrigin) {
  Write-Warning "No -ExtensionOrigin passed (e.g. 'chrome-extension://<32-char-id>/'). Skipping Chromium registry registration (Chrome forbids wildcard '*')."
} else {
  $manifestPath = "$root\data\com.kestrel.downloader.json"
  $json = @{
    name = "com.kestrel.downloader"
    description = "Kestrel Download Engine Native Messaging Bridge"
    path = $hostExe
    type = "stdio"
    allowed_origins = @($ExtensionOrigin)
  } | ConvertTo-Json -Depth 4
  Set-Content -Path $manifestPath -Value $json -Encoding UTF8

  foreach ($regBase in @(
    "HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.kestrel.downloader",
    "HKCU:\Software\Microsoft\Edge\NativeMessagingHosts\com.kestrel.downloader",
    "HKCU:\Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\com.kestrel.downloader"
  )) {
    New-Item -Path $regBase -Force | Out-Null
    Set-ItemProperty -Path $regBase -Name "(Default)" -Value $manifestPath
  }
  Write-Host "Registered Chromium NativeHost -> $manifestPath ($ExtensionOrigin)"
}

$ffManifestPath = "$root\data\com.kestrel.downloader.firefox.json"
$ffJson = @{
  name = "com.kestrel.downloader"
  description = "Kestrel Download Engine Native Messaging Bridge"
  path = $hostExe
  type = "stdio"
  allowed_extensions = @($FirefoxExtensionId)
} | ConvertTo-Json -Depth 4
Set-Content -Path $ffManifestPath -Value $ffJson -Encoding UTF8
New-Item -Path "HKCU:\Software\Mozilla\NativeMessagingHosts\com.kestrel.downloader" -Force | Out-Null
Set-ItemProperty -Path "HKCU:\Software\Mozilla\NativeMessagingHosts\com.kestrel.downloader" -Name "(Default)" -Value $ffManifestPath
Write-Host "Registered Firefox NativeHost -> $ffManifestPath ($FirefoxExtensionId)"
