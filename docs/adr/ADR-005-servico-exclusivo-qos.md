# ADR-005 — Serviço exclusivo: QoS e banda dinâmica (tc/HTB + fq_codel)

- **Status:** aceita **sujeita à validação do professor** · **Detalhes:** `docs/servico-exclusivo-qos.md`

## Contexto
É preciso um serviço de rede **diferente de DNS, DHCP e laboratório**, exclusivo na turma, com automação, segurança e **experimento** (hipótese, carga, métricas,
comparação, limites). Recursos: um notebook com VirtualBox, duas VMs, sem hardware extra.

## Alternativas consideradas (da lista do enunciado)
- **VPN, RADIUS, diretório de identidades, repositório de pacotes:** exigem mais VMs/clientes ou Internet para instalar, e o efeito é menos mensurável no ambiente.
- **Balanceamento/gateway:** exigem segunda rede e sobrepõem outras categorias.
- **QoS (opção 1):** roda no próprio Debian com `tc`, **mede** latência/vazão/perda, tem hipótese testável e efeito visível num cliente real — **escolhida**.

## Decisão
HTB com classes de **banda garantida, teto e prioridade** e folhas **fq_codel**, filtros `u32` por protocolo/porta de origem, comparado com uma linha de base de
**fila única FIFO**. Política **nasce pendente** e o **agente** reverte sozinho se não for confirmada; SSH e console são sempre protegidos; versões guardadas.
`tools/qos_medidor.py` gera carga e mede RTT TCP/UDP, perda, jitter e vazão.

## Justificativa
Cumpre "serviço exclusivo" com integração própria (o console constrói e confere a política no kernel), automação e análise; não reimplementa protocolo nem depende de produto externo.

## Consequências
- (+) Resultado reproduzível, auditável e reversível; falha controlada é parte do desenho (T-EXT-02).
- (−) Só o sentido Debian → Ubuntu é moldado; a rede virtual não tem enlace real (o gargalo é imposto pelo HTB). Limites registrados no relatório.
