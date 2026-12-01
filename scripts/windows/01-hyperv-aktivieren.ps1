#Requires -RunAsAdministrator
<#
  Schaltet Hyper-V unter Windows 11 Pro ein.
  Danach ist ein Neustart von Windows nötig.

  Aufruf (PowerShell als Administrator):
    powershell -ExecutionPolicy Bypass -File .\scripts\windows\01-hyperv-aktivieren.ps1
#>

$ErrorActionPreference = 'Stop'

$feature = Get-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-All
if ($feature.State -eq 'Enabled') {
    Write-Host 'Hyper-V ist bereits aktiv. Weiter mit 02-master-vm-erstellen.ps1.' -ForegroundColor Green
    return
}

Write-Host 'Hyper-V wird eingeschaltet ...'
Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-All -All -NoRestart | Out-Null

Write-Host ''
Write-Host 'Fertig. Bitte Windows jetzt neu starten.' -ForegroundColor Green
Write-Host 'Nach dem Neustart: 02-master-vm-erstellen.ps1 als Administrator ausführen.'
