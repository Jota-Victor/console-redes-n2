<#
.SYNOPSIS
  Desfaz a instalacao do agente: para e remove a tarefa agendada e a regra de firewall.
  NAO apaga VMs. Use -ApagarTudo para apagar tambem a pasta do agente (inclui o segredo e o log).
#>
param([string]$Destino = (Join-Path $env:USERPROFILE "LabAgente"), [int]$Porta = 8765, [switch]$ApagarTudo)
Stop-ScheduledTask -TaskName "N2-Lab-Agente" -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName "N2-Lab-Agente" -Confirm:$false -ErrorAction SilentlyContinue
Write-Host "[ OK ] Tarefa agendada removida."
$cmd = "Remove-NetFirewallRule -DisplayName 'N2 Lab Agente (TCP $Porta)' -ErrorAction SilentlyContinue"
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($admin) { Invoke-Expression $cmd } else {
  $enc = [Convert]::ToBase64String([System.Text.Encoding]::Unicode.GetBytes($cmd))
  Start-Process -FilePath powershell.exe -Verb RunAs -Wait -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", $enc)
}
Write-Host "[ OK ] Regra de firewall removida (se existia)."
if ($ApagarTudo -and (Test-Path $Destino)) { Remove-Item -Recurse -Force $Destino; Write-Host "[ OK ] Pasta $Destino apagada." }
Write-Host "As VMs LAB-* nao foram tocadas. Para listar:  VBoxManage list vms"
