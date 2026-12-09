# Evidência — T-AUD — Trilha de auditoria consultável

| Campo | Valor |
|---|---|
| Requisito(s) | RF-AUD-01 |
| Versão (tag/commit) | `0a8d4e4` (a tag final `entrega-final-n2` só acrescenta documentos e correções de ferramentas) |
| Ambiente (máquina, usuário, SO) | Windows 11 com VirtualBox 7.2.8 (host); Debian-Servidor (console); Ubuntu-Cliente (usuario vboxuser) |
| Data e hora | 09/12/2026 (horas dos arquivos em UTC, 3 h à frente de Brasília) |
| Preparação | Operações DNS, QoS e do laboratório já executadas. |
| Ação realizada (comandos ou cliques) | Executar operações, sair, entrar de novo e abrir a página Auditoria filtrando por operação (`dns`, `reconciliar`, solicitar). |
| Resultado esperado | Trilha consultável e ligada ao resultado e à correlação. |
| Resultado obtido | A trilha é consultável depois de novo login e mostra operação e resultado. Ressalvas: o detalhe de `lab · excluir` mostra "instancia: undefined → undefined"; o horário "consultado às" é inconsistente; o journal do agente não grava a correlação (a ligação é feita por operação, número da tarefa e horário). |
| Veredito | APROVADO, com ressalvas (ver Resultado obtido) |
| Arquivos anexos |  |

**O que a captura prova** (uma frase por grupo de imagens):

- `img/T-AUD_1-dns-criado.png`, `img/T-AUD_2-dns-removido.png`, `img/T-AUD_3-auditoria-dns-com-correlacao.png`, `img/T-AUD_4-journalctl-agente.png`: a página Auditoria filtrada pelas operações executadas.
