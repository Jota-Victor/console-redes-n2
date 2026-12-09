# 5. Testes, rastreabilidade e evidências

## 5.1 O que foi validado, e como (leia primeiro)

Este documento separa **três níveis de prova**, porque o enunciado diz que *mocks não substituem a demonstração real*:

| Nível | O que é | Onde roda | O que prova | O que **não** prova |
|---|---|---|---|---|
| **A — automático, com simuladores** | Suíte Django (`manage.py test painel`): agentes **reais** (código de produção) conversando por socket/HTTP com `systemctl`, `named-checkzone`, `rndc`, `kea-dhcp4`, `tc`, `VBoxManage` e RDP **simulados** | sandbox de desenvolvimento e no Debian (`runuser -u console -- manage test painel`) | lógica de validação, autorização, estados, idempotência, cota/capacidade, recuperação, auditoria, protocolo dos agentes | que o BIND, o Kea, o `tc`, o VirtualBox 7.2.8 e o xrdp **reais** aceitam o que o código manda |
| **B — diagnóstico no ambiente real** | `autoteste_dns` · `autoteste_dhcp` · `autoteste_qos` · `lab_agent.py --diagnostico` | Debian e Windows reais | sintaxe e efeito de cada comando no software verdadeiro | o fluxo ponta a ponta com usuários |
| **C — manual, ponta a ponta** | Testes T-* da seção 5.4, com evidência em `evidencias/` | VMs reais | o requisito do enunciado, observado num cliente real | — |

**Estado em 05/12/2026 (entrega):** nível A concluído e verde; níveis **B e C são executados por Victor** seguindo o `docs/guia-execucao.md`,
e **nenhum resultado manual está registrado antes de ser executado** (as colunas "obtido" abaixo começam vazias).
A tabela de resultados da suíte (`5.2`) foi gerada pela execução real do comando no ambiente de desenvolvimento.

## 5.2 Suíte automática (nível A)

Comando: `CONSOLE_SECRET_KEY=x python manage.py test painel` — resultado e contagem em `evidencias/suite-automatica.txt` (gerado no fechamento da versão).

| Módulo | Cobre | Testes |
|---|---|---:|
| `test_acesso.py` | login, bloqueio, sessão expirada, usuários e perfis | 28 |
| `test_auditoria.py` | auditoria append-only, filtros, correlação | 16 |
| `test_configuracoes.py` | configuração versionada e agente de configuração | 26 |
| `test_servicos_ctl.py` | protocolo do agente root e operação de serviços | 23 |
| `test_tarefas.py` | tarefas, recurso exclusivo, idempotência, reconciliação | 17 |
| `test_dns.py` | DNS: agente real, validação, versões, reversão, cliente de consulta | 44 |
| `test_dhcp.py` | DHCP: reservas, parâmetros, concessões, validação do Kea, restauração | 21 |
| `test_agente_rede.py` | agente root v4: operações de DNS, DHCP e QoS (validação, lista fechada, montagem do `tc`, reversão) | 23 |
| `test_qos.py` | políticas, confirmação, reversão automática, versões, API | 19 |
| `test_qos_medidor.py` | estatística, servidor/cliente em *loopback*, comparação | 7 |
| `test_lab.py` | agente do host real (HMAC, validação, proteção da base) + console (admissão, provisionamento, falhas, autorização, API) | 46 |
| `test_convidado.py` | `lab-firstboot.sh` real em bash, `configurar-lab.sh`, `rede-hostonly.sh`, sintaxe dos scripts | 14 |

## 5.3 Matriz de rastreabilidade — requisito → componente → teste → evidência → versão

**Versão:** coluna preenchida com a **tag `entrega-final-n2`** e o hash do commit apresentado (a registrar no fechamento: `git rev-parse HEAD`).
**Testes A** = classe/arquivo automático; **testes C** = T-* manual (seção 5.4); **evidência** = arquivo que Victor gera em `evidencias/`.

| Requisito | Componente | Teste automático (A) | Teste manual (C) | Evidência esperada | Versão |
|---|---|---|---|---|---|
| RF-BASE-01 | `views.Entrar`, `permissoes` | `test_acesso` | T-SEG, T-AUD | login negado, sessão expirada | tag |
| RF-BASE-02/03/08 | `integracao/servicos`, agente root | `test_servicos_ctl` | T-BASE | `verificacao-https.txt` | tag |
| RF-BASE-04/05/06 | `integracao/ftp·email·ssh` | — (integração real) | T-BASE | `verificacao.txt` | tag |
| RF-DNS-01/02 | `dns_gestao`, agente `dns_aplicar`, `integracao/dns` | `test_dns.DnsDoConsoleTestes` | **T-DNS-01** | `dig` do Ubuntu + evento de auditoria | tag |
| RF-DNS-03/04 | validação em `dns_gestao` | `test_dns` (entradas inválidas) | **T-DNS-02** | recusa na tela + NXDOMAIN | tag |
| RF-DNS-05/06 | versões e reversão em `dns_gestao` | `test_dns` (restaurar, reversão) | **T-DNS-02** | versão restaurada conferida por `dig` | tag |
| RF-DHCP-01/02 | `dhcp_gestao.validar_config`, reservas | `test_dhcp` | **T-DHCP-02** | conflito recusado; reserva observada | tag |
| RF-DHCP-03 | `dhcp_gestao.listar_concessoes` | `test_dhcp`, `test_agente_rede.DhcpAgenteTestes` | **T-DHCP-01** | página de concessões × `kea-leases4.csv` | tag |
| RF-DHCP-04/06 | migração do Ubuntu (guia §3) | — | **T-DHCP-01** | `nmcli … DHCP4` com o servidor que respondeu | tag |
| RF-DHCP-05 | `kea-dhcp4 -t` no agente | `test_agente_rede` | T-DHCP-02 | restauração | tag |
| RF-VDI-01 | `lab_gestao.inicializar_catalogo` | `test_lab` (catálogo) | T-VDI-01 | `lab_inicializar` | tag |
| RF-VDI-02 | `lab_gestao._criar`, `lab_agent`, `lab-firstboot` | `test_lab` (criar percorre estados; identidade) | **T-VDI-01** | VM com UUID/dono; `hostname`/`nproc`/`free` no desktop | tag |
| RF-VDI-03 | `admitir`, trava de capacidade | `test_lab` (cota, capacidade, idempotência, memória real) | **T-VDI-02** | recusas sem VM duplicada | tag |
| RF-VDI-04 | `lab_gestao.obter`/`conexao` | `test_lab` (acesso negado) | **T-VDI-04** | 403 auditado | tag |
| RF-VDI-05 | `solicitar_desligar/iniciar/exclusao` | `test_lab` (ciclo de vida) | **T-VDI-04** | base e VMs anteriores preservadas | tag |
| RF-VDI-06 | `operacao_servicos.reconciliar`, tarefas | `test_lab` (timeout, reconciliação), `test_tarefas` | **T-VDI-03** | agente interrompido e retomado | tag |
| RF-VDI-07 | `lab_gestao.indicadores`, `lab_agent.op_metricas` | `test_lab` (indicadores) | T-VDI-01 | fonte e intervalo exibidos | tag |
| RF-VDI-08/09 | `_limpar_parcial`, `sincronizar` | `test_lab` (falhas, sincronização) | T-VDI-03 | nenhuma `LAB-*` órfã | tag |
| RF-EXT-01/02/03/05 | `qos_gestao`, agente `qos_*` | `test_qos`, `test_agente_rede.QosAgenteTestes` | **T-EXT-01 / T-EXT-02** | `tc -s`, reversão automática | tag |
| RF-EXT-04 | `tools/qos_medidor.py` | `test_qos_medidor` | **T-EXT-01** | `fila_unica-*.json`, `classes-*.json`, tabela | tag |
| RF-SEG-01 | `permissoes.exige` | `test_acesso`, `test_lab`, `test_qos`, `test_dns`, `test_dhcp` (leitor e perfis) | **T-SEG** | 403 + evento de auditoria | tag |
| RF-AUD-01 | `auditoria`, `EventoAuditoria` | `test_auditoria` | **T-AUD** | trilha após sair e entrar | tag |
| RF-TAR-01 | `tarefas`, restrições do banco | `test_tarefas` | T-VDI-02 | — | tag |
| RNF-06 | scripts, migrações | `test_convidado` (sintaxe) | **T-DEP** | implantação em clone limpo | tag |

## 5.4 Plano de testes manuais (nível C) — com campos de resultado

Cada teste: **preparação → passos → esperado → obtido → evidência**. "Obtido" fica em branco até a execução real (preencher na própria evidência).
Comandos completos e a máquina de cada um estão no `docs/guia-execucao.md` (seção indicada).

| ID | Requisito | Preparação | Passos | Resultado esperado | Obtido | Evidência | Guia |
|---|---|---|---|---|---|---|---|
| **T-BASE** | RF-BASE-* | Console atualizado | Rodar `tools/verificar_console.py` (HTTP, FTP, e-mail, SSH) | Funcionalidades anteriores preservadas, 0 falhas | APROVADO: 0 falhas na rodada final (a 1ª teve 1 falha por o verificador esperar 5 serviços e o console ter 7; corrigido). Ver `evidencias/T-BASE.md`. | `evidencias/T-BASE_*.txt` | §12 |
| **T-DNS-01** | RF-DNS-01/02 | DNS inicializado | Criar `teste.empresa.test A 192.168.100.77` na página DNS; no Ubuntu: `dig +short @192.168.100.10 teste.empresa.test` | Resposta `192.168.100.77`; versão nova *atual*; auditoria `dns · criar · sucesso` | APROVADO em 06/12/2026 (`T-DNS-01_*.txt`). | `T-DNS-01_*.txt` + print da versão | §2 |
| **T-DNS-02** | RF-DNS-03/04/05 | idem | (a) consultar `inexistente.empresa.test`; (b) tentar criar IP `10.0.0.5`; (c) restaurar a versão anterior | (a) `NXDOMAIN`; (b) recusado e zona intacta; (c) registro some e o `dig` confirma | APROVADO em 06/12/2026 (`T-DNS-02a_*.txt`, `T-DNS-02c_*.txt`). | `T-DNS-02_*.txt` | §2 |
| **T-DHCP-01** | RF-DHCP-03/04/06 | Kea instalado e inicializado; Ubuntu migrado | No Ubuntu: `nmcli -f DHCP4 device show …`, `ip -4 addr`, `resolvectl status`; na página DHCP: concessões | Endereço, máscara e DNS previstos; `dhcp_server_identifier` = 192.168.100.10; concessão visível | APROVADO em 06/12/2026 (`T-DHCP-01_*.txt`, `T-DHCP-01b_*.txt`). | `T-DHCP-01_*.txt` | §3 |
| **T-DHCP-02** | RF-DHCP-02/05 | idem | Criar reserva para um MAC fictício; renovar no Ubuntu (`nmcli device reapply`); tentar reserva com **IP/MAC repetido**; restaurar versão | Reserva observada; conflito recusado; serviço continua `active` | APROVADO em 06/12/2026 (`T-DHCP-02_*.txt`). | `T-DHCP-02_*.txt` | §3 |
| **T-VDI-01** | RF-VDI-01/02/07 | Agente do host e base prontos; catálogo criado | Criar ambiente **leve** pela página; acompanhar a tarefa; no Ubuntu abrir RDP; no desktop: `hostname`, `nproc`, `free -m` | Instância com UUID e dono; 1 vCPU/1 GiB; `hostname` = `lab-<código>` (≠ `cliente`); indicadores com fonte | APROVADO em 08/12/2026: ambiente leve criado e acessado (`img/T-VDI-01_captura-*.png`). | `T-VDI-01_*.txt` + prints com contexto | §8 |
| **T-VDI-02** | RF-VDI-03 | 1 instância já criada | Repetir a solicitação com a **mesma chave**; solicitar uma 2ª do mesmo usuário; solicitar com capacidade esgotada | Mesma instância; recusa `cota`; recusa `capacidade`; **nenhuma VM duplicada** (`VBoxManage list vms`) | APROVADO: verificador com 0 falhas e auditoria das solicitações. Ver `evidencias/T-VDI-02-04.md`. | `T-VDI-02_*.txt` | §8 |
| **T-VDI-03** | RF-VDI-06/08 | — | Matar o agente do Windows durante a criação; religar; **Reconciliar** a tarefa | Estado reconciliado; sem `LAB-*` órfã; auditoria preservada | PARCIAL: estado e auditoria reconciliados, mas a VM órfã precisou ser removida à mão e o console avisou remoção que não ocorreu. Ver `evidencias/T-VDI-03.md`. | `T-VDI-03_*.txt` | §9 |
| **T-VDI-04** | RF-VDI-04/05 | 2 usuários (`operador1`, outro) | O 2º tenta ver/operar/pedir a senha da instância do 1º; o dono desliga e exclui | Acesso negado e auditado; exclusão preserva `BASE-LINUX-v1` e as VMs anteriores | APROVADO: acesso do outro usuário negado e auditado; ciclo do dono concluído. Ver `evidencias/T-VDI-02-04.md`. | `T-VDI-04_*.txt` | §8 |
| **T-EXT-01** | RF-EXT-01/04 | Medidor no Debian e no Ubuntu | Aplicar fila única → medir ×3; aplicar classes → medir ×3; comparar | Tabela comparativa com números **medidos**; `tc -s` coerente | APROVADO: mediana do interativo 73,91 ms (fila única) contra 0,27 ms (classes); volume 19,11 contra 17,2 Mbit/s. Ver `evidencias/T-EXT-01.md`. | `fila_unica-*.json` `classes-*.json` | §10 |
| **T-EXT-02** | RF-EXT-02/05 | idem | Soma de garantias > enlace (recusa); aplicar sem confirmar (reversão automática); reaplicar e confirmar | Recusa; reversão sem intervenção; reteste ok | APROVADO: recusa de 30000 kbit/s, reversão automática em 60 s, reaplicada e reteste medido. Ver `evidencias/T-EXT-02.md`. | `T-EXT-02_*.txt` | §10 |
| **T-SEG** | RF-SEG-01 | `leitor1` | Leitor tenta criar registro DNS, aplicar QoS, criar ambiente; operador tenta QoS | Backend recusa (403), registra a tentativa, sem expor segredo | APROVADO: ações recusadas (403/401) e registradas. Ver `evidencias/T-SEG.md`. | `T-SEG_*.txt` | §11 |
| **T-AUD** | RF-AUD-01 | — | Executar uma operação, sair, entrar e abrir a Auditoria | Trilha consultável e ligada ao resultado e à correlação | APROVADO com ressalvas (campos de detalhe e horário imprecisos). Ver `evidencias/T-AUD.md`. | `T-AUD_*.txt` | §11 |
| **T-DEP** | RNF-06 | clone limpo do repositório | Seguir `docs/06-operacao.md` §1 em diretório isolado | Dependências, migrações, testes e saúde reproduzidos | APROVADO: clone limpo na versão `ef61840` (tag `entrega-final-n2`): migrações até 0007, `manage check` limpo, 301 testes OK em 500 s. | `T-DEP_*.txt` | §13 |

## 5.5 Resultados do nível A (suíte automática)

Saída real do comando, guardada em `evidencias/suite-automatica-clone-limpo.txt` (clone limpo, versão `0a8d4e4`; migrações até 0007 e `manage check` limpos):

```
Ran 301 tests in 508.202s — OK     (comando: CONSOLE_SECRET_KEY=x python manage.py test painel)
```

Total atual: **301** testes (a 1ª versão deste documento contava 296; a saída completa está em `evidencias/suite-automatica-clone-limpo.txt`). No Debian a suíte é repetida com
`runuser -u console -- /opt/console/app/bin/manage test painel` (guia, seção 1) e o número obtido lá vai para `evidencias/`.

## 5.6 Reprodução em diretório limpo e o que continua manual

| Verificado automaticamente (cópia isolada do ambiente de desenvolvimento) | Continua **manual** |
|---|---|
| Migrações aplicam do zero; `manage check` e `makemigrations --check` limpos | Instalação de BIND9, Kea, `tc` e VirtualBox reais e seus efeitos |
| Suíte A completa em banco temporário | Preparar `BASE-LINUX-v1` (instalar Xfce/xrdp), criar a placa host-only |
| Agentes reais (root e do host) iniciando, autenticando e recusando entradas inválidas | RDP até o desktop e leitura de `hostname`/`nproc`/`free` |
| Scripts de primeiro boot, segredo e rede com comandos simulados | Experimento de QoS e os números do relatório |

## 5.7 Limites declarados

- **Sessões efetivamente testadas no laboratório:** a documentação do enunciado exige informar quantas; registrar aqui o número **real** após o T-VDI (esperado: 1 a 2 simultâneas, limite do host de 9,8 GiB).
- Um único host não comprova alta disponibilidade nem capacidade para uma turma.
- O tempo de criação de uma instância (clone de disco + boot + xrdp) depende do disco do notebook; o prazo de prontidão é 420 s e o tempo medido fica em `InstanciaLab.tempo_prontidao_s`.
