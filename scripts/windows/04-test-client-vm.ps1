#Requires -RunAsAdministrator
<#
  Erstellt eine Test-Client-VM ohne Festplatte, die per Netzwerk (PXE) vom
  Master bootet – so wie später die echten Client-PCs über Ethernet.
  Master-VM und Test-Client hängen beide am "Default Switch".

  Aufruf (PowerShell als Administrator):
    powershell -ExecutionPolicy Bypass -File .\scripts\windows\04-test-client-vm.ps1
  Entfernen:
    powershell -ExecutionPolicy Bypass -File .\scripts\windows\04-test-client-vm.ps1 -Remove
#>

param(
    [string]$VmName   = 'VirtualCompany-Client-Test',
    [int]   $MemoryMB = 2560,
    [int]   $Cpus     = 2,
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'

$existing = Get-VM -Name $VmName -ErrorAction SilentlyContinue
if ($Remove) {
    if ($existing) {
        if ($existing.State -ne 'Off') { Stop-VM -Name $VmName -TurnOff -Force }
        Remove-VM -Name $VmName -Force
        Write-Host "VM '$VmName' entfernt." -ForegroundColor Green
    } else {
        Write-Host "Keine VM '$VmName' vorhanden."
    }
    return
}
if ($existing) {
    Write-Host "VM '$VmName' gibt es schon – wird nur gestartet."
} else {
    New-VM -Name $VmName -Generation 2 -MemoryStartupBytes ([long]$MemoryMB * 1MB) -NoVHD -SwitchName 'Default Switch' | Out-Null
    Set-VMProcessor -VMName $VmName -Count $Cpus
    Set-VMMemory    -VMName $VmName -DynamicMemoryEnabled $false
    Set-VM          -Name   $VmName -CheckpointType Disabled -AutomaticCheckpointsEnabled $false
    # iPXE ist nicht signiert -> Secure Boot aus (wie später an den echten Clients)
    Set-VMFirmware  -VMName $VmName -EnableSecureBoot Off
    Set-VMFirmware  -VMName $VmName -FirstBootDevice (Get-VMNetworkAdapter -VMName $VmName)
    Write-Host "VM '$VmName' angelegt (keine Festplatte, Netzwerk-Boot)." -ForegroundColor Green
}
Start-VM -Name $VmName
Write-Host "Gestartet. MAC-Adresse: $((Get-VMNetworkAdapter -VMName $VmName).MacAddress)"
