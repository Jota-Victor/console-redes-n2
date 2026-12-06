# 1. Visão, requisitos e casos de uso

## 1.1 Problema, público e objetivo

Uma empresa (no cenário, o **Campus Acopiara do IFCE**) mantém serviços de arquivos, correio, acesso remoto e agora nomes, endereços e
laboratórios de desktops, mas depende de comandos manuais e do conhecimento de poucas pessoas. O **Console N2** é uma aplicação web
que permite a usuários autorizados **operar** esses serviços, **acompanhar a saúde**, **consultar evidências** e **rastrear alterações**,
reduzindo erro de operação e tornando cada ação reproduzível e auditável.

- **Público:** administradores e operadores de TI do campus (escrita) e leitores/suporte (consulta).
- **Objetivo da N2:** acrescentar à base da N1 quatro incrementos — DNS, DHCP, laboratório virtual sob demanda e um serviço exclusivo
  (QoS) — com documentação de engenharia, rastreabilidade e repositório remoto.

## 1.2 Escopo

| Situação | Item |
|---|---|
| **Preservado da N1/parte 1** | Login e sessão, visão geral com métricas, abas HTTP/Apache, FTP (upload/listagem/download com SHA-256), e-mail (SMTP/Postfix e IMAP/Dovecot, cópia em Enviados), SSH (hostname trocar/restaurar), logs, usuários e perfis, auditoria, agente de controle independente do SSH |
| **Acrescentado na N2** | DNS (BIND9) · DHCP (Kea) · Laboratório virtual (VirtualBox + agente no host Windows) · QoS (tc/HTB) · tarefas persistentes com reconciliação · auditoria ampliada |
| **Fora do escopo (limites assumidos)** | Alta disponibilidade, vários hosts de virtualização, capacidade para uma turma inteira, QoS das sessões do laboratório, IPv6, DNSSEC próprio, DHCP com failover |

**Restrições:** ambiente de laboratório (1 notebook Windows 11 com 9,8 GiB de RAM e VirtualBox 7.2.8; Debian 13 e Ubuntu 26.04 LTS em VMs);
sem Internet no Ubuntu-Cliente; console acessado pela rede interna `lab`; sem segredos no repositório.

## 1.3 Requisitos funcionais

Legenda de **situação**: **A** = implementado e coberto por teste automatizado (com simuladores no ambiente de desenvolvimento);
**M** = depende de validação **manual** no ambiente real (ver `05-testes-rastreabilidade.md`); **E** = extensão não feita.
Prioridade: **Alta** (exigido pelo enunciado) · **Média** · **Baixa**.

### Base (preservada)

| ID | Requisito | Prioridade | Critério de aceitação | Situação |
|---|---|---|---|---|
| RF-BASE-01 | Entrar, manter sessão e sair; sessão expirada volta ao login sem executar a ação pendente | Alta | Mensagem sem detalhe interno; bloqueio após tentativas; ação pendente não executa | A + M |
| RF-BASE-02 | Visão geral e estado por serviço (ativo/inativo/falha/desconhecido) | Alta | Falta de comunicação ≠ serviço parado | A + M |
| RF-BASE-03 | HTTP: estado do Apache, resposta HTTP e arquivos publicados | Alta | Teste HTTP real devolve código e tempo | M |
| RF-BASE-04 | FTP: upload, listagem e download pelo backend com integridade | Alta | SHA-256 do arquivo no servidor = enviado | M |
| RF-BASE-05 | E-mail: SMTP/IMAP distintos, cópia em Enviados | Alta | Mensagem enviada, recebida e relida após nova sessão | M |
| RF-BASE-06 | SSH: identificar, trocar e restaurar hostname | Alta | Hostname muda e volta, auditado | M |
| RF-BASE-07 | Logs com filtro e paginação | Média | Limite de linhas; sem segredo em log | A + M |
| RF-BASE-08 | Agente de controle independente do SSH | Alta | Parar/iniciar serviço pelo painel mesmo sem SSH | A + M |

### DNS

| ID | Requisito | Prioridade | Critério de aceitação | Situação |
|---|---|---|---|---|
| RF-DNS-01 | Criar registro (A, CNAME, MX, PTR…) pelo painel | Alta | Ubuntu resolve o nome criado; evento de auditoria | A + M |
| RF-DNS-02 | Alterar e remover registro | Alta | Nova resposta no servidor; versão registrada | A + M |
| RF-DNS-03 | Rejeitar entrada inválida (nome, IP fora da rede, CNAME em conflito, limites) | Alta | Erro claro; zona do servidor inalterada | A |
| RF-DNS-04 | Nome inexistente responde NXDOMAIN | Alta | `dig` mostra NXDOMAIN | M |
| RF-DNS-05 | Versionar a zona e restaurar uma versão válida | Alta | Restauração conferida por consulta; auditoria | A + M |
| RF-DNS-06 | Validar com `named-checkzone`, aplicar e **conferir no servidor**; reverter se a conferência falhar | Alta | Resposta corresponde à versão aplicada | A + M |

### DHCP

| ID | Requisito | Prioridade | Critério de aceitação | Situação |
|---|---|---|---|---|
| RF-DHCP-01 | Definir sub-rede, faixa dinâmica, validade e servidor DNS entregue; excluir endereços de infraestrutura da faixa | Alta | Validação recusa faixa que cobre o IP do servidor | A |
| RF-DHCP-02 | Reservas por MAC (criar, alterar, remover) com recusa de conflito de MAC/IP/faixa | Alta | Conflito recusado; serviço continua operacional | A + M |
| RF-DHCP-03 | Mostrar concessões **reais** do servidor, rotuladas como reserva ou dinâmica, ativa ou expirada | Alta | Lista coincide com `kea-leases4.csv` | A + M |
| RF-DHCP-04 | Cliente recebe endereço, máscara e DNS do servidor correto; registrar **qual servidor respondeu** | Alta | Evidência do Ubuntu (gerenciador de rede + concessão) | M |
| RF-DHCP-05 | Versionar e restaurar a configuração; validar com `kea-dhcp4 -t` antes de aplicar | Alta | Configuração recusada não substitui a ativa | A + M |
| RF-DHCP-06 | Migrar o Ubuntu para DHCP **sem mudar o IP** (reserva) e reverter | Alta | Ubuntu continua em 192.168.100.20 por reserva | M |

### Laboratório virtual

| ID | Requisito | Prioridade | Critério de aceitação | Situação |
|---|---|---|---|---|
| RF-VDI-01 | Catálogo: imagem-base versionada (com checksum) e perfis autorizados | Alta | Perfis leve (1 vCPU/1 GiB) e padrão (2 vCPU/2 GiB) | A |
| RF-VDI-02 | Solicitar perfil → clonar a base, **configurar identidade/rede**, iniciar e **esperar o desktop responder** | Alta | Instância com UUID e proprietário próprios; CPU/RAM do perfil; hostname da instância; só fica "disponível" com RDP respondendo | A (simulado) + M |
| RF-VDI-03 | **Cota por usuário, capacidade do host e idempotência**: repetir a solicitação não duplica; excedente é recusado sem reserva concorrente | Alta | Uma única VM por chave de idempotência; recusa com motivo | A |
| RF-VDI-04 | Isolamento: outro usuário não vê, não opera e não obtém a senha da instância | Alta | `403 acesso_negado` auditado; nem o administrador vê a senha de outro | A + M |
| RF-VDI-05 | Ciclo de vida: iniciar, desligar (ACPI **confirmado**, com forçar) e excluir (confere UUID e proprietário; nunca toca na base) | Alta | Estado real do hipervisor confere com o do console | A + M |
| RF-VDI-06 | Tarefas persistentes; timeout do agente vira "resultado desconhecido" e é **reconciliado** sem duplicar nem deixar sobra | Alta | Estado reconciliado; recurso parcial tratado; auditoria preservada | A + M |
| RF-VDI-07 | Indicadores de CPU/memória **com fonte e intervalo**, separando atribuído × medido e host físico × Debian | Alta | Texto da fonte exibido | A + M |
| RF-VDI-08 | Falha em qualquer etapa limpa a VM parcial da própria operação e devolve a reserva | Alta | Nenhuma VM `LAB-*` sobra; cota liberada | A |
| RF-VDI-09 | Sincronizar com o host (VM removida ou desligada por fora) | Média | Console mostra a divergência | A |
| RF-VDI-10 | QoS das sessões do laboratório | Baixa | — | **E** (extensão não feita) |

### Serviço exclusivo (QoS)

| ID | Requisito | Prioridade | Critério de aceitação | Situação |
|---|---|---|---|---|
| RF-EXT-01 | Aplicar política de classes (garantia, teto, prioridade) ou fila única, e consultar o estado real do `tc` | Alta | Contadores por classe vêm do kernel | A + M |
| RF-EXT-02 | Janela de confirmação com **reversão automática pelo agente** | Alta | Sem confirmar, a política anterior volta sozinha | A + M |
| RF-EXT-03 | Versionar, comparar e restaurar políticas | Média | Uma única versão atual; diferença visível | A |
| RF-EXT-04 | Medir latência, perda e vazão sob carga, com e sem política, e comparar | Alta | Tabela do `qos_medidor.py comparar` com 3 repetições | A (a ferramenta) + M (resultado) |
| RF-EXT-05 | SSH e console sempre protegidos na classe prioritária | Alta | Filtros 22/8443 presentes mesmo se o pedido os omitir | A |

### Transversais

| ID | Requisito | Prioridade | Critério de aceitação | Situação |
|---|---|---|---|---|
| RF-SEG-01 | Autorização no backend por perfil (administrador/operador/leitor): leitor não escreve; usuário não acessa recurso alheio | Alta | Backend recusa, registra a tentativa e não expõe segredo | A + M |
| RF-AUD-01 | Auditoria append-only, com correlação, consultável após sair e entrar | Alta | Evento ligado ao resultado; sem UPDATE/DELETE | A + M |
| RF-TAR-01 | Tarefas com estados solicitada, em execução, concluída, falha e resultado desconhecido; recurso exclusivo imposto pelo banco | Alta | Duas operações no mesmo recurso não rodam juntas | A |

## 1.4 Requisitos não funcionais

| ID | Requisito | Como é atendido | Situação |
|---|---|---|---|
| RNF-01 | Segredos fora do código e do repositório | `/etc/console/console.env` (0640 root:console), `segredo.txt` do agente (ACL só do usuário), senha das VMs **derivada** (HMAC) e nunca gravada; `.gitignore` e varredura antes do commit | A + M |
| RNF-02 | Canais autenticados e mínimos | Agente root: socket Unix + `SO_PEERCRED` + lista fechada de operações. Agente do host: HTTP **assinado por HMAC** (timestamp + nonce + SHA-256 do corpo), origem única, escuta só no IP host-only, sem shell | A |
| RNF-03 | Idempotência e repetição segura | Chave de idempotência (`^[A-Za-z0-9_-]{8,64}$`); repetir devolve a mesma tarefa/instância | A |
| RNF-04 | Distinguir erro confirmado de resultado desconhecido | Exceção própria (`ResultadoDesconhecido`) e estado de tarefa dedicado | A |
| RNF-05 | Limites | Corpo do agente ≤ 16 KiB; uploads, logs e concorrência limitados; no máximo 2 instâncias e 1 por usuário | A |
| RNF-06 | Reprodutibilidade | Migrações versionadas, scripts de instalação, `requirements.txt` com versões, guia por seções | A + M |
| RNF-07 | Acessibilidade e clareza | Estados por texto além da cor; foco por teclado; confirmação nomeando servidor, serviço e consequência | M |
| RNF-08 | Observabilidade | Log do agente (op, alvo, resultado, ms), log do agente do host, auditoria, correlação por ID | A |

## 1.5 Casos de uso

Formato: **ator · precondições · fluxo principal · alternativa de falha · resultado esperado.**

### UC-DNS — Criar registro DNS
- **Ator:** administrador ou operador. **Pré:** sessão válida, BIND ativo, zona inicial aplicada (`dns_inicializar`).
- **Fluxo:** abre **DNS** → *Novo registro* (`teste.empresa.test A 192.168.100.77`) → confirma → o console valida, gera a zona, o agente roda
  `named-checkzone`, troca o arquivo, recarrega e **consulta o servidor** → versão vira *atual*.
- **Falha:** nome inválido, IP fora de `192.168.100.0/24` ou CNAME em conflito → recusado antes do agente; erro do `named-checkzone` →
  zona anterior mantida e versão marcada *recusada*; timeout do agente → tarefa *resultado desconhecido* a reconciliar.
- **Resultado:** do Ubuntu, `dig @192.168.100.10 teste.empresa.test` responde o IP; evento de auditoria com correlação.

### UC-DHCP — Reserva e concessão
- **Ator:** administrador/operador. **Pré:** Kea instalado e inicializado; Ubuntu usando DHCP.
- **Fluxo:** *Nova reserva* (MAC → IP) → o console valida (MAC, IP na sub-rede, fora da faixa, sem conflito) → o agente grava, valida com
  `kea-dhcp4 -t`, reinicia e confere que o serviço está **ativo** com a configuração esperada → o cliente renova e recebe o IP reservado → a
  página **Concessões** mostra a linha do `kea-leases4.csv`.
- **Falha:** conflito de MAC/IP recusado; configuração rejeitada pelo Kea → a anterior continua em uso.
- **Resultado:** o cliente mostra endereço, máscara e DNS previstos e o **servidor que respondeu** (192.168.100.10).

### UC-VDI — Solicitar laboratório
- **Ator:** operador ou administrador. **Pré:** base `BASE-LINUX-v1` desligada e registrada; agente do host em execução; catálogo criado.
- **Fluxo:** *Novo ambiente* → escolhe imagem e perfil → o console **admite** (cota, capacidade, memória livre real do host, trava de
  capacidade) e cria a tarefa → o agente **clona** a base, **configura** vCPU/RAM/MAC novo/rede interna e a **identidade** (hostname,
  usuário, senha) → **inicia** → o console espera a **concessão DHCP** do Kea e o **handshake RDP** (X.224) → remove a credencial
  inicial da VM → estado **disponível** → *Mostrar conexão* revela usuário e senha **só ao dono**.
- **Falha:** excedeu cota/capacidade → recusa com motivo, sem registro; erro ou desktop que não responde → VM da operação removida,
  reserva devolvida, estado *falha*; timeout → *resultado desconhecido* e reconciliação.
- **Resultado:** do Ubuntu, `xfreerdp` abre o desktop Xfce; no desktop, `hostname` mostra `lab-<código>` (não `cliente`) e `nproc`/`free`
  batem com o perfil.

### UC-EXT — Operar o QoS
- **Ator:** administrador. **Pré:** agente v4; Ubuntu com `qos_medidor.py`.
- **Fluxo:** aplica **fila única** → confirma → mede → aplica **classes** → confirma → mede → compara.
- **Falha:** política sem confirmação → reversão automática pelo agente; valor inválido → recusado; timeout → resultado desconhecido.
- **Resultado:** tabela comparativa e contadores do `tc`; auditoria de cada aplicação.

### UC-AUD — Auditoria
- **Ator:** administrador ou operador (consulta). **Fluxo:** executa uma operação, sai, entra de novo e abre **Auditoria**; filtra por recurso/ação/resultado.
- **Resultado:** o evento permanece, ligado ao usuário, ao recurso, ao resultado e ao ID de correlação; não há como editar ou apagar pela aplicação.

### UC-REC — Recuperar após falha
- **Ator:** administrador. **Cenários:** (a) parar o `console` e subir pelo agente/`systemctl`; (b) agente do host desligado → o console **indica
  indisponibilidade** e volta ao normal quando o agente reaparece; (c) política de QoS não confirmada → reversão automática; (d) tarefa
  *resultado desconhecido* → botão **Reconciliar**.
- **Resultado:** o painel mostra a indisponibilidade e o restabelecimento; nenhum recurso fica órfão.
