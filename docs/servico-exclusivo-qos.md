# Serviço exclusivo — QoS e banda dinâmica (opção 1 do enunciado)

> **Situação do registro:** escolha **postada no Classroom, aguardando validação do professor** (item 8.4 do enunciado:
> a escolha deve ser registrada e validada antes da implementação ser considerada válida). Quando o professor validar,
> preencher a linha "Validação" abaixo com data e forma (mensagem no Classroom, e-mail).
> **Resultados do experimento:** as tabelas da seção 6 estão **vazias de propósito** — este arquivo só os recebe depois
> de a medição real ser feita (`tools/qos_medidor.py`), nunca antes.

## 1. Registro do serviço

| Campo | Conteúdo |
|---|---|
| Responsável | Victor — IFCE Campus Acopiara, Redes de Computadores II (N2) |
| Categoria (lista do 8.4) | **1 — QoS e banda dinâmica**: classes, prioridades e redistribuição de banda |
| Software | Linux `tc` (iproute2): disciplina de fila **HTB** (classes com banda garantida, teto e prioridade) com folhas **fq_codel**; filtros `u32` por protocolo/porta |
| Problema | Num enlace compartilhado, uma transferência grande (backup, imagem de VM, download) enche a fila e faz o tráfego interativo (SSH, DNS, console, sessões remotas do laboratório) esperar atrás dela: latência alta e perda de pacotes |
| Utilidade empresarial | Garantir que o acesso administrativo e as sessões dos laboratórios continuem fluidos mesmo durante cópias pesadas, sem comprar mais banda: o que a classe prioritária não usa é emprestado ao volume |
| Operações do console | Aplicar política (**fila única** = linha de base, ou **classes** = com QoS), ajustar enlace/garantias/teto, **confirmar** a política dentro da janela, **restaurar** versão anterior, remover política; ver contadores reais do `tc` (bytes e descartes por classe); histórico versionado com diferença |
| Recursos necessários | Debian com `iproute2` (já instalado); agente root (`console-agente` v4); Ubuntu-Cliente para gerar e medir a carga; sem hardware extra |
| Testes | T-EXT-01 (operação pelo console, efeito num cliente real, auditoria) e T-EXT-02 (falha controlada, reversão, reteste) — ver `docs/05-testes-rastreabilidade.md` |
| Validação do professor | **pendente** — data: ____ / forma: ________________ |
| Extensão já usada no laboratório virtual? | **Não.** O laboratório virtual usa VirtualBox + agente; o QoS não é contado nele (o enunciado cita "QoS das sessões" como extensão do laboratório, que **não** foi feita) |

### Por que é um serviço "de verdade" e não só um painel

- O console **não** executa `tc`. Ele pede ao agente root (socket Unix, `SO_PEERCRED`, lista fechada de operações) uma política
  *validada*; o agente monta a árvore HTB, instala os filtros e **lê de volta** o que o kernel está usando.
- A política nasce **pendente**: se ninguém a confirmar na janela (60 s por padrão), o **agente** reverte sozinho. Uma regra
  que derrube o acesso ao próprio console é desfeita sem depender do console (mesma ideia do requisito de recuperação do enunciado).
- As respostas do SSH (porta 22) e do console (8443) são **sempre** incluídas na classe prioritária (`protegidas` em `settings.QOS`).
- Cada versão (aplicando / atual / anterior / pendente / recusada / revertida / incerta) fica no banco; só existe **uma** "atual"
  (restrição no banco). Resultado desconhecido (timeout no agente) vira tarefa `resultado_desconhecido` e exige reconciliação.

## 2. Hipótese de desempenho

Com o enlace interno limitado a **20 Mbit/s** (padrão `QOS["link_padrao_kbit"]`, ajustável) na saída do Debian e **4 transferências
de volume simultâneas** do Debian para o Ubuntu:

- **H1 (latência):** com **fila única** (FIFO longa), o tráfego interativo (eco TCP e UDP de 32 bytes a cada 100 ms) sofre atraso de
  fila: a **mediana e o p95 do RTT sobem uma ordem de grandeza** em relação ao enlace livre.
- **H2 (política):** com **classes** (prioritária para interativo/DNS/ICMP, padrão, volume com teto), o p95 do interativo fica
  **próximo do valor sem carga** (hipótese de trabalho: dentro de 3× o p95 do enlace livre).
- **H3 (vazão):** a política **não** mata o volume: a vazão total do volume com classes fica **próxima** da de fila única
  (hipótese: ≥ 70 %), porque a banda não usada pela classe prioritária é emprestada.
- **H4 (redistribuição):** sem tráfego interativo, o volume usa até o **teto** da sua classe (não só a garantia) — banda dinâmica.

Estes números são **hipóteses a confirmar ou refutar**, não resultados. Se a medição não os confirmar, o relatório registra o que
foi observado e discute por quê.

## 3. Método (reprodutível)

Topologia: gargalo **na saída do Debian** (interface da rede interna, achada pelo IP 192.168.100.10). As respostas do volume saem
da porta de origem 5301; os ecos interativos saem das portas 5302 (TCP) e 5303 (UDP). Por isso os filtros classificam pela
**porta de origem** (`lado: origem`).

| Papel | Máquina | Programa |
|---|---|---|
| Fonte de carga e eco | Debian-Servidor | `python3 tools/qos_medidor.py servidor` |
| Cliente e medidor | Ubuntu-Cliente | `python3 tools/qos_medidor.py cliente --rotulo … --saida …` |
| Política | Console (página **QoS**) | aplicar fila única / classes |

Cada medição tem duas fases no cliente: **8 s sem carga** (referência do enlace livre) e **30 s com 4 transferências** enchendo o
enlace. Métricas por canal interativo: enviadas, respondidas, **perda %**, **mediana, p95, p99, máximo** do RTT (ms) e **jitter**;
no volume, **vazão agregada (Mbit/s)**.

Procedimento (comandos exatos no `docs/guia-execucao.md`, seção QoS):

1. Aplicar **fila única** no console e **confirmar**. Medir 3 vezes (`fila_unica-1..3`).
2. Aplicar **classes** no console (enlace 20000, prioritária 20 % = 4000 kbit/s, **teto do volume 18000 kbit/s = 90 %**, garantia do volume 30 % = 6000 kbit/s)
   e **confirmar**. Medir 3 vezes (`classes-1..3`). O teto de 90 % é o que torna H3 (≥ 70 % da vazão) e H4 (passar da garantia) **testáveis**: com o
   teto padrão de 60 % o volume nunca passaria de 12 Mbit/s e H3 seria refutada por construção.
3. Comparar com `qos_medidor.py comparar` (tabela e Markdown).
4. Registrar `tc -s class show` e `tc -s qdisc show` antes/depois (evidência dos contadores reais).
5. **H4:** nas medições com classes o interativo é desprezível (sondas de 32 bytes); ler a vazão do volume e conferir se passa da **garantia (6 Mbit/s)** rumo ao **teto (18 Mbit/s)**.
6. **T-EXT-02 (falha controlada, correção e reteste):**
   a. *Entrada inválida recusada:* tentar aplicar classes com a soma das garantias maior que o enlace; o console recusa antes
      de chamar o agente e nada muda no `tc` (conferir `tc qdisc show`).
   b. *Reversão automática:* aplicar uma política válida e **não confirmar**; ao fim da janela o **agente** reverte sozinho e o
      console passa a mostrar a versão anterior como atual (o estado da versão vira "revertida").
   c. *Proteção do acesso:* a política enviada sem filtro para 22/8443 recebe esses filtros de volta na classe mais favorecida
      (conferir em `tc filter show`).
   d. *Reteste:* aplicar de novo e **confirmar**; repetir a medição e registrar.

## 4. Comandos equivalentes (fora do console) e o que esperar

No Debian, como root (a interface é `enp0s8` neste ambiente; confirme com `ip -br addr`):

| Comando | Resultado esperado |
|---|---|
| `tc qdisc show dev enp0s8` | com política **classes**: `qdisc htb 1: root … default <classe padrão>` e uma `fq_codel` por classe; com **fila única**: `htb` + uma folha `pfifo limit 1000`; sem política: `noqueue` ou `fq_codel`/`pfifo_fast` padrão |
| `tc -s class show dev enp0s8` | uma linha `class htb 1:<n>` por classe com `rate`, `ceil`, `prio`; `Sent … bytes … dropped …` cresce durante a carga |
| `tc filter show dev enp0s8` | filtros `u32` por `sport` (5301 → classe volume; 5302/5303 e 53 → prioritária; 22 e 8443 → prioritária, protegidos) |
| `tc qdisc del dev enp0s8 root` | volta ao padrão do kernel (só em emergência; o console faz isso por "remover política") |

## 5. Segurança e limites do serviço

- Nomes de classe `^[a-z][a-z0-9_-]{0,19}$`; no máximo 8 classes e 8 filtros; enlace entre 2.000 e 1.000.000 kbit/s; soma das
  garantias não pode exceder o enlace; protocolos e portas validados no console **e** no agente.
- O console nunca monta linha de comando: o agente só aceita a política estruturada e **monta os argumentos do `tc` em lista**
  (sem shell). Ver ADR-001 e ADR-005.
- Só o perfil **administrador** tem `gerir_qos`; leitor e operador veem o estado, mas a escrita é negada no backend e auditada.

## 6. Resultados do experimento

> Ambiente: 09/12/2026, console `0a8d4e4`, enlace 20000 kbit/s, 4 fluxos de volume, fase com carga de 30 s (e 8 s sem carga), Debian (2 GiB de RAM) e Ubuntu no mesmo host VirtualBox 7.2.8; memória e vCPUs conforme `docs/02-infraestrutura.md`. Os `.json` das medições estão em `evidencias/qos/`.

**Tabela 1 — linha de base (fila única) × classes, com o enlace cheio (mediana das 3 repetições)**

| Métrica | A: fila única | B: classes | B ÷ A |
|---|---:|---:|---:|
| Interativo TCP · mediana (ms) | 73,91 | 0,27 | 0,004× |
| Interativo TCP · p95 (ms) | 88,86 | 0,49 | 0,006× |
| Interativo TCP · p99 (ms) | 89,49 | 0,62 | 0,007× |
| Interativo TCP · perda (%) | 0 | 0 | — |
| Interativo UDP · mediana (ms) | 73,76 | 0,28 | 0,004× |
| Interativo UDP · p95 (ms) | 87,95 | 0,54 | 0,006× |
| Interativo UDP · p99 (ms) | 89,24 | 0,97 | 0,011× |
| Interativo UDP · perda (%) | 0 | 0 | — |
| Volume · vazão (Mbit/s) | 19,11 | 17,2 | 0,90× |

**Tabela 2 — H4 (redistribuição):** vazão do volume com classes (interativo desprezível): **17,2 Mbit/s** (garantia 6, teto 18).

**Tabela 3 — hipóteses**

| Hipótese | Confirmada? | Observação |
|---|---|---|
| H1 latência sobe com fila única | Sim | Mediana TCP de 73,91 ms com o enlace cheio, contra 0,35 ms sem carga (`classes-1`, fase `sem_carga`). |
| H2 p95 com classes ≤ 3× o enlace livre | Sim | p95 com classes 0,49 ms (TCP) e 0,54 ms (UDP), contra 0,47 e 0,59 ms sem carga em `classes-1`: cerca de 1,04× e 0,92×. |
| H3 vazão do volume ≥ 70 % | Sim | 17,2 Mbit/s: 90 % da fila única (19,11) e 86 % do enlace de 20 Mbit/s. |
| H4 volume passa da garantia quando o interativo está parado | Sim | 17,2 Mbit/s, acima da garantia de 6 Mbit/s e abaixo do teto de 18. |

O reteste depois da reversão automática está em `evidencias/qos/classes-reteste.json`.

## 7. Limites da medição (ameaças à validade)

- **Rede virtual:** a rede interna do VirtualBox não tem velocidade de enlace real; o gargalo de 20 Mbit/s é **imposto pelo HTB**.
  O experimento mede a política, não uma rede física.
- **Só o sentido Debian → Ubuntu é moldado** (saída do servidor). Pacotes do Ubuntu para o Debian não passam pelo HTB.
- **CPU e relógio das VMs** (e o medidor em Python) adicionam ruído de alguns milissegundos; por isso 3 repetições e percentis.
- **Um único host físico**: não comprova comportamento em hardware de rede real, nem escala para muitos clientes.
- O medidor usa tráfego sintético; aplicações reais podem se comportar de outra forma.
