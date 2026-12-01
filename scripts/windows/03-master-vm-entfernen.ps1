#Requires -RunAsAdministrator
<#
  Entfernt die Installations-VM wieder. Die Daten auf der 240-GB-Platte
  (das installierte Ubuntu) bleiben dabei unverändert.

  Die Platte bleibt in Windows absichtlich OFFLINE: Windows kann das
  Linux-Dateisystem nicht lesen und würde sonst anbieten, die Platte zu
  formatieren. Einfach abziehen und in den Master einbauen.

  Aufruf (PowerShell als Administrator):
    powershell -ExecutionPolicy Bypass -File .\scripts\windows\03-master-vm-entfernen.ps1
#>

param(
    [string]$VmName = 'VirtualCompany-Master'
)

$ErrorActionPreference = 'Stop'

$vm = Get-VM -Name $VmName -ErrorAction SilentlyContinue
if (-not $vm) {
    Write-Host "Keine VM namens '$VmName' vorhanden. Nichts zu tun." -ForegroundColor Green
    return
}

if ($vm.State -ne 'Off') {
    Write-Host 'Die VM läuft noch. Bitte Ubuntu in der VM normal herunterfahren und das Skript erneut starten.' -ForegroundColor Yellow
    exit 1
}

Remove-VM -Name $VmName -Force
Write-Host "VM '$VmName' entfernt. Ubuntu auf der Platte ist unverändert." -ForegroundColor Green
Write-Host 'Die Platte kann jetzt abgezogen und in den Master eingebaut werden.'
