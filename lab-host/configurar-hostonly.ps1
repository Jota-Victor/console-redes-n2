<#
.SYNOPSIS
  Garante a rede host-only 192.168.56.1/24 e liga a placa 3 do Debian-Servidor nela.
  Essa rede e SO para o console (Debian) falar com o agente do host; os clones ficam na rede interna "lab".
  A VM precisa estar DESLIGADA.
#>
param([string]$Vm = "Debian-Servidor", [string]$Ip = "192.168.56.1", [int]$Placa = 3, [string]$VBoxManage = "")

function Ok($m)    { Write-Host "[ OK ] $m" -ForegroundColor Green }
function Info($m)  { Write-Host "[ .. ] $m" }
function Falha($m) { Write-Host "[FALHA] $m" -ForegroundColor Red; exit 1 }

$vbox = $VBoxManage
foreach ($c in @($env:VBOX_MSI_INSTALL_PATH, $env:VBOX_INSTALL_PATH, "C:\Program Files\Oracle\VirtualBox")) {
  if ($c -and -not $vbox -and (Test-Path (Join-Path $c "VBoxManage.exe"))) { $vbox = Join-Path $c "VBoxManage.exe" }
}
if (-not $vbox) { Falha "VBoxManage.exe nao encontrado." }

function Vb {
  $saida = & $vbox @args 2>&1 | ForEach-Object { "$_" }
  $script:VbCodigo = $LASTEXITCODE
  return $saida
}

# 1. existe uma interface host-only com o IP desejado?
$blocos = @()
$atual = @{}
foreach ($l in (Vb list hostonlyifs)) {
  if ($l -match "^\s*$") { if ($atual.Count -gt 0) { $blocos += ,$atual; $atual = @{} }; continue }
  $p = $l -split ":", 2
  if ($p.Count -eq 2) { $atual[$p[0].Trim()] = $p[1].Trim() }
}
if ($atual.Count -gt 0) { $blocos += ,$atual }
$alvo = $blocos | Where-Object { $_["IPAddress"] -eq $Ip } | Select-Object -First 1
if ($alvo) {
  Ok ("Interface host-only ja existe: " + $alvo["Name"] + " ($Ip)")
  $nome = $alvo["Name"]
} else {
  Info "Criando uma interface host-only (se o Windows pedir permissao, aceite)..."
  $saida = (Vb hostonlyif create) -join " "
  if ($script:VbCodigo -ne 0) { Falha "Nao foi possivel criar a interface: $saida" }
  if ($saida -match "'([^']+)'") { $nome = $Matches[1] } else { Falha "Nao consegui ler o nome da interface criada: $saida" }
  $saida = (Vb hostonlyif ipconfig $nome --ip $Ip --netmask 255.255.255.0) -join " "
  if ($script:VbCodigo -ne 0) { Falha "Nao foi possivel definir o IP ${Ip}: $saida" }
  Ok "Interface criada: $nome ($Ip/24)"
}

# 2. a VM precisa estar desligada
$info = Vb showvminfo $Vm --machinereadable
if ($script:VbCodigo -ne 0) { Falha "VM '$Vm' nao encontrada." }
$estado = ($info | Select-String '^VMState="(.*)"$').Matches[0].Groups[1].Value
if ($estado -ne "poweroff") { Falha "A VM '$Vm' esta em '$estado'. Desligue-a (no Debian: poweroff) e rode de novo." }

# 3. placa host-only (VirtualBox 7.1+ usa --host-only-adapterN; antes era --hostonlyadapterN)
$null = Vb modifyvm $Vm "--nic$Placa" hostonly "--host-only-adapter$Placa" $nome
if ($script:VbCodigo -ne 0) {
  $null = Vb modifyvm $Vm "--nic$Placa" hostonly "--hostonlyadapter$Placa" $nome
  if ($script:VbCodigo -ne 0) { Falha "modifyvm recusou as duas grafias. Configure a placa $Placa pela interface grafica (Rede > Adaptador $Placa > Host-Only)." }
}
$info = Vb showvminfo $Vm --machinereadable
$modo = ($info | Select-String "^nic$Placa=`"(.*)`"$").Matches[0].Groups[1].Value
if ($modo -ne "hostonly") { Falha "Conferi e a placa $Placa esta em '$modo', nao em hostonly." }
Ok "Placa $Placa de '$Vm' = host-only em '$nome'"
Write-Host ""
Write-Host "Proximo passo: ligar o Debian e configurar 192.168.56.10 na nova placa (deploy/rede-hostonly.sh)."
