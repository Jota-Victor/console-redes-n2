# ADR-001 — Comunicação remota: agentes autenticados e de operações fechadas

- **Status:** aceita · **Escopo:** console ↔ Debian root ↔ host Windows · **Relacionada:** ADR-004, ADR-006

## Contexto
O console roda como usuário sem privilégio e precisa (a) operar serviços do Debian (systemd, BIND, Kea, tc) e (b) comandar o VirtualBox, que só
existe no Windows. O enunciado exige que, se o backend depender só de SSH, **parar o canal não impeça a recuperação**, e que frontend, backend e
comunicação remota tenham responsabilidades separadas.

## Alternativas
1. **Tudo por SSH** (paramiko com chave): simples, mas o SSH vira ponto único de falha e a conta técnica ganha poder demais.
2. **`sudo` direto para o usuário do console:** amplia a superfície; qualquer injeção vira root.
3. **API HTTP root escutando na rede:** exige TLS e autenticação próprias e expõe a porta.
4. **Agente local por socket Unix** (Debian) **+ agente HTTP assinado** (Windows) com operações nomeadas — **escolhida**.

## Decisão
- **Debian:** `console-agente` (root, só biblioteca padrão) escuta em socket Unix `0750`; confere o UID do chamador com `SO_PEERCRED`; aceita
  **apenas operações de uma lista fechada** (`dns_*`, `dhcp_*`, `qos_*`, serviços) com parâmetros validados de novo; executa comandos como **lista de
  argumentos**, sem shell, com timeout.
- **Windows:** `lab_agent.py` escuta **somente** no IP da rede host-only, aceita **só** o IP do Debian, exige **HMAC-SHA256** sobre
  timestamp + nonce + método + caminho + hash do corpo, recusa repetição (nonce) e relógio fora de ±60 s, e é o **único** a chamar `VBoxManage`.
- O SSH da conta técnica continua para o hostname (N1), mas **nenhuma operação nova depende dele**.

## Justificativa
Separação de privilégios (o processo web nunca é root); canal independente do SSH (requisito de recuperação); superfície mínima (nada de
texto livre); verificável por teste (agentes reais rodando em teste, com `VBoxManage` e `systemctl` simulados).

## Consequências
- (+) Injeção de comando fica restrita a campos validados em duas camadas; falha de um agente é visível e isolada.
- (+) O mesmo desenho serve DNS, DHCP, QoS e o laboratório.
- (−) Dois agentes para manter e um segredo compartilhado a distribuir (resolvido com `scp` + `configurar-lab.sh`, sem digitar).
- (−) HTTP sem TLS na rede host-only: aceitável por ser rede isolada de um único par, com HMAC e firewall; em produção usar TLS mútuo.
