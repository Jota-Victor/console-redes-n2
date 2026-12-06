# Evidências

Cada evidência indica **versão, ambiente, ação e resultado** (item 11 do enunciado). Capturas de tela soltas **não** bastam.

## Como registrar

- Comando em Linux: `bash tools/evidencia.sh T-DNS-01 "descrição" -- comando args…` (grava aqui, com versão e ambiente, e mascara senhas óbvias).
- Comando no Windows: `... | Tee-Object evidencias\T-VDI-01_windows.txt` e, no cabeçalho do arquivo, escrever à mão versão, ambiente, ação e resultado.
- Captura de tela: salvar em `evidencias/img/` e referenciar num `.md` copiado de `MODELO.md` (que obriga a dizer o que a imagem prova).
- **Antes do commit:** `git diff --cached evidencias/` e conferir que **não há senha, chave nem segredo**.

## Índice (preencher à medida que as evidências reais forem geradas)

| Teste | Arquivo(s) | Data | Versão | Resultado |
|---|---|---|---|---|
| T-BASE | `docs/evidencias/verificacao.txt` · `docs/evidencias/verificacao-https.txt` (parte 1, já existentes) | | | |
| T-DNS-01 / 02 | | | | |
| T-DHCP-01 / 02 | | | | |
| T-VDI-01 … 04 | | | | |
| T-EXT-01 / 02 | | | | |
| T-SEG · T-AUD · T-DEP | | | | |

> Os arquivos `verificacao*.txt` vieram da parte 1 do projeto e ficam em `docs/evidencias/` como evidência da base (T-BASE).
