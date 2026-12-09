# 2. Infraestrutura e máquinas virtuais

> Valores marcados **«coletar»** dependem do ambiente real e são preenchidos com a saída de `tools/inventario.sh` (Debian/Ubuntu) e
> `lab-host/inventario-host.ps1` (Windows). Eles ficam em `evidencias/inventario-*.txt` — não são inventados aqui.

## 2.1 Topologia, fluxos e portas

```mermaid
flowchart LR
  subgraph WIN["Computador físico — Windows 11 · VirtualBox 7.2.8"]
    AG["Agente do laboratório<br/>lab_agent.py · 192.168.56.1:8765<br/>(único executor do VBoxManage)"]
    VB["VirtualBox<br/>VBoxManage"]
    AG --> VB
    subgraph VMS["VMs"]
      subgraph DEB["Debian-Servidor (13)"]
        CON["Console Django · HTTPS 8443"]
        AGR["console-agente (root)<br/>socket Unix"]
        SVC["Apache · vsftpd · Postfix · Dovecot · sshd<br/>BIND9 :53 · Kea DHCP :67"]
        CON -->|"socket + SO_PEERCRED"| AGR --> SVC
      end
      UBU["Ubuntu-Cliente (26.04 LTS)<br/>navegador · dig · xfreerdp · qos_medidor"]
      CL["Clones LAB-XXXXXXXX<br/>Xfce + xrdp :3389"]
    end
  end
  UBU -- "rede interna 'lab'<br/>192.168.100.0/24" --- DEB
  CL -- "rede interna 'lab'" --- DEB
  CON -- "HTTP assinado (HMAC)<br/>rede host-only 192.168.56.0/24" --> AG
  VB -. "clonar / iniciar / desligar / excluir" .-> CL
```

| Fluxo | Origem → destino | Protocolo / porta | Autenticação / proteção |
|---|---|---|---|
| Navegador → console | Ubuntu (ou Windows via redirecionamento) → Debian | HTTPS **8443** | sessão Django, CSRF, cookie HttpOnly/SameSite, TLS autoassinado |
| Console → agente root | processo `console` → `console-agente` | socket Unix `/run/console-agente/agente.sock` | `SO_PEERCRED` (UID do console), lista fechada de operações, limite de tamanho |
| Console → agente do host | Debian `192.168.56.10` → Windows `192.168.56.1` | HTTP **8765** | HMAC-SHA256 (timestamp ±60 s, nonce de uso único, hash do corpo), origem única, firewall só desse par |
| Agente do host → VirtualBox | `lab_agent.py` → `VBoxManage` | processo local, **lista de argumentos, sem shell** | nomes `LAB-[A-Z0-9]{8}`, marca `lab/projeto`, UUID e proprietário conferidos |
| Console → pronto do desktop | Debian → clone | TCP **3389** (X.224/RDP) | só leitura do handshake; o sinal "pronto" é a resposta do xrdp |
| Console → concessões | agente root → `/var/lib/kea/kea-leases4.csv` | leitura de arquivo | somente leitura |
| Cliente → DNS | Ubuntu → Debian | UDP/TCP **53** | `allow-query`/`allow-recursion` só da rede do laboratório |
| Cliente → DHCP | Ubuntu/clones → Debian | UDP **67/68** | Kea escuta só em `enp0s8` (rede interna) |
| Cliente → RDP do clone | Ubuntu → clone | TCP **3389** | usuário e senha por instância |
| Administração | Windows → Debian | SSH **2222** (redirecionamento NAT → 22) | chave/senha; `AllowUsers` e comando forçado para a conta técnica |
| Medição de QoS | Ubuntu ↔ Debian | TCP **5301** (volume), **5302** (eco), UDP **5303** (eco) | só durante o experimento; o servidor limita conexões e tamanho de eco |

### Fronteiras de confiança

1. **Navegador ↔ console:** nada confiável vem do navegador; toda autorização é refeita no backend.
2. **Console ↔ agentes:** o console é o único cliente; os agentes **não** executam texto livre, só operações nomeadas com parâmetros
   validados de novo (defesa em profundidade).
3. **Rede host-only:** isolada, sem rota para a rede interna nem para a Internet; é só o canal console → agente do host.
4. **Clones:** rede interna `lab`; **sem** gateway anunciado pelo DHCP (os clones não saem para a Internet).

## 2.2 Máquinas virtuais

| Item | Computador físico | Debian-Servidor | Ubuntu-Cliente | Clones `LAB-*` (por instância) | Base `BASE-LINUX-v1` |
|---|---|---|---|---|---|
| Papel | VirtualBox, agente, fornece recursos | console, API, banco, tarefas, DNS, DHCP, QoS, serviços da N1 | cliente de teste: navegador, `dig`, RDP, medidor | desktop individual | modelo versionado (desligada) |
| Sistema | Windows 11, usuário `jvito` | Debian 13 (trixie), kernel 6.12.x | Ubuntu 26.04 LTS (desktop, usuário `vboxuser`) | Ubuntu 26.04 LTS + Xfce + xrdp | clone preparado do Ubuntu-Cliente |
| vCPU | **«coletar»** | **«coletar»** | **«coletar»** | 1 (leve) ou 2 (padrão) | herdado; o agente reconfigura no clone |
| RAM | ~9,8 GiB | 2048 MiB | 4096 MiB | 1024 ou 2048 MiB | herdada |
| Disco | **«coletar»** | ~19 GiB | 25 GiB | copia a base (reserva de 12 GiB por instância) | 25 GiB virtuais |
| Placa 1 | — | NAT (`enp0s3`, Internet) | rede interna `lab` | rede interna `lab` (MAC novo por clone) | rede interna `lab` |
| Placa 2 | host-only 192.168.56.1/24 | rede interna `lab` (`enp0s8`) | — | — | NAT **temporária** só na preparação |
| Placa 3 | — | **host-only** (`enp0s9`, 192.168.56.10/24) | — | — | — |
| Endereço | 192.168.56.1 (host-only) | **192.168.100.10/24** fixo; 192.168.56.10/24 | **192.168.100.20/24** (reserva DHCP) | dinâmico, faixa 100–150 | — |
| DNS usado | — | ele mesmo (127.0.0.1) | 192.168.100.10 (entregue por DHCP) | 192.168.100.10 (DHCP) | — |

MACs relevantes: o **MAC do Ubuntu-Cliente** (usado na reserva) e o **MAC de cada clone** (gerado pelo console, prefixo `08:00:27`, único,
gravado na instância) — coletar com `VBoxManage showvminfo --machinereadable` ou `ip -br link`. **Os MACs da base não são herdados.**

## 2.3 Endereçamento

| Rede | Sub-rede | Quem usa | Observação |
|---|---|---|---|
| Interna `lab` | 192.168.100.0/24 | Debian, Ubuntu, clones | `.10` Debian (fixo) · `.20` Ubuntu (reserva) · `.100–.150` faixa dinâmica (clones e demais clientes) |
| Host-only | 192.168.56.0/24 | Windows `.1` ↔ Debian `.10` | **sem DHCP, sem gateway**; só o canal do agente |
| NAT do Debian | 10.0.2.0/24 (VirtualBox) | Debian | acesso à Internet para instalar pacotes |
| Parâmetros DHCP | máscara 255.255.255.0 · DNS 192.168.100.10 · domínio `empresa.test` · validade 3600 s | clientes | **sem opção de roteador**: nenhum gateway é anunciado |

Endereços de infraestrutura (`DHCP["infra"]`) ficam **fora da faixa e das reservas**: o console recusa qualquer faixa que cubra `.10`.

## 2.4 Dependências entre serviços

```mermaid
flowchart TD
  A["Windows: VirtualBox + agente do laboratório"] --> B["Rede host-only 192.168.56.0/24"]
  B --> C["Debian: console + console-agente"]
  C --> D["BIND9 (DNS)"]
  C --> E["Kea (DHCP)"]
  E --> F["Concessões dos clones e do Ubuntu"]
  D --> F
  C --> G["tc/HTB (QoS)"]
  A --> H["BASE-LINUX-v1 → clones"]
  F --> H
```

- O **laboratório depende do DHCP** (o console descobre o IP do clone pela concessão do Kea) e do **agente do host**; sem o agente, a página
  indica "indisponível" e nenhuma VM é criada.
- DNS e DHCP dependem do **agente root**; o agente root **não** depende do SSH.
- O QoS depende da interface da rede interna (achada pelo IP `192.168.100.10`).

## 2.5 O que foi preservado, alterado e acrescentado desde a N1

| | Itens |
|---|---|
| **Preservado** | Apache + site e `/arquivos`, vsftpd (chroot, passivo 30000–30010), Postfix, Dovecot, OpenSSH; abas e fluxos do console; usuários `admin`, `operador1`, `leitor1` |
| **Alterado** | `console-agente` passou da v3 para **v4** (operações de DNS, DHCP e QoS); Ubuntu passou de IP fixo para **DHCP com reserva do mesmo IP**; `/etc/hosts` e resolução passaram a usar o DNS interno; `settings.py` ganhou blocos `DNS`, `DHCP`, `QOS`, `LAB` |
| **Acrescentado** | BIND9, Kea DHCPv4, placa host-only do Debian, agente do Windows, base `BASE-LINUX-v1` e clones, tc/HTB e `qos_medidor.py`, tarefas persistentes e reconciliação |

## 2.6 Procedimento de recriação das VMs (resumo)

1. **Debian-Servidor:** criar VM (Debian 64-bit, 2 GiB, 20 GiB); instalar Debian 13 mínimo + SSH; placa 1 NAT com redirecionamento
   `127.0.0.1:2222 → 22`; placa 2 rede interna `lab`; configurar `enp0s8` como `192.168.100.10/24`; instalar e configurar os serviços da N1
   (Apache, vsftpd, Postfix, Dovecot) conforme o roteiro da N1; depois seguir `docs/guia-execucao.md` (console, agente, DNS, DHCP, host-only).
2. **Ubuntu-Cliente:** criar VM (Ubuntu 64-bit, 2 GiB, 1 vCPU, 25 GiB); instalar Ubuntu 26.04 LTS desktop (usuário `vboxuser`); placa 1 rede interna `lab`;
   importar o certificado do console; guardar a chave SSH usada para entrar no Debian.
3. **Windows:** instalar VirtualBox 7.2.8 e Python 3.9+; `configurar-hostonly.ps1`, `instalar-agente.ps1`, `criar-base.ps1` (guia, seções 4–7).
4. **Preservar o acesso pelo console da VM** antes de qualquer mudança de rede (a janela do VirtualBox continua funcionando sem rede).

## 2.7 Migração do Ubuntu-Cliente para DHCP, uso do DNS interno e reversão

Objetivo: o Ubuntu deixa de ter IP fixo, recebe `192.168.100.20` por **reserva** do Kea (mesmo endereço), usa o DNS entregue (192.168.100.10) e o
operador consegue **voltar à configuração estática**. Somente o gerenciador de rede ativo (NetworkManager) é usado; **não** se inicia um segundo
cliente DHCP sobre a interface.

1. **Antes:** guardar a configuração atual (`nmcli -g ipv4.method,ipv4.addresses,ipv4.dns connection show "<perfil>"`) e anotar o **MAC**.
2. **No console (Debian):** `dhcp_inicializar --ubuntu-mac <MAC>` cria a versão 1 com a reserva `192.168.100.20`.
3. **No Ubuntu:** trocar o perfil para `ipv4.method auto`, limpar endereço/DNS fixos e reativar a conexão.
4. **Conferir:** `ip -4 addr` (mesmo .20), `nmcli -f DHCP4 device show <dispositivo>` (campo `dhcp_server_identifier` = **servidor que respondeu**),
   `resolvectl status` (DNS 192.168.100.10), `dig site.empresa.test`.
5. **Renovar:** `nmcli device reapply <dispositivo>`; a concessão renovada aparece na página DHCP.
6. **Reverter:** `nmcli connection modify "<perfil>" ipv4.method manual ipv4.addresses 192.168.100.20/24 ipv4.dns 192.168.100.10` e `nmcli connection up "<perfil>"`
   (os comandos completos, um por bloco, estão no `docs/guia-execucao.md`, seção 3).
