#Requires -RunAsAdministrator
<#
  Erstellt eine Hyper-V-VM, die die externe 240-GB-Platte direkt durchgereicht
  bekommt, und startet den Ubuntu-Installer darin. Ubuntu wird so auf die echte
  Platte installiert, die später in den Master eingebaut wird.

  Sicherheit:
  - Die Platte wird über Name, Anschluss (USB) und Größe gesucht, nicht über eine
    feste Nummer. Passt nicht genau eine Platte, bricht das Skript ab.
  - Die Windows-System- und Boot-Platte wird nie angefasst.
  - Vor jeder Änderung muss die Auswahl mit JA bestätigt werden.

  Aufruf (PowerShell als Administrator):
    powershell -ExecutionPolicy Bypass -File .\scripts\windows\02-master-vm-erstellen.ps1
#>

param(
    [string]$IsoPath  = "$env:USERPROFILE\Downloads\ubuntu-26.04.1-desktop-amd64.iso",
    [string]$VmName   = 'VirtualCompany-Master',
    [string]$DiskName = 'External USB3.0',
    # Achtung: PowerShells "GB" sind GiB (2^30 Bytes). Platten werden in
    # Dezimal-GB verkauft: 240 GB = 240.000.000.000 Bytes = 223,6 GiB.
    [long]  $MinSize  = 235000000000,
    [long]  $MaxSize  = 245000000000,
    [int]   $MemoryMB = 4096,
    [int]   $Cpus     = 4
)

$ErrorActionPreference = 'Stop'

function Stop-WithError([string]$Message) {
    Write-Host "FEHLER: $Message" -ForegroundColor Red
    exit 1
}

# --- Voraussetzungen ---------------------------------------------------------
if (-not (Get-Command New-VM -ErrorAction SilentlyContinue)) {
    Stop-WithError 'Hyper-V ist nicht aktiv. Zuerst 01-hyperv-aktivieren.ps1 ausführen und neu starten.'
}
if (-not (Test-Path $IsoPath)) {
    Stop-WithError "Ubuntu-ISO nicht gefunden: $IsoPath"
}
if (Get-VM -Name $VmName -ErrorAction SilentlyContinue) {
    Stop-WithError "Es gibt schon eine VM namens '$VmName'. Erst mit 03-master-vm-entfernen.ps1 entfernen."
}

$freeMB = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1KB)
if ($freeMB -lt $MemoryMB) {
    Write-Host "WARNUNG: Nur $freeMB MB RAM frei, die VM braucht $MemoryMB MB." -ForegroundColor Yellow
    Write-Host '         Bitte Browser und andere große Programme schließen, sonst startet die VM nicht.' -ForegroundColor Yellow
}

# --- Ziel-Platte suchen ------------------------------------------------------
$candidates = @(Get-Disk | Where-Object {
    $_.BusType -eq 'USB' -and
    $_.FriendlyName -eq $DiskName -and
    $_.Size -ge $MinSize -and $_.Size -le $MaxSize -and
    -not $_.IsBoot -and -not $_.IsSystem
})

if ($candidates.Count -ne 1) {
    Write-Host 'Gefundene Platten:'
    Get-Disk | Format-Table Number, FriendlyName, BusType, @{n='GB';e={[math]::Round($_.Size/1GB)}}, IsBoot, IsSystem -AutoSize
    Stop-WithError "Es muss genau eine USB-Platte '$DiskName' mit ca. 240 GB geben, gefunden: $($candidates.Count)."
}
$disk = $candidates[0]

Write-Host ''
Write-Host 'Diese Platte wird an die VM durchgereicht und vom Ubuntu-Installer GELÖSCHT:' -ForegroundColor Yellow
$disk | Format-Table Number, FriendlyName, BusType, @{n='GB';e={[math]::Round($_.Size/1GB)}}, PartitionStyle -AutoSize
Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue |
    Format-Table PartitionNumber, DriveLetter, Type, @{n='GB';e={[math]::Round($_.Size/1GB,1)}} -AutoSize

$answer = Read-Host 'Ist das die richtige Platte? Zum Fortfahren JA eintippen'
if ($answer -cne 'JA') {
    Write-Host 'Abgebrochen, nichts verändert.'
    exit 0
}

# --- Platte für Windows offline schalten (Pflicht für Durchreichen) ----------
if (-not $disk.IsOffline) {
    Write-Host "Platte $($disk.Number) wird in Windows offline geschaltet ..."
    Set-Disk -Number $disk.Number -IsOffline $true
}

# --- VM anlegen --------------------------------------------------------------
$switch = Get-VMSwitch -Name 'Default Switch' -ErrorAction SilentlyContinue
if (-not $switch) {
    Write-Host "WARNUNG: 'Default Switch' fehlt, die VM hat kein Internet. Installation geht trotzdem." -ForegroundColor Yellow
}

Write-Host "VM '$VmName' wird angelegt ..."
$vmArgs = @{
    Name               = $VmName
    Generation         = 2
    MemoryStartupBytes = [long]$MemoryMB * 1MB
    NoVHD              = $true
}
if ($switch) { $vmArgs.SwitchName = $switch.Name }
New-VM @vmArgs | Out-Null

Set-VMProcessor -VMName $VmName -Count $Cpus
Set-VMMemory    -VMName $VmName -DynamicMemoryEnabled $false
Set-VM          -Name   $VmName -CheckpointType Disabled -AutomaticCheckpointsEnabled $false
# Ubuntu bootet mit Secure Boot nur mit der Microsoft-UEFI-CA-Vorlage
Set-VMFirmware  -VMName $VmName -EnableSecureBoot On -SecureBootTemplate MicrosoftUEFICertificateAuthority

Add-VMDvdDrive       -VMName $VmName -Path $IsoPath
Add-VMHardDiskDrive  -VMName $VmName -DiskNumber $disk.Number
Set-VMFirmware       -VMName $VmName -FirstBootDevice (Get-VMDvdDrive -VMName $VmName)

# --- Starten -----------------------------------------------------------------
Write-Host 'VM wird gestartet ...'
Start-VM -Name $VmName
Start-Process vmconnect.exe -ArgumentList 'localhost', $VmName

Write-Host ''
Write-Host 'Fertig. Im neuen Fenster läuft der Ubuntu-Installer.' -ForegroundColor Green
Write-Host 'Weiter mit docs/01a-installation-per-vm.md, Abschnitt "Ubuntu in der VM installieren".'
