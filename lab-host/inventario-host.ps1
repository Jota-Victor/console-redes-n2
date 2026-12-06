<#
.SYNOPSIS
  Inventario do computador fisico (Windows) e das VMs do VirtualBox para a documentacao (secao 9.2).
  So le: nao altera nada. Salve a saida:  .\inventario-host.ps1 | Out-File inventario-host.txt -Encoding utf8
#>
param([string]$VBoxManage = "")
$vbox = $VBoxManage
foreach ($c in @($env:VBOX_MSI_INSTALL_PATH, $env:VBOX_INSTALL_PATH, "C:\Program Files\Oracle\VirtualBox")) {
  if ($c -and -not $vbox -and (Test-Path (Join-Path $c "VBoxManage.exe"))) { $vbox = Join-Path $c "VBoxManage.exe" }
}
"Inventario gerado em $(Get-Date -Format s) por $env:USERNAME@$env:COMPUTERNAME"
"`n== Computador fisico =="
$os = Get-CimInstance Win32_OperatingSystem
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
"Sistema: $($os.Caption) $($os.Version)"
"CPU: $($cpu.Name) ($($cpu.NumberOfCores) nucleos, $($cpu.NumberOfLogicalProcessors) logicos)"
"RAM total: {0:N0} MiB; livre agora: {1:N0} MiB" -f ($os.TotalVisibleMemorySize / 1024), ($os.FreePhysicalMemory / 1024)
Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object { "Disco $($_.DeviceID) total {0:N1} GiB, livre {1:N1} GiB" -f ($_.Size / 1GB), ($_.FreeSpace / 1GB) }
"`n== Redes do Windows (IPv4) =="
Get-NetIPAddress -AddressFamily IPv4 | Sort-Object InterfaceAlias | ForEach-Object { "{0,-45} {1}/{2}" -f $_.InterfaceAlias, $_.IPAddress, $_.PrefixLength }
if (-not $vbox) { "`nVBoxManage nao encontrado."; return }
"`n== VirtualBox =="
"Versao: " + ((& $vbox --version) -join "")
"`n== VMs registradas =="
& $vbox list vms
"`n== Detalhes por VM (CPU, RAM, firmware, placas, MACs, estado) =="
foreach ($linha in (& $vbox list vms)) {
  if ($linha -match '^"(.+)" \{') {
    $nome = $Matches[1]
    "`n--- $nome ---"
    & $vbox showvminfo $nome --machinereadable | Select-String -Pattern '^(VMState|ostype|memory|cpus|firmware|nic[0-9]+|macaddress[0-9]+|intnet[0-9]+|hostonlyadapter[0-9]+|cableconnected[0-9]+)=' | ForEach-Object { $_.Line }
  }
}
"`n== Redes host-only =="
& $vbox list hostonlyifs | Select-String -Pattern '^(Name|IPAddress|NetworkMask|DHCP):'
"`n== DHCP do VirtualBox (nao deve haver servidor na rede interna 'lab') =="
& $vbox list dhcpservers
