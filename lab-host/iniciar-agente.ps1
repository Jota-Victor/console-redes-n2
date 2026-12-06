<#
.SYNOPSIS
  Roda o agente do laboratorio em primeiro plano (mostra o log na tela). Ctrl+C encerra.
  Use para depurar ou para a demonstracao; o uso normal e a tarefa agendada criada por instalar-agente.ps1.
#>
param([string]$Destino = (Join-Path $env:USERPROFILE "LabAgente"))
$arqPy = Join-Path $Destino "python-caminho.txt"
if (-not (Test-Path $arqPy)) { Write-Host "[FALHA] Rode antes o instalar-agente.ps1."; exit 1 }
$python = (Get-Content $arqPy -Raw).Trim()
Stop-ScheduledTask -TaskName "N2-Lab-Agente" -ErrorAction SilentlyContinue
& $python (Join-Path $Destino "lab_agent.py") --config (Join-Path $Destino "agente-lab.json")
