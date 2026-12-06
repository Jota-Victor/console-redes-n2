# Console integrado de serviços e laboratório virtual — Redes de Computadores II · N2

**Responsável:** Victor (IFCE — Campus Acopiara) · **Entrega:** tag `entrega-final-n2` · o **hash exato** é o de `git rev-parse entrega-final-n2`
(também informado no Classroom — o hash de um commit não pode estar escrito dentro do próprio commit).

Console web (Django) que opera, pelo navegador, os serviços de uma empresa fictícia (`empresa.test`) em três máquinas virtuais, e entrega
**desktops Linux sob demanda** (laboratório virtual) sem dar acesso direto ao servidor. Parte 1 (N1): Apache, vsftpd, Postfix, Dovecot e OpenSSH.
**Parte 2 (N2):** DNS, DHCP, laboratório virtual e um serviço exclusivo (QoS e banda dinâmica).

```mermaid
flowchart LR
  N["Navegador<br/>(Ubuntu-Cliente)"] -- "HTTPS 8443" --> C["Console Django<br/>(Debian-Servidor)"]
  C -- "socket Unix + SO_PEERCRED" --> A["agente root<br/>(lista fechada)"]
  A --> S["BIND9 · Kea · tc/HTB<br/>Apache · FTP · e-mail · SSH"]
  C -- "HTTP assinado (HMAC)<br/>rede host-only" --> H["agente do laboratório<br/>(Windows)"]
  H --> V["VirtualBox<br/>BASE-LINUX-v1 → clones LAB-*"]
```

## O que o sistema faz

| Área | Entrega | Onde está |
|---|---|---|
| **DNS** (BIND9) | zona direta e reversa, registros A/CNAME/MX/PTR, versões, validação (`named-checkzone`), verificação por consulta ao servidor, restauração | `painel/dns_gestao.py`, `painel/integracao/dns.py`, página **DNS** |
| **DHCP** (Kea) | faixa, reservas, concessões lidas do Kea, validação (`kea-dhcp4 -t`), versões e restauração; Ubuntu migrado para DHCP com reserva do mesmo IP | `painel/dhcp_gestao.py`, página **DHCP**, `deploy/instalar-dhcp.sh`, `deploy/ubuntu-rede.sh` |
| **Laboratório virtual** | catálogo de imagem/perfis, cota e capacidade, clone de `BASE-LINUX-v1` no VirtualBox, identidade e senha por instância, desktop Xfce via RDP, indicadores, desligar/excluir seguros, reconciliação | `painel/lab_gestao.py`, `lab-host/` (agente do Windows), página **Laboratório** |
| **Serviço exclusivo — QoS** (opção 1) | classes HTB + fq_codel, confirmação com reversão automática, medidor e experimento comparativo | `painel/qos_gestao.py`, `tools/qos_medidor.py`, [`docs/servico-exclusivo-qos.md`](docs/servico-exclusivo-qos.md) |
| **Base de engenharia** | tarefas persistentes com recurso exclusivo, idempotência, `resultado desconhecido` + reconciliação, auditoria *append-only* com correlação, perfis e permissões no backend | `painel/tarefas.py`, `painel/auditoria.py`, `painel/permissoes.py` |
| **Agentes** | `console-agente` (root, Debian, v4) e `lab_agent.py` (Windows, único executor do `VBoxManage`) | `agente/`, `lab-host/lab_agent.py` |

## Documentação

| Documento | Conteúdo |
|---|---|
| [`docs/01-visao-requisitos.md`](docs/01-visao-requisitos.md) | problema, atores, casos de uso e requisitos (RF/RNF) |
| [`docs/02-infraestrutura.md`](docs/02-infraestrutura.md) | topologia, máquinas, endereçamento, portas, fronteiras de confiança |
| [`docs/03-arquitetura.md`](docs/03-arquitetura.md) | componentes, modelo de dados, contratos da API e dos agentes, permissões, auditoria, recuperação |
| [`docs/adr/`](docs/adr/) | 6 decisões de arquitetura (comunicação remota, BIND9, Kea, provisionamento de VMs, QoS, tarefas/idempotência) |
| [`docs/05-testes-rastreabilidade.md`](docs/05-testes-rastreabilidade.md) | níveis de prova A/B/C, matriz requisito → teste → evidência, plano dos testes manuais |
| [`docs/06-operacao.md`](docs/06-operacao.md) | implantação, parâmetros, logs, diagnóstico, restauração, atualização e retorno |
| [`docs/guia-execucao.md`](docs/guia-execucao.md) | **passo a passo por seção**, com a máquina e o resultado esperado de cada comando |
| [`docs/roteiro-demo.md`](docs/roteiro-demo.md) | roteiro da demonstração de até 10 minutos |
| [`docs/roteiro-apresentacao-slides.md`](docs/roteiro-apresentacao-slides.md) | o que mostrar e falar em cada slide do deck (16 slides), com mapa de tempo |
| [`docs/servico-exclusivo-qos.md`](docs/servico-exclusivo-qos.md) | registro do serviço escolhido, hipóteses, método e resultados |
| [`evidencias/`](evidencias/) | evidências com versão, ambiente, ação e resultado |

## Como rodar os testes

```bash
python3 -m venv venv && venv/bin/pip install -r requirements.txt
CONSOLE_SECRET_KEY=teste venv/bin/python manage.py test painel
```

A suíte (nível A) usa **simuladores** de `systemctl`, `named-checkzone`, `rndc`, `kea-dhcp4`, `tc`, `VBoxManage` e do desktop RDP, mas exercita os
**agentes reais** (código de produção) por socket e HTTP. O resultado desta versão está em `evidencias/suite-automatica.txt`.
Nada disso substitui os testes no ambiente real (níveis B e C): ver [`docs/05-testes-rastreabilidade.md`](docs/05-testes-rastreabilidade.md).

## Implantação (resumo — o passo a passo está em [`docs/06-operacao.md`](docs/06-operacao.md) e [`docs/guia-execucao.md`](docs/guia-execucao.md))

1. Debian: `git clone … /opt/console/app`; venv e `pip install -r requirements.txt`; usuário `console`; `/etc/console/console.env` a partir de
   [`config/console.env.example`](config/console.env.example) (**nunca versionar o arquivo real**).
2. `manage migrate` · `criar_perfis` · `bash deploy/instalar-agente.sh` · `deploy/instalar-dns.sh` · `deploy/instalar-dhcp.sh`.
3. `manage dns_inicializar` · `dhcp_inicializar --ubuntu-mac <MAC>` · `autoteste_dns` · `autoteste_dhcp` · `autoteste_qos`.
4. Windows: `lab-host/configurar-hostonly.ps1` → `instalar-agente.ps1` (roda o diagnóstico no VirtualBox real) → `criar-base.ps1` (duas etapas).
5. Debian: `deploy/configurar-lab.sh` (grava o segredo compartilhado sem digitá-lo) → `manage lab_inicializar --calcular-checksum`.

## Versões

Debian 13 · Python 3.13 · Django 5.2.18 (todas as dependências fixadas em [`requirements.txt`](requirements.txt)) · BIND9 · Kea DHCPv4 2.x · `iproute2` (`tc`) ·
VirtualBox 7.2.8 e Python ≥ 3.9 no Windows 11 · Ubuntu 26.04 LTS (cliente e imagem-base) com Xfce + xrdp.

## Segurança

Segredos **fora do repositório** (`.gitignore`; modelo em `.env.example`): o segredo do agente do Windows é gerado na própria máquina e só entra no console por
`deploy/configurar-lab.sh`; a senha de cada desktop é **derivada** (HMAC) e **nunca gravada**. Todo POST exige CSRF; toda autorização é refeita no backend; os
agentes só executam **operações nomeadas com parâmetros validados** (nunca texto livre); o canal console → Windows usa HMAC com timestamp, nonce de uso único e
origem única; ações destrutivas do laboratório só alcançam VMs `LAB-*` com a marca do projeto. Laboratório isolado: não exponha o console à Internet.

## Limites declarados

- Um único host físico (Windows, ~9,8 GiB de RAM): **no máximo 2 ambientes simultâneos** e **1 por usuário** (administrador: 2); sem alta disponibilidade.
- Criar um ambiente leva **minutos** (clone de disco + boot + xrdp); o prazo de prontidão é de 420 s.
- QoS medido numa rede **virtual**: o gargalo de 20 Mbit/s é imposto pelo `tc`, apenas no sentido Debian → Ubuntu.
- Os resultados **manuais** (níveis B e C) são os registrados em `evidencias/`; o que não consta lá **não foi comprovado**.
- Não há QoS das sessões do laboratório (extensão do enunciado não implementada).

## Estrutura

```
agente/        agente root do Debian (console_agente.py)
console/       configuração Django (settings, wsgi)
painel/        aplicação: views, gestão de DNS/DHCP/QoS/laboratório, tarefas, auditoria, templates, testes
lab-host/      agente do Windows, scripts PowerShell e scripts do convidado (imagem-base)
deploy/        scripts de instalação (idempotentes) e unidades systemd
tools/         medidor de QoS, verificadores de aceitação, registro de evidências, inventário
config/        modelos de configuração (sem segredos)
docs/          documentação de engenharia, ADRs, guias e roteiros
evidencias/    evidências dos testes (versão, ambiente, ação, resultado)
```
