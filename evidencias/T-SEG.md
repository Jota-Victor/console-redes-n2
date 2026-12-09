# Evidência — T-SEG — Backend recusa o que o papel não permite

| Campo | Valor |
|---|---|
| Requisito(s) | RF-SEG-01 |
| Versão (tag/commit) | `0a8d4e4` (a tag final `entrega-final-n2` só acrescenta documentos e correções de ferramentas) |
| Ambiente (máquina, usuário, SO) | Windows 11 com VirtualBox 7.2.8 (host); Debian-Servidor (console); Ubuntu-Cliente (usuario vboxuser) |
| Data e hora | 09/12/2026 (horas dos arquivos em UTC, 3 h à frente de Brasília) |
| Preparação | Usuários `leitor1` e `operador1`. |
| Ação realizada (comandos ou cliques) | `leitor1` tentou criar registro DNS (e as demais ações restritas); `operador1` tentou aplicar QoS; contagem das recusas 403/401 no arquivo do verificador e conferência no journal. |
| Resultado esperado | Backend recusa (403), registra a tentativa e não expõe segredo. |
| Resultado obtido | As tentativas foram recusadas e registradas; nenhuma resposta ou registro expôs segredo. |
| Veredito | APROVADO |
| Arquivos anexos | `T-VDI-02-04_20261209-125041.txt` |

**O que a captura prova** (uma frase por grupo de imagens):

- `img/T-SEG_1-leitor-dns-so-consulta.png`, `img/T-SEG_2-operador-qos-so-consulta.png`, `img/T-SEG_3-recusas-403-no-servidor.png`: a recusa de cada ação não permitida ao papel e o registro correspondente.
