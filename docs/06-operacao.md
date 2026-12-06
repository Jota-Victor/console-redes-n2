# 6. Implantação, operação, atualização e retorno

> Convenção em todo o projeto: **onde** cada comando roda vem sempre indicado — **Windows (PowerShell)**, **Debian (root)** ou **Ubuntu**.
> A versão implantada é sempre identificada por **tag + hash** (`git describe --tags --always` e `git rev-parse HEAD` em `/opt/console/app`).

## 1. Implantação a partir de clone limpo

**Versões:** Debian 13 · Python 3.13 · Django 5.2.18 (`requirements.txt` fixa todas as dependências) · BIND9 · Kea 2.x (pacote `kea-dhcp4-server`) ·
`iproute2` · VirtualBox 7.2.8 e Python ≥ 3.9 no Windows.

**Debian, como `administrador` / root** (detalhes, um comando por bloco, no `guia-execucao.md`):

1. `git clone <URL> /opt/console/app` (ou extrair o pacote em `/opt/console/app`).
2. `python3 -m venv /opt/console/venv && /opt/console/venv/bin/pip install -r /opt/console/app/requirements.txt`.
3. Criar usuário `console`, diretórios `/etc/console` (0750), `/var/lib/console`; copiar `config/console.env.example` → `/etc/console/console.env` (0640 `root:console`)
   e **preencher** os valores do ambiente (a tabela abaixo diz quais).
4. `deploy/instalar-dns.sh` · `deploy/instalar-dhcp.sh` · `deploy/instalar-agente.sh` (cada um idempotente).
5. `bin/manage migrate` → `criar_perfis` → `dns_inicializar` → `dhcp_inicializar --ubuntu-mac <MAC>` → `lab_inicializar --calcular-checksum`.
6. `systemctl enable --now console console-agente` e **teste de saúde**: `autoteste_dns`, `autoteste_dhcp`, `autoteste_qos` (cada um imprime PASS/FAIL real).

### Parâmetros por ambiente (`/etc/console/console.env`)

| Variável | Padrão | Preencher com |
|---|---|---|
| `CONSOLE_SECRET_KEY` | — (obrigatória) | texto aleatório longo, **único por instalação** |
| `CONSOLE_SERVIDOR_IP` | 192.168.100.10 | IP do Debian na rede interna |
| `CONSOLE_DHCP_POOL_INICIO` / `_FIM` | 192.168.100.100 / .150 | faixa dinâmica **fora** de IPs fixos e reservas |
| `CONSOLE_DHCP_VALIDADE_S` | 3600 | segundos de cada concessão |
| `CONSOLE_DNS_ZONA` | empresa.test | zona autoritativa |
| `CONSOLE_QOS_LINK_KBIT` | 20000 | gargalo do experimento (kbit/s) |
| `CONSOLE_QOS_JANELA_S` | 60 | prazo para confirmar uma política de QoS |
| `CONSOLE_LAB_AGENTE_URL` | http://192.168.56.1:8765 | IP do Windows na rede host-only |
| `CONSOLE_LAB_SEGREDO` | — | gravado por `configurar-lab.sh` (**nunca digitado**) |
| `CONSOLE_LAB_MAX_INSTANCIAS` / `_POR_USUARIO` | 2 / 1 | limites de capacidade e cota |
| `CONSOLE_LAB_RESERVA_HOST_MIB` | 7168 | memória que o Windows e as 2 VMs fixas mantêm (9,8 GiB − 7 GiB ≈ 2,8 GiB reserváveis) |

**Windows (PowerShell):** `lab-host/instalar-agente.ps1` (instala o agente, gera o segredo, roda o **diagnóstico**, cria firewall e tarefa) — ver `guia-execucao.md` §5.

### Usuários técnicos e permissões

| Conta | Onde | Para quê | Permissão |
|---|---|---|---|
| `console` | Debian | processo web | sem shell; grupos `adm`, `systemd-journal`; fala só com o socket do agente |
| `consolesvc` | Debian | SSH técnico (hostname da N1) | `ForceCommand` + `sudo` só do wrapper |
| `root` (agente) | Debian | operações privilegiadas fechadas | unidade `console-agente.service`, socket 0750 |
| usuário Windows (dono das VMs) | Windows | roda `lab_agent.py` | **mesmo usuário que cria as VMs**; segredo com ACL só dele |
| `_kea`, `bind` | Debian | serviços de rede | permissões padrão dos pacotes |

## 2. Iniciar e parar

| O quê | Máquina | Comando |
|---|---|---|
| Console | Debian (root) | `systemctl start|stop|restart console` · `systemctl status console` |
| Agente root | Debian (root) | `systemctl restart console-agente` · `ls -l /run/console-agente/` |
| DNS / DHCP | Debian (root) | `systemctl status named kea-dhcp4-server` (**o normal é operar pelo painel**) |
| Agente do laboratório | Windows | `Start-ScheduledTask N2-Lab-Agente` · `Stop-ScheduledTask N2-Lab-Agente` · ou `.\iniciar-agente.ps1` (primeiro plano, mostra o log) |
| Política de QoS | painel (admin) | aplicar / confirmar / remover; emergência: `tc qdisc del dev enp0s8 root` |

## 3. Logs

| Log | Onde | Comando |
|---|---|---|
| Console | Debian | `journalctl -u console -n 100 --no-pager` |
| Agente root (op, alvo, ok, erro, ms) | Debian | `journalctl -u console-agente -n 100 --no-pager` |
| BIND / Kea | Debian | `journalctl -u named -n 50 --no-pager` · `journalctl -u kea-dhcp4-server -n 50 --no-pager` |
| Agente do host | Windows | `Get-Content $env:USERPROFILE\LabAgente\lab-agente.log -Tail 50` |
| Primeiro boot do clone | dentro do clone | `/var/log/lab-firstboot.log` (**sem senha**) |
| Auditoria | painel → Auditoria | filtros por recurso/ação/resultado; correlação liga ao log do agente |

## 4. Diagnóstico de falhas

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| Página Laboratório diz "agente do host indisponível" | agente parado, firewall, IP host-only, segredo diferente | Windows: `Get-ScheduledTask N2-Lab-Agente`, `.\iniciar-agente.ps1`; Debian: `curl -s http://192.168.56.1:8765/v1/estado` deve devolver **401 `nao_autenticado`** (prova que alcança e recusa pedido sem assinatura); conferir `CONSOLE_LAB_SEGREDO` |
| `401 pedido_expirado` nos logs do agente | relógios do Windows e do Debian divergem > 60 s | acertar a hora (Debian: `timedatectl`) |
| Criação termina em *falha* "desktop não ficou disponível" | xrdp não subiu, DHCP não respondeu, base mal preparada | `VBoxManage list runningvms`; ver concessão no painel DHCP; `lab_agent.py --diagnostico`; refazer a base |
| Criação termina em *falha* "endereço DHCP" | Kea parado ou duas placas/MAC fora da faixa | `systemctl status kea-dhcp4-server`; painel DHCP |
| Tarefa em *resultado desconhecido* | timeout depois de a ação possivelmente ter ocorrido | botão **Reconciliar** (não repetir antes) |
| DNS "recusada"/"revertida" | `named-checkzone` ou conferência falhou | ver a mensagem da versão; a zona anterior continua valendo |
| DHCP não aplica | `kea-dhcp4 -t` recusou | ver mensagem; a configuração anterior continua em uso |
| Cliente sem endereço | Kea parado/em reinício | `systemctl status kea-dhcp4-server`; console da VM do Ubuntu continua acessível |
| Acesso ao console some após política de QoS | política não confirmada | aguardar a janela (reversão automática) ou `tc qdisc del dev enp0s8 root` pelo console da VM |
| `403 negado` inesperado | perfil sem a permissão | `manage criar_perfis` e conferir o grupo do usuário |

## 5. Restaurar configurações

| Item | Pelo painel | Fora do painel (emergência) |
|---|---|---|
| Zona DNS | DNS → Versões → **Restaurar** | restaurar `/etc/bind/db.*` da cópia `.orig-n2` e `rndc reload` |
| DHCP | DHCP → Versões → **Restaurar** | `cp /etc/kea/kea-dhcp4.conf.orig-n2 /etc/kea/kea-dhcp4.conf` e `systemctl restart kea-dhcp4-server` |
| QoS | QoS → **Remover política** / Restaurar | `tc qdisc del dev enp0s8 root` |
| Hostname | SSH → **Restaurar** | `hostnamectl set-hostname debian-servidor` |
| Cliente Ubuntu para IP fixo | — | `guia-execucao.md` §3 (reversão com `nmcli`) |

## 6. Atualizar, fazer backup e voltar à versão anterior

**Atualizar (Debian, root)** — sempre nesta ordem:

1. **Backup do banco:** `cp -a /var/lib/console/db.sqlite3 /var/lib/console/db-$(date +%Y%m%d-%H%M%S).sqlite3`
2. Obter o código (`git fetch && git checkout <tag>` ou extrair o pacote) e anotar `git describe --tags --always`.
3. `runuser -u console -- /opt/console/app/bin/manage test painel` (testes automáticos).
4. `runuser -u console -- /opt/console/app/bin/manage migrate` · `criar_perfis`.
5. `bash /opt/console/app/deploy/instalar-agente.sh` (se o agente mudou) · `systemctl restart console`.
6. Saúde: autotestes e abrir o painel.

**Retorno à versão anterior e compatibilidade do banco:**

- A migração `0007` é **aditiva** (só cria tabelas novas). O código **antigo** continua funcionando com o banco **novo** — basta `git checkout <tag-anterior>`
  e `systemctl restart console`; as tabelas extras ficam sem uso.
- Para um retorno **completo** (remover as tabelas novas): `manage migrate painel 0006` — **apaga** versões de DNS/DHCP/QoS, catálogo e instâncias; só faça
  se necessário e **depois do backup**.
- Restaurar o backup: parar o console, copiar o `.sqlite3` salvo de volta, reiniciar. Perde-se o que foi registrado depois do backup.
- O agente root é compatível para trás com o console antigo (operações novas são acréscimo); para voltar a `v3`, reinstalar o `console_agente.py` antigo e reiniciar.
- As VMs `LAB-*` **não** dependem da versão do console; excluir pelo painel antes de voltar para uma versão sem o laboratório.

## 7. Recuperar acesso

| Situação | Procedimento |
|---|---|
| Console fora do ar | console da VM Debian (janela do VirtualBox) → `systemctl status console` / `journalctl -u console` |
| SSH fora (porta 2222) | console da VM; o painel e os agentes **não dependem do SSH** |
| Perdi a senha do admin | `runuser -u console -- /opt/console/app/bin/manage changepassword admin` |
| Usuário bloqueado por tentativas | painel (admin) → Usuários → **Desbloquear login** |
| Agente do host sem segredo | Windows: apagar `segredo.txt` e rodar `instalar-agente.ps1`; refazer `scp` + `configurar-lab.sh` |

## 8. Repetir os testes

- Automáticos: `runuser -u console -- /opt/console/app/bin/manage test painel`
- Serviços reais: `manage autoteste_dns`, `autoteste_dhcp`, `autoteste_qos`
- Host real: `python lab_agent.py --config agente-lab.json --diagnostico` (cria e apaga uma VM descartável)
- Aceitação: `docs/05-testes-rastreabilidade.md` §5.4, com `tools/evidencia.sh` para gravar cada evidência
