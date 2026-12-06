# 3. Arquitetura, dados, API, permissões, auditoria e recuperação

## 3.1 Componentes e responsabilidades

```mermaid
flowchart TB
  NAV["Navegador (Ubuntu)"] -->|HTTPS 8443| FE
  subgraph DEBIAN["Debian-Servidor"]
    subgraph APP["Console Django (usuário 'console', sem shell)"]
      FE["Frontend: templates + console.js/css + Chart.js local"]
      BE["Backend: views.py (rotas, API JSON)<br/>permissoes.py (autorização)<br/>auditoria.py"]
      MOD["Domínio: dns_gestao · dhcp_gestao · qos_gestao · lab_gestao<br/>tarefas.py · operacao_servicos.py"]
      INT["Adaptadores: integracao/ (agente, dns, ftp, email, ssh, servicos, labagente)"]
      DB[("SQLite<br/>/var/lib/console/db.sqlite3")]
      FE --> BE --> MOD --> INT
      MOD --> DB
      BE --> DB
    end
    AGR["console-agente (root, stdlib)<br/>socket Unix · SO_PEERCRED · allowlist"]
    SVC["BIND9 · Kea · tc · systemd · arquivos de configuração"]
    INT -->|socket| AGR --> SVC
  end
  INT -->|"HTTP assinado HMAC<br/>host-only"| HA
  subgraph WIN["Windows"]
    HA["lab_agent.py<br/>(executor do VBoxManage)"] --> VBX["VirtualBox"]
  end
```

| Camada | Código | Responsabilidade | Não faz |
|---|---|---|---|
| Frontend | `painel/templates`, `static/console.*` | Exibir estado, formulários, confirmações, acompanhar tarefas (polling) | Nenhuma decisão de segurança |
| Backend/API | `views.py`, `urls.py`, `permissoes.py` | Autenticar, autorizar, validar, auditar, responder JSON | Executar comandos do sistema |
| Domínio | `*_gestao.py`, `tarefas.py` | Regras (validação, versões, cotas, capacidade, estados), tarefas persistentes | Falar com o SO diretamente |
| Adaptadores | `integracao/*.py` | Único ponto de saída: socket do agente, HTTP assinado do host, FTP/SMTP/IMAP | Guardar estado |
| Executor root | `agente/console_agente.py` | Operações privilegiadas fechadas: serviços, DNS, DHCP, QoS | Aceitar comando livre |
| Executor do host | `lab-host/lab_agent.py` | Único que chama `VBoxManage` | Aceitar nome de VM fora do padrão ou VM sem a marca do projeto |
| Persistência | SQLite | Usuários, auditoria, tarefas, versões, catálogo, instâncias | Guardar senha de VM ou segredo de agente |

**Por que o frontend, o backend e a comunicação remota são separados mesmo na mesma VM:** o navegador só fala HTTPS com o backend; o backend só
fala com os agentes por canais autenticados e fechados; o agente é o único com privilégio. (Ver ADR-001.)

## 3.2 Implantação

| Artefato | Onde | Dono / modo | Observação |
|---|---|---|---|
| Código | `/opt/console/app` | `administrador` | `git` aqui; atualização por pacote ou `git pull` |
| venv | `/opt/console/venv` | `administrador` | `pip install -r requirements.txt` |
| Banco | `/var/lib/console/db.sqlite3` | `console` | **backup antes de migrar** |
| Ambiente | `/etc/console/console.env` | `root:console` 0640 | inclui `CONSOLE_LAB_SEGREDO`; **nunca** no repositório |
| TLS | `/etc/console/tls/console.{crt,key}` | `root:console` | autoassinado, CN `console.empresa.test` |
| Unidades | `console.service`, `console-agente.service` | root | agente reinicia no `instalar-agente.sh` |
| Agente do host | `%USERPROFILE%\LabAgente\` | usuário Windows que **possui as VMs** | tarefa agendada `N2-Lab-Agente` no logon |

## 3.3 Modelo de dados

```mermaid
erDiagram
  USER ||--o{ CONTA_AUTORIZADA : "pode abrir"
  USER ||--o{ EVENTO_AUDITORIA : "gera (por nome)"
  TAREFA ||--o{ EVENTO_AUDITORIA : "correlação"
  DNS_VERSAO }o--|| TAREFA : "aplicada por"
  DHCP_VERSAO }o--|| TAREFA : "aplicada por"
  QOS_VERSAO }o--|| TAREFA : "aplicada por"
  IMAGEM_LAB ||--o{ INSTANCIA_LAB : "origem"
  PERFIL_LAB ||--o{ INSTANCIA_LAB : "tamanho"
  INSTANCIA_LAB ||--o{ TRANSICAO_LAB : "histórico"
  INSTANCIA_LAB }o--o| TAREFA : "última tarefa"
  LAB_CAPACIDADE ||--|| INSTANCIA_LAB : "trava de admissão (linha 1)"
```

| Entidade | Natureza do dado | Campos principais | Retenção |
|---|---|---|---|
| `EventoAuditoria` | **aplicação** | instante, usuário, perfil, recurso, ação, resultado, correlação, IP, detalhe, diferença | **append-only** (update/delete levantam erro no modelo); sem expurgo automático |
| `Tarefa` | aplicação | tipo, recurso, estado (solicitada/em execução/concluída/falha/resultado desconhecido), exclusivo, chave de idempotência, correlação, parâmetros (rasos, sanitizados) | mantida; parâmetros sanitizados até profundidade 3 |
| `DnsVersao` `DhcpVersao` `QosVersao` | **configuração do servidor, versionada** | versão, estado (aplicando/atual/anterior/recusada/revertida/incerta; QoS também *pendente*), conteúdo (registros/config), diff, autor | todas; **uma só `atual`** por serviço (restrição parcial no banco) |
| `ImagemLab` `PerfilLab` | aplicação (catálogo) | nome, versão, VM-base, checksum SHA-256, disco estimado / vCPU, memória | permanente |
| `InstanciaLab` | aplicação | código, dono, imagem, perfil, estado, nome da VM, UUID, MAC, IP, reservas, `operacao_id`, tempos | mantida (estado *excluída* preserva a história); **sem senha** |
| `TransicaoLab` | aplicação | de → para, instante, usuário, tarefa | mantida |
| `LabCapacidade` | aplicação | linha única usada como **trava** de admissão | permanente |
| Concessões DHCP | **dado do servidor, não do banco** | lidas de `/var/lib/kea/kea-leases4.csv` (a última linha por IP vale) | controladas pelo Kea (LFC) |
| Zona DNS / config Kea / política `tc` | **configuração do servidor** | arquivos gerados pelo agente a partir da versão *atual* | o banco guarda o histórico; o servidor guarda o vigente |

Migrações em `painel/migrations/` (a última deste incremento é `0007_dns_dhcp_qos_lab`). Reversão de versão: ver `06-operacao.md` §6.

## 3.4 Contrato da API (JSON sobre HTTPS)

Autenticação: **sessão Django** (cookie) + **CSRF** em todo POST. Sem sessão → `401 {"erro":"sessao_expirada"}`; sem permissão → `403` auditado.
Respostas de erro: `{"erro": <código>, "mensagem": <texto para o usuário>}` — nunca expõem pilha, caminho ou segredo.

| Código | Quando |
|---|---|
| 200 | consulta ok **ou** repetição idempotente (mesma chave) devolvendo o resultado anterior |
| 202 | tarefa aceita e em andamento (acompanhar por `/api/tarefas/<id>/`) |
| 400 | entrada inválida (`entrada_invalida`, `idem_invalido`, `versao_invalida`) |
| 401 | sessão ausente ou expirada |
| 403 | falta de permissão (`negado`) ou recurso de outro usuário (`acesso_negado`) |
| 404 | recurso inexistente (`nao_encontrado_lab`) |
| 409 | conflito: `cota`, `capacidade`, `estado_invalido_lab`, `conflito` de DNS/DHCP, recurso exclusivo ocupado |
| 429 | muitas tentativas de entrada na página de login (bloqueio temporário) |
| 502 | agente indisponível (`agente_indisponivel`, `lab_agente_indisponivel`) ou falha conhecida do adaptador |
| 504 | agente não respondeu a tempo → tarefa **`resultado_desconhecido`** (reconciliar) |

| Rota | Método | Perfil | Efeito |
|---|---|---|---|
| `/api/dns/` · `/api/dns/consultar/` | GET / POST | todos | estado, registros, versões; consulta de teste ao servidor |
| `/api/dns/registros/` · `…/<id>/` · `…/<id>/remover/` · `/api/dns/restaurar/` | POST | admin, operador | criar, alterar, remover, restaurar versão |
| `/api/dhcp/` | GET | todos | parâmetros, reservas, concessões reais, estado do Kea |
| `/api/dhcp/reservas/…` · `/api/dhcp/parametros/` · `/api/dhcp/restaurar/` | POST | admin, operador | CRUD de reservas, parâmetros, restauração |
| `/api/lab/` · `/api/lab/indicadores/` | GET | todos autenticados | catálogo, **minhas** instâncias (admin: todas; leitor: nenhuma), capacidade; indicadores com fonte |
| `/api/lab/instancias/` | POST | admin, operador | **criar** (`imagem`, `perfil`, `idem`): 202 nova · 200 repetida · 409 cota/capacidade |
| `/api/lab/instancias/<codigo>/{iniciar,desligar,excluir}/` | POST | dono (ou admin) | ciclo de vida; `forcar` opcional |
| `/api/lab/instancias/<codigo>/conexao/` | POST | **somente o dono** | usuário e senha derivados; `Cache-Control: no-store`; auditado |
| `/api/qos/` | GET | todos | estado real do `tc`, versões, janela pendente |
| `/api/qos/{aplicar,confirmar,remover,restaurar}/` | POST | **administrador** | operações com confirmação e reversão automática |
| `/api/tarefas/` · `/<id>/` | GET | autenticados | acompanhar |
| `/api/tarefas/<id>/reconciliar/` | POST | admin, operador (`operar_servico`) | consulta o estado real e conclui ou limpa |
| `/api/auditoria/` | GET | admin, operador | eventos filtrados, paginados |
| `/api/servicos/<chave>/<acao>/` | POST | admin, operador | iniciar/parar/reiniciar/recarregar serviço |

**Repetição de solicitações:** toda operação que cria algo exige **chave de idempotência** (`^[A-Za-z0-9_-]{8,64}$`). Repetir a mesma chave devolve a
mesma tarefa/instância (`200`), nunca uma segunda. No banco, `UniqueConstraint(dono, operacao_id)` e `UniqueConstraint(chave)` impedem a duplicata mesmo sob concorrência.

**Timeout:** adaptadores usam `timeout` de consulta curto e `timeout_acao` longo para ações; estouro numa ação que muda estado vira
`ResultadoDesconhecido` (tarefa `resultado_desconhecido`) — **nunca** "falha" simples, porque a ação pode ter ocorrido.

### Contrato do agente do host (`lab_agent.py`, HTTP assinado)

| Operação | Método e caminho | Pré-condição validada pelo agente | Efeito |
|---|---|---|---|
| estado / inventário / métricas | GET `/v1/estado` `/v1/inventario` `/v1/metricas` | — | versão, RAM/CPU/disco do **computador físico** e das VMs `LAB-*` |
| consultar / buscar | POST `/v1/vm/consultar` `/v1/vm/buscar` | nome no padrão | estado de uma VM / procura por `operacao_id` |
| clonar | POST `/v1/vm/clonar` | base autorizada, **desligada**; nome livre; `operacao_id` | `clonevm --register` + marcas `lab/projeto`, `lab/operacao`, `lab/dono`, `lab/base`; repetição da mesma operação → `repetida: true` |
| configurar | POST `/v1/vm/configurar` | VM do projeto, **desligada**; vCPU/RAM ≤ limites; MAC unicast; rede autorizada | `modifyvm` (grafia detectada) + identidade DMI (BIOS e EFI) |
| iniciar / desligar | POST `/v1/vm/iniciar` `/v1/vm/desligar` | VM do projeto; estado compatível | `startvm --type headless` / `acpipowerbutton` (ou `poweroff` com `forcar`) |
| limpar identidade | POST `/v1/vm/limpar-identidade` | VM do projeto | remove a credencial inicial da VM |
| excluir | POST `/v1/vm/excluir` | **UUID e proprietário conferem**; marca do projeto; desligada (ou `forcar`) | `unregistervm --delete` |
| checksum | POST `/v1/imagem/checksum` | base na lista autorizada | SHA-256 do disco |

Cabeçalhos: `X-Lab-Ts` (±60 s), `X-Lab-Nonce` (16–64 hex, **uso único**), `X-Lab-Assinatura` = `HMAC-SHA256(segredo, ts \n nonce \n método \n caminho \n SHA256(corpo))`.
Erros: `401 nao_autenticado | pedido_expirado | repeticao`, `403 origem_negada | protegida | base_desconhecida | rede_desconhecida`, `404 operacao_desconhecida`,
`400 entrada_invalida | json_invalido`, `409 ja_existe | base_em_uso | vm_ligada | estado_invalido`, `413`, `502 vbox_erro` (falha **definitiva**), `504 timeout` e `500 erro_interno` (**resultado desconhecido**).

## 3.5 Matriz de permissões

| Ação | administrador | operador | leitor | Observação |
|---|:--:|:--:|:--:|---|
| Consultar visão geral, serviços, logs, DNS, DHCP, QoS, tarefas | ✔ | ✔ | ✔ | |
| Consultar a auditoria | ✔ | ✔ | ✘ | o leitor só vê o estado, não a trilha |
| Operar serviço (iniciar/parar/reiniciar) | ✔ | ✔ | ✘ | confirmação nomeia servidor, serviço e consequência |
| Enviar arquivo (FTP) / e-mail | ✔ | ✔ | ✘ | e-mail só em contas atribuídas (admin: todas) |
| Alterar hostname | ✔ | ✘ | ✘ | |
| Alterar configuração do console | ✔ | ✘ | ✘ | |
| Gerir DNS / DHCP | ✔ | ✔ | ✘ | |
| Gerir QoS | ✔ | ✘ | ✘ | altera o tráfego de todos |
| Usar laboratório (criar/operar **as próprias** instâncias) | ✔ | ✔ | ✘ | admin tem cota maior (2) |
| Ver/operar instância de **outro** usuário | ✔ (operar) | ✘ | ✘ | **ninguém** vê a senha de outro, nem o admin |
| Gerir usuários | ✔ | ✘ | ✘ | |

A matriz é aplicada no **backend** (`@exige(...)` em cada rota; recusa → 403 + auditoria). Esconder botão na interface não é controle.

## 3.6 Auditoria

- **Modelo append-only** (`EventoAuditoria.save`/`delete` falham depois da criação) e **sem tela de edição**.
- Cada requisição que muda estado grava **usuário, perfil, recurso, ação, resultado (sucesso/falha/negado), IP, correlação e diferença**.
- O **ID de correlação** liga o clique à tarefa, às chamadas ao agente e às linhas de log do agente root.
- Negações por permissão e tentativas de acesso a recurso alheio **também** são registradas (T-SEG, T-VDI-04).
- Segredos nunca entram na trilha: a revelação de conexão registra *quem revelou o quê e quando*, não a senha.

## 3.7 Segredos

| Segredo | Onde vive | Como é protegido |
|---|---|---|
| `SECRET_KEY` do Django | `/etc/console/console.env` | arquivo 0640 `root:console`; fora do repositório |
| Segredo HMAC console↔agente do host | `console.env` (Debian) e `segredo.txt` (Windows) | gerado no Windows (32 bytes aleatórios), copiado por `scp`, **nunca digitado nem impresso**, ACL só do usuário |
| Senha de cada instância | **não é armazenada** | derivada: `base32(HMAC-SHA256(SECRET_KEY, "lab-senha|código|dono"))[:14]`; só o dono a vê, com `no-store` e auditoria |
| Credencial inicial dentro da VM | DMI da VM durante o boot | **removida** assim que o desktop responde; o convidado a valida e não a registra em log |
| Chave SSH da conta técnica | `/etc/console/ssh/` | fora do repositório; `known_hosts` fixado |
| Senhas de usuários do console | banco | PBKDF2 (Django) |

## 3.8 Recuperação e falhas

| Falha | Detecção | Recuperação |
|---|---|---|
| Console parado | — | agente root e `systemctl` (console da VM como contingência documentada) |
| Agente root indisponível | consulta de estado do agente | painel mostra indisponibilidade e restabelecimento; `systemctl restart console-agente` |
| Agente do host indisponível | falha de conexão (nada foi executado) | recusa **sem** criar registro; página mostra "indisponível"; volta sozinha |
| Timeout numa ação | `ResultadoDesconhecido` | tarefa **resultado desconhecido** → **Reconciliar** consulta o estado real (`buscar` por `operacao_id`) e conclui ou limpa |
| Reinício do console no meio de uma tarefa | `reconciliar_na_partida()` (em `wsgi.py`) | tarefas ativas viram *resultado desconhecido*/reconciliadas; instâncias órfãs são marcadas |
| VM criada mas desktop não responde | prazo de prontidão (420 s) | remove **só** a VM da operação, devolve a reserva, estado *falha* |
| VM removida/desligada por fora | `sincronizar` | estado do console passa a refletir o host |
| Política de QoS não confirmada | temporizador **no agente** | reverte sozinho à política anterior |
| Configuração DNS/DHCP recusada pelo servidor | `named-checkzone` / `kea-dhcp4 -t` / conferência pós-aplicação | a versão em vigor continua; a nova fica *recusada* ou *revertida* |
