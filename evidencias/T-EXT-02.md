# Evidência — T-EXT-02 — Recusa, reversão automática e reteste

| Campo | Valor |
|---|---|
| Requisito(s) | RF-EXT-02/05 |
| Versão (tag/commit) | `0a8d4e4` (a tag final `entrega-final-n2` só acrescenta documentos e correções de ferramentas) |
| Ambiente (máquina, usuário, SO) | Windows 11 com VirtualBox 7.2.8 (host); Debian-Servidor (console); Ubuntu-Cliente (usuario vboxuser) |
| Data e hora | 09/12/2026 (horas dos arquivos em UTC, 3 h à frente de Brasília) |
| Preparação | Mesma preparação do T-EXT-01. |
| Ação realizada (comandos ou cliques) | Tentar aplicar garantias que somam mais que o enlace (30000 kbit/s); aplicar uma política sem confirmar e esperar a janela de 60 s; reaplicar e confirmar; medir de novo (`classes-reteste`). |
| Resultado esperado | Recusa; reversão sem intervenção; reteste ok. |
| Resultado obtido | A soma de garantias acima do enlace foi recusada. A política não confirmada ficou pendente e foi revertida sozinha ao fim dos 60 s (lista de versões mostra pendente e revertida). Reaplicada e confirmada, o reteste foi medido em `qos/classes-reteste.json`. |
| Veredito | APROVADO |
| Arquivos anexos | `T-EXT-02a-tc_20261209-113742.txt` · `T-EXT-02b_20261209-114258.txt` · `qos/classes-reteste.json` |

**O que a captura prova** (uma frase por grupo de imagens):

- `img/T-EXT-02_a-entrada-invalida-recusada.png`, `img/T-EXT-02_a-tc-inalterado.png`, `img/T-EXT-02_b-aguardando-confirmacao.png`, `img/T-EXT-02_b-tc-apos-reversao.png`, `img/T-EXT-02_b-versao-revertida.png`, `img/T-EXT-02_d-reteste-classes-v6.png`, `img/T-EXT-02_d-reteste-fila-unica-v5.png`, `img/T-EXT-02_medicao-classes-reteste.png`: a recusa por soma de garantias, a política pendente, a reversão automática e a versão confirmada na lista de versões.
