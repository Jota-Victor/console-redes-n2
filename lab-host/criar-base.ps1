<#
.SYNOPSIS
  Cria a imagem-base BASE-LINUX-v1 a partir do Ubuntu-Cliente, em duas etapas.

  -Etapa Preparar   clona o Ubuntu-Cliente (precisa estar DESLIGADO) e liga uma placa NAT TEMPORARIA (placa 2)
                    para a instalacao dos pacotes. Depois, DENTRO da VM, rode convidado/preparar-base.sh.
  -Etapa Finalizar  (VM base desligada) remove a placa NAT e confere o estado final.
#>
param(
  [Parameter(Mandatory = $true)][ValidateSet("Preparar", "Finalizar")][string]$Etapa,
  [string]$Origem = "Ubuntu-Cliente",
  [string]$Base = "BASE-LINUX-v1",
  [string]$VBoxManage = ""
)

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
function Estado($nome) {
  $i = Vb showvminfo $nome --machinereadable
  if ($script:VbCodigo -ne 0) { return $null }
  return ($i | Select-String '^VMState="(.*)"$').Matches[0].Groups[1].Value
}
function Campo($nome, $chave) {
  $i = Vb showvminfo $nome --machinereadable
  $m = $i | Select-String ("^" + [regex]::Escape($chave) + '="(.*)"$')
  if ($m) { return $m.Matches[0].Groups[1].Value } else { return "" }
}

if ($Etapa -eq "Preparar") {
  $eo = Estado $Origem
  if (-not $eo) { Falha "VM '$Origem' nao encontrada." }
  if ($eo -ne "poweroff") { Falha "'$Origem' esta em '$eo'. Desligue-a (e espere terminar) antes: o clone herdaria o IP fixo .20 e brigaria com ela." }
  if (Estado $Base) { Falha "Ja existe uma VM '$Base'. Para refazer, exclua-a antes (VBoxManage unregistervm $Base --delete)." }
  Info "Clonando $Origem -> $Base (copia o disco inteiro; pode levar varios minutos)..."
  $saida = (Vb clonevm $Origem --name $Base --register) -join " "
  if ($script:VbCodigo -ne 0) { Falha "clonevm falhou: $saida" }
  $null = Vb modifyvm $Base --nic2 nat
  if ($script:VbCodigo -ne 0) { Falha "Nao consegui ligar a placa NAT temporaria." }
  Ok "Clone criado. Placa 1 = $(Campo $Base 'nic1') ($(Campo $Base 'intnet1')), placa 2 = $(Campo $Base 'nic2') (temporaria)"
  Write-Host ""
  Write-Host "Proximo passo: ligar a base (VBoxManage startvm $Base), entrar como vboxuser e rodar convidado/preparar-base.sh."
  exit 0
}

# Finalizar
$eb = Estado $Base
if (-not $eb) { Falha "VM '$Base' nao encontrada." }
if ($eb -ne "poweroff") { Falha "'$Base' esta em '$eb'. Rode 'poweroff' dentro dela e espere desligar." }
$null = Vb modifyvm $Base --nic2 none
if ($script:VbCodigo -ne 0) { Falha "Nao consegui remover a placa NAT temporaria." }
$n1 = Campo $Base "nic1"
$rede = Campo $Base "intnet1"
if ($n1 -ne "intnet" -or $rede -ne "lab") { Falha "A placa 1 deveria estar em rede interna 'lab' (esta: $n1 / $rede)." }
Ok "Placa NAT removida; placa 1 = rede interna '$rede'"
Ok ("Firmware da base: " + (Campo $Base "firmware") + " (o agente grava a identidade nos dois formatos)")
Write-Host ""
Write-Host "Base pronta. Nao ligue mais a $Base. Proximo passo no Debian: manage lab_inicializar --calcular-checksum"
