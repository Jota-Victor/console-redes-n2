# Evidência — T-BASE — Funcionalidades anteriores preservadas

| Campo | Valor |
|---|---|
| Requisito(s) | RF-BASE-* |
| Versão (tag/commit) | `0a8d4e4` (a tag final `entrega-final-n2` só acrescenta documentos e correções de ferramentas) |
| Ambiente (máquina, usuário, SO) | Windows 11 com VirtualBox 7.2.8 (host); Debian-Servidor (console); Ubuntu-Cliente (usuario vboxuser) |
| Data e hora | 09/12/2026 (horas dos arquivos em UTC, 3 h à frente de Brasília) |
| Preparação | Console na versão da entrega; `verificar_console.py` copiado para o Ubuntu. |
| Ação realizada (comandos ou cliques) | Execução do `verificar_console.py` a partir do Ubuntu contra o console (HTTP, FTP, e-mail, SSH), registrada com `tools/evidencia.sh`. |
| Resultado esperado | Funcionalidades anteriores preservadas, 0 falhas. |
| Resultado obtido | 1ª rodada: 1 falha, porque o verificador esperava 5 serviços e o console já tem 7 (defeito do verificador, não do console; ajustado para 7). Uma rodada seguinte foi descartada por perda das variáveis de ambiente (terminal reiniciado, apontava para a porta 8000). Rodada final: 0 falhas. |
| Veredito | APROVADO |
| Arquivos anexos | `T-BASE_20261209-152706.txt` · `../docs/evidencias/verificacao.txt` · `../docs/evidencias/verificacao-https.txt` |

**O que a captura prova** (uma frase por grupo de imagens):

- `img/T-BASE_rodada1-com-1-falha-a.png`, `img/T-BASE_rodada1-com-1-falha-b.png`: a 1ª rodada do verificador terminando com 1 falha (esperava 5 serviços; o console tem 7).
- `img/T-BASE_rodada-final-0-falhas-a.png`, `img/T-BASE_rodada-final-0-falhas-b.png`: o mesmo verificador, depois da correção, terminando com 0 falhas.
