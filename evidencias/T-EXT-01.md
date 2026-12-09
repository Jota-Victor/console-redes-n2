# Evidência — T-EXT-01 — Fila única × classes de serviço (medição)

| Campo | Valor |
|---|---|
| Requisito(s) | RF-EXT-01/04 |
| Versão (tag/commit) | `0a8d4e4` (a tag final `entrega-final-n2` só acrescenta documentos e correções de ferramentas) |
| Ambiente (máquina, usuário, SO) | Windows 11 com VirtualBox 7.2.8 (host); Debian-Servidor (console); Ubuntu-Cliente (usuario vboxuser) |
| Data e hora | 09/12/2026 (horas dos arquivos em UTC, 3 h à frente de Brasília) |
| Preparação | Medidor de QoS no Debian e no Ubuntu; enlace de 20000 kbit/s; 4 fluxos de volume. |
| Ação realizada (comandos ou cliques) | Aplicar a política de fila única e medir 3 vezes; aplicar a política de classes e medir 3 vezes; comparar com `qos_medidor.py comparar`; conferir `tc -s` e os filtros por porta de origem. |
| Resultado esperado | Tabela comparativa com números medidos; `tc -s` coerente. |
| Resultado obtido | Com o enlace cheio, o interativo TCP passou de 73,91 ms de mediana (fila única) para 0,27 ms (classes); p95 de 88,86 para 0,49 ms; perda 0%. O volume foi de 19,11 para 17,2 Mbit/s (0,90×). As saídas do `tc` mostram a raiz htb com a classe padrão 0x20 e os filtros por porta. |
| Veredito | APROVADO |
| Arquivos anexos | `T-EXT-01-tc-classes_20261209-111658.txt` · `T-EXT-01-tc-fila_20261209-110753.txt` · `T-EXT-01-tc-filtros_20261209-111919.txt` · `qos/fila_unica-1.json` · `qos/fila_unica-2.json` · `qos/fila_unica-3.json` · `qos/classes-1.json` · `qos/classes-2.json` · `qos/classes-3.json` · `qos/comparacao-qos.md` |

**O que a captura prova** (uma frase por grupo de imagens):

- `img/T-EXT-01_classes-politica-em-vigor.png`, `img/T-EXT-01_classes-versao-v3.png`, `img/T-EXT-01_fila-unica-v2.png`, `img/T-EXT-01_medicao-classes-1-e-2.png`, `img/T-EXT-01_medicao-classes-3.png`, `img/T-EXT-01_medicao-fila-unica-1.png`, `img/T-EXT-01_medicao-fila-unica-2-e-3.png`, `img/T-EXT-01_tabela-comparativa.png`, `img/T-EXT-01_tc-classes-1.png`, `img/T-EXT-01_tc-classes-2.png`, `img/T-EXT-01_tc-fila-unica.png`, `img/T-EXT-01_tc-filtros-1.png`, `img/T-EXT-01_tc-filtros-2.png`: as páginas de QoS com a política aplicada e a saída das medições de cada repetição.
