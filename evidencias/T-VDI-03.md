# Evidência — T-VDI-03 — Queda do agente durante a criação e reconciliação

| Campo | Valor |
|---|---|
| Requisito(s) | RF-VDI-06/08 |
| Versão (tag/commit) | `0a8d4e4` (a tag final `entrega-final-n2` só acrescenta documentos e correções de ferramentas) |
| Ambiente (máquina, usuário, SO) | Windows 11 com VirtualBox 7.2.8 (host); Debian-Servidor (console); Ubuntu-Cliente (usuario vboxuser) |
| Data e hora | 09/12/2026 (horas dos arquivos em UTC, 3 h à frente de Brasília) |
| Preparação | Agente `N2-Lab-Agente` ativo; criação de ambiente em andamento. |
| Ação realizada (comandos ou cliques) | Agente interrompido durante a criação; religado com `Start-ScheduledTask`; página Laboratório e botão **Reconciliar** (que fica na página Serviços); conferência com `VBoxManage list vms` e auditoria filtrada por `reconciliar`. |
| Resultado esperado | Estado reconciliado; sem VM `LAB-*` órfã; auditoria preservada. |
| Resultado obtido | A tarefa ficou como "Em criação"/"Resultado desconhecido" e, após Reconciliar, terminou em Falha com auditoria preservada. Porém a VM clone `LAB-74CEEFDA` continuou registrada (a consulta do agente não conhece VM sem etiqueta) e a exclusão pelo console informou "VM e disco removidos" sem remover nada; a VM foi removida à mão com `unregistervm --delete`, preservando `BASE-LINUX-v1` e as demais. |
| Veredito | PARCIAL (o estado e a auditoria foram reconciliados; a limpeza da VM órfã não é automática e o aviso de remoção é impreciso) |
| Arquivos anexos | `diagnostico-lab-agent.txt` |

**O que a captura prova** (uma frase por grupo de imagens):

- `img/T-VDI-03_1-em-criacao-resultado-desconhecido.png`, `img/T-VDI-03_2-botao-reconciliar-em-servicos.png`, `img/T-VDI-03_3-operacao-falha-apos-reconciliar.png`, `img/T-VDI-03_4-instancia-falha-com-excluir.png`, `img/T-VDI-03_5-excluir-concluido.png`, `img/T-VDI-03_6-auditoria-reconciliar.png`: sequência da falha do agente: tarefa em criação, resultado desconhecido, botão Reconciliar na página Serviços, tarefa em Falha e auditoria da reconciliação.
