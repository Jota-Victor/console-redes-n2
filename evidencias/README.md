# Evidências

Cada evidência indica **versão, ambiente, ação e resultado** (item 11 do enunciado). Capturas de tela soltas **não** bastam.

## Como registrar

- Comando em Linux: `bash tools/evidencia.sh T-DNS-01 "descrição" -- comando args…` (grava aqui, com versão e ambiente, e mascara senhas óbvias).
- Comando no Windows: `... | Tee-Object evidencias\T-VDI-01_windows.txt` e, no cabeçalho do arquivo, escrever à mão versão, ambiente, ação e resultado.
- Captura de tela: salvar em `evidencias/img/` e referenciar num `.md` copiado de `MODELO.md` (que obriga a dizer o que a imagem prova).
- **Antes do commit:** `git diff --cached evidencias/` e conferir que **não há senha, chave nem segredo**.

## Índice

| Teste | Arquivo(s) | Data | Versão | Resultado |
|---|---|---|---|---|
| T-BASE | `T-BASE.md` · `T-BASE_20261209-152706.txt` · `../docs/evidencias/verificacao*.txt` | 09/12/2026 | `0a8d4e4` | 0 falhas na rodada final |
| T-DNS-01 / 02 | `T-DNS-01_20261206-025145.txt` · `T-DNS-02a_20261206-025154.txt` · `T-DNS-02c_20261206-025657.txt` | 06/12/2026 | ver cabeçalho do arquivo | aprovado |
| T-DHCP-01 / 02 | `T-DHCP-01_20261206-031155.txt` · `T-DHCP-01_20261206-032014.txt` · `T-DHCP-01b_20261206-031206.txt` · `T-DHCP-01b_20261206-032024.txt` · `T-DHCP-02_20261206-164626.txt` | 06/12/2026 | ver cabeçalho do arquivo | aprovado |
| T-VDI-01 | `img/T-VDI-01_captura-*.png` | 08/12/2026 | ver cabeçalho do arquivo | aprovado |
| T-VDI-02 / 04 | `T-VDI-02-04.md` · `T-VDI-02-04_20261209-125041.txt` | 09/12/2026 | `0a8d4e4` | 0 falhas |
| T-VDI-03 | `T-VDI-03.md` · `diagnostico-lab-agent.txt` | 09/12/2026 | `0a8d4e4` | parcial (ver ficha) |
| T-EXT-01 / 02 | `T-EXT-01.md` · `T-EXT-02.md` · `T-EXT-01-tc-classes_20261209-111658.txt` · `T-EXT-01-tc-fila_20261209-110753.txt` · `T-EXT-01-tc-filtros_20261209-111919.txt` · `T-EXT-02a-tc_20261209-113742.txt` · `T-EXT-02b_20261209-114258.txt` · `qos/` | 09/12/2026 | `0a8d4e4` | aprovado |
| T-SEG | `T-SEG.md` | 09/12/2026 | `0a8d4e4` | aprovado |
| T-AUD | `T-AUD.md` | 09/12/2026 | `0a8d4e4` | aprovado com ressalvas |
| T-DEP | `T-DEP_20261209-133536.txt` · `suite-automatica-clone-limpo.txt` | 09/12/2026 | `ef61840` (tag `entrega-final-n2`) | aprovado: 301 testes OK |

> As capturas ficam em `img/` (48 imagens), citadas nas fichas `T-*.md`. `suite-automatica.txt` é a rodada anterior (296 testes), mantida como histórico.
> As evidências foram gravadas na versão indicada; a tag final só acrescenta documentos e correções de ferramentas.

> Os arquivos `verificacao*.txt` vieram da parte 1 do projeto e ficam em `docs/evidencias/` como evidência da base (T-BASE).
