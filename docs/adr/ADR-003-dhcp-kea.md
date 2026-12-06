# ADR-003 — DHCP: Kea DHCPv4, só na rede interna, sem anunciar gateway

- **Status:** aceita · **Escopo:** incremento DHCP

## Contexto
O DHCP precisa servir a rede interna `lab` sem interferir na NAT do VirtualBox, entregar DNS interno, respeitar endereços fixos de infraestrutura,
permitir reservas e deixar o laboratório descobrir o IP dos clones.

## Alternativas
1. **isc-dhcp-server:** descontinuado pelo ISC.
2. **dnsmasq:** DNS+DHCP juntos; menos explícito para reservas versionadas e sem validação de configuração tão clara.
3. **Kea DHCPv4** (`kea-dhcp4 -t` valida; concessões em arquivo) — **escolhida**.

## Decisão
O agente gera `/etc/kea/kea-dhcp4.conf` a partir da versão *atual*: **uma sub-rede** 192.168.100.0/24, faixa `.100–.150`, validade 3600 s, DNS 192.168.100.10,
domínio `empresa.test`, reservas por MAC, **`interfaces: [interface do IP 192.168.100.10]`** (nunca a NAT) e **nenhuma opção de roteador**. Antes de aplicar:
`kea-dhcp4 -t`; depois: reinício e verificação de que o serviço ficou **ativo** com a configuração esperada. As **concessões** vêm do `kea-leases4.csv`
(a última linha por IP vale), não de um banco duplicado. `instalar-dhcp.sh` troca a configuração de fábrica por uma base segura **antes** de o serviço subir.

## Justificativa
Evita dois servidores no mesmo segmento (o VirtualBox não tem DHCP na rede interna), mantém o `.10` fixo fora da faixa, e usa a fonte de verdade real.

## Consequências
- (+) Erro de configuração não derruba o serviço; reservas conflitantes são recusadas no console.
- (+) O laboratório usa a concessão para saber o IP do clone.
- (−) Sem gateway: os clones **não** têm Internet (decisão de isolamento, coerente com o laboratório).
- (−) Sem failover; reiniciar o Kea interrompe novas concessões por alguns segundos (mitigado pela renovação em T1 = metade da validade).
