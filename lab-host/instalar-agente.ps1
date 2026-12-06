<#
.SYNOPSIS
  Instala o agente do laboratorio virtual neste computador (Windows 11 + VirtualBox).

.DESCRIPTION
  1. confere Python 3.9+, VBoxManage e a rede host-only (192.168.56.1);
  2. copia lab_agent.py, escreve a configuracao e gera o segredo compartilhado (se ainda nao existir);
  3. roda o DIAGNOSTICO no VirtualBox real (uma VM descartavel, criada e apagada);
  4. cria a regra de firewall (somente 192.168.56.10 -> porta 8765) e a tarefa agendada (inicia no logon).

  O agente NUNCA escuta em 0.0.0.0: so no IP da rede host-only, e so aceita pedidos assinados (HMAC) do Debian.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\instalar-agente.ps1
#>
[CmdletBinding()]
param(
  [string]$Destino = (Join-Path $env:USERPROFILE "LabAgente"),
  [string]$IpHost = "192.168.56.1",
  [string]$IpDebian = "192.168.56.10",
  [int]$Porta = 8765,
  [switch]$SemTarefa,
  [switch]$SemFirewall,
  [switch]$PularDiagnostico
)

function Info($m)  { Write-Host "[ .. ] $m" }
function Ok($m)    { Write-Host "[ OK ] $m" -ForegroundColor Green }
function Aviso($m) { Write-Host "[AVISO] $m" -ForegroundColor Yellow }
function Falha($m) { Write-Host "[FALHA] $m" -ForegroundColor Red; exit 1 }

$NomeRegra = "N2 Lab Agente (TCP $Porta)"
$NomeTarefa = "N2-Lab-Agente"
$Aqui = Split-Path -Parent $MyInvocation.MyCommand.Path

# --- 1. pre-requisitos ---------------------------------------------------------------------------------------
$python = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
  $exe = & py -3 -c "import sys; print(sys.executable)" 2>$null
  if ($LASTEXITCODE -eq 0 -and $exe) { $python = ([string]$exe).Trim() }
}
if (-not $python) {
  $c = Get-Command python -ErrorAction SilentlyContinue
  if ($c -and $c.Source -notmatch "WindowsApps") { $python = $c.Source }
}
if (-not $python) {
  Falha "Python 3 nao encontrado. Instale com:  winget install -e --id Python.Python.3.12   (depois feche e abra o PowerShell)"
}
& $python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)"
if ($LASTEXITCODE -ne 0) { Falha "Python 3.9 ou mais novo e necessario: $python" }
Ok "Python: $python"

$vbox = $null
$candidatos = @()
if ($env:VBOX_MSI_INSTALL_PATH) { $candidatos += (Join-Path $env:VBOX_MSI_INSTALL_PATH "VBoxManage.exe") }
if ($env:VBOX_INSTALL_PATH) { $candidatos += (Join-Path $env:VBOX_INSTALL_PATH "VBoxManage.exe") }
$candidatos += "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
foreach ($c in $candidatos) { if (-not $vbox -and (Test-Path $c)) { $vbox = $c } }
if (-not $vbox) { Falha "VBoxManage.exe nao encontrado. O VirtualBox esta instalado?" }
Ok ("VBoxManage: $vbox (versao " + ((& $vbox --version) -join "") + ")")

if (-not (Get-NetIPAddress -IPAddress $IpHost -AddressFamily IPv4 -ErrorAction SilentlyContinue)) {
  Falha "Nenhuma placa deste computador tem o IP $IpHost. Rode antes:  powershell -NoProfile -ExecutionPolicy Bypass -File .\configurar-hostonly.ps1"
}
Ok "Rede host-only presente ($IpHost)"

# --- 2. arquivos, configuracao e segredo --------------------------------------------------------------------
New-Item -ItemType Directory -Force -Path $Destino | Out-Null
$origemAgente = Join-Path $Aqui "lab_agent.py"
if (-not (Test-Path $origemAgente)) { Falha "lab_agent.py nao esta ao lado deste script ($Aqui)." }
Copy-Item -Force $origemAgente (Join-Path $Destino "lab_agent.py")

$dirVms = $null
$prop = & $vbox list systemproperties | Select-String "Default machine folder"
if ($prop) { $dirVms = ($prop.Line -split ":", 2)[1].Trim() }
if (-not $dirVms) { $dirVms = Join-Path $env:USERPROFILE "VirtualBox VMs" }

$arqCfg = Join-Path $Destino "agente-lab.json"
$cfg = [ordered]@{
  bind = $IpHost; porta = $Porta; origens = @($IpDebian); vboxmanage = $vbox; bases = @("BASE-LINUX-v1"); redes = @("lab")
  max_cpus = 2; max_memoria_mib = 4096; dir_vms = $dirVms; segredo_arquivo = "segredo.txt"; log = "lab-agente.log"
}
$cfg | ConvertTo-Json -Depth 4 | Set-Content -Path $arqCfg -Encoding ASCII
Set-Content -Path (Join-Path $Destino "python-caminho.txt") -Value $python -Encoding ASCII
Ok "Configuracao: $arqCfg"

$arqSeg = Join-Path $Destino "segredo.txt"
if (-not (Test-Path $arqSeg)) {
  $b = New-Object byte[] 32
  $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
  $rng.GetBytes($b)
  $rng.Dispose()
  $hex = -join ($b | ForEach-Object { $_.ToString("x2") })
  [System.IO.File]::WriteAllText($arqSeg, $hex, (New-Object System.Text.UTF8Encoding($false)))
  Ok "Segredo novo gerado (64 caracteres) em $arqSeg"
} else {
  Info "Segredo ja existia: mantido."
}
$quem = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
& icacls $arqSeg /inheritance:r /grant:r "${quem}:(R,W)" | Out-Null
Ok "Segredo legivel somente por $quem"

# --- 3. diagnostico no VirtualBox real ---------------------------------------------------------------------
if (-not $PularDiagnostico) {
  Info "Diagnostico: cria e apaga uma VM descartavel (LAB-DIAG0000)..."
  & $python (Join-Path $Destino "lab_agent.py") --config $arqCfg --diagnostico
  if ($LASTEXITCODE -ne 0) { Falha "O diagnostico acusou FALHA. Copie a saida acima e envie para analise antes de continuar." }
  Ok "Diagnostico sem falhas"
}

# --- 4. firewall --------------------------------------------------------------------------------------------
if (-not $SemFirewall) {
  $cmdFw = "Remove-NetFirewallRule -DisplayName '$NomeRegra' -ErrorAction SilentlyContinue; " +
           "New-NetFirewallRule -DisplayName '$NomeRegra' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Porta " +
           "-LocalAddress $IpHost -RemoteAddress $IpDebian -Profile Any | Out-Null"
  $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
  if ($admin) {
    Invoke-Expression $cmdFw
  } else {
    Info "Firewall: o Windows vai pedir permissao de administrador (aceite)."
    $enc = [Convert]::ToBase64String([System.Text.Encoding]::Unicode.GetBytes($cmdFw))
    Start-Process -FilePath powershell.exe -Verb RunAs -Wait -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", $enc)
  }
  if (Get-NetFirewallRule -DisplayName $NomeRegra -ErrorAction SilentlyContinue) {
    Ok "Firewall: entrada TCP $Porta liberada somente de $IpDebian para $IpHost"
  } else {
    Aviso "A regra de firewall nao foi criada (permissao negada?). Sem ela o Debian nao alcanca o agente."
  }
}

# --- 5. tarefa agendada -------------------------------------------------------------------------------------
if (-not $SemTarefa) {
  $pyw = Join-Path (Split-Path -Parent $python) "pythonw.exe"
  $exec = if (Test-Path $pyw) { $pyw } else { $python }
  $arg = "`"" + (Join-Path $Destino "lab_agent.py") + "`" --config `"" + $arqCfg + "`""
  $acao = New-ScheduledTaskAction -Execute $exec -Argument $arg -WorkingDirectory $Destino
  $gatilho = New-ScheduledTaskTrigger -AtLogOn -User $quem
  $ajustes = New-ScheduledTaskSettingsSet -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
             -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
  $princ = New-ScheduledTaskPrincipal -UserId $quem -LogonType Interactive -RunLevel Limited
  Unregister-ScheduledTask -TaskName $NomeTarefa -Confirm:$false -ErrorAction SilentlyContinue
  Register-ScheduledTask -TaskName $NomeTarefa -Action $acao -Trigger $gatilho -Settings $ajustes -Principal $princ -Description "Agente do laboratorio virtual N2 (VBoxManage)" | Out-Null
  Start-ScheduledTask -TaskName $NomeTarefa
  Start-Sleep -Seconds 4
  if (Get-NetTCPConnection -LocalAddress $IpHost -LocalPort $Porta -State Listen -ErrorAction SilentlyContinue) {
    Ok "Agente em execucao e escutando em ${IpHost}:$Porta (inicia sozinho a cada logon)"
  } else {
    Aviso "A tarefa foi criada, mas nada escuta em ${IpHost}:$Porta ainda. Veja $Destino\lab-agente.log ou rode .\iniciar-agente.ps1 para ver o erro."
  }
}

Write-Host ""
Write-Host "Proximo passo: levar o segredo ate o Debian SEM digitar:"
Write-Host "  scp -P 2222 `"$arqSeg`" administrador@127.0.0.1:/tmp/lab-segredo.txt"
