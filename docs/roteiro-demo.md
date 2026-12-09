# Roteiro da demonstração (≤ 10 minutos)

> Segue a distribuição do enunciado: **1 min** problema e arquitetura · **2 min** DNS + DHCP · **3 min** laboratório virtual · **2 min** serviço exclusivo ·
> **1 min** autorização, auditoria e recuperação · **1 min** repositório, documentação e limites.
> Regra de ouro: **a criação do ambiente começa no segundo 0** — ela leva alguns minutos e roda enquanto você fala dos outros blocos.
> **Só mostre o que foi de fato executado.** O que não rodou na demonstração é mostrado como **evidência registrada** (e dito assim).

## 0. Antes de começar (faça 30 min antes; 5 min de conferência)

| # | Conferir | Como | Esperado |
|---|---|---|---|
| 1 | VMs ligadas e agente do Windows ativo | `& $vb list runningvms` · `Get-ScheduledTask N2-Lab-Agente` | `Debian-Servidor` e `Ubuntu-Cliente`; tarefa `Running` |
| 2 | Console e agentes | 🐧 `systemctl is-active console console-agente named kea-dhcp4-server` | 4 × `active` |
| 3 | Agente do host alcançável | página **Laboratório** | sem aviso de "indisponível"; capacidade e memória livre mostradas |
| 4 | **Memória do Windows** | fechar navegador pesado, Teams, jogos; Gerenciador de Tarefas | **≥ 2,5 GiB livres** (cada ambiente leve reserva 1 GiB; senão a admissão recusa por capacidade — o que é um comportamento correto, mas não ajuda na demo) |
| 5 | **Ambiente pré-criado** (plano B) | como **`operador1`**, criar 1 ambiente **leve** e esperar *disponível* | instância `operador1` disponível; Remmina já configurado e **testado** |
| 6 | Ambiente **da demo** livre | `admin` **não** pode ter instâncias ativas além de 1 (limite do admin = 2; capacidade total = 2) | a demo cria **1** ambiente como `admin` → total 2 |
| 7 | Terminal do Ubuntu preparado | digitar **antes** os comandos da seção 5 e deixá-los no histórico (↑) — o Ubuntu não aceita colar | comandos prontos |
| 8 | Navegador do Ubuntu | abas na ordem: **Laboratório**, **DNS**, **DHCP**, **QoS**, **Auditoria**, **GitHub (tag)**; segunda janela **anônima** já logada como `leitor1` | tudo logado |
| 9 | Política de QoS | estado "classes" **ativo e confirmado** (ou "sem política"; a demo aplica ao vivo) | página QoS carrega |
| 10 | DNS/DHCP | versão atual conhecida (anote o número) para o botão **Restaurar** do bloco 5 | — |
| 11 | Slides | abrir o deck na capa (slide 1); a arquitetura é o slide 3 — roteiro de cada slide em `docs/roteiro-apresentacao-slides.md` | — |
| 12 | Cronômetro | celular ou relógio à vista | — |

**Se qualquer item de 1 a 5 falhar, resolva antes** (guia, apêndice A). Não comece a demo com um item vermelho.

## 1. Linha do tempo

| Tempo | Bloco | Tela | Ação |
|---|---|---|---|
| **0:00** | Início | Laboratório | **Solicitar** ambiente leve (como `admin`) — 10 s, depois volta aos slides |
| 0:10 – 1:00 | **1. Problema e arquitetura** | slides 2 e 3 | falar |
| 1:00 – 2:10 | **2a. DNS** | DNS + terminal | criar registro, `dig`, recusa de IP inválido |
| 2:10 – 3:00 | **2b. DHCP** | DHCP + terminal | concessões, reserva, servidor que respondeu |
| 3:00 – 6:00 | **3. Laboratório virtual** | Laboratório | estados, capacidade, cota, conexão, RDP, indicadores |
| 6:00 – 8:00 | **4. QoS** | QoS + slides 9 e 10 | política, `tc`, tabela medida |
| 8:00 – 9:00 | **5. Autorização, auditoria e recuperação** | janela do `leitor1`, Auditoria, DNS | 403, trilha com correlação, restaurar versão |
| 9:00 – 10:00 | **6. Repositório, docs e limites** | GitHub + slides 12 a 14 | tag, hash, testes, o que **não** foi provado |

## 2. Bloco a bloco

### 0:00 — disparar o ambiente (10 s, sem falar muito)

- **Faça:** Laboratório → Imagem `Linux Desktop…` · Perfil `leve` → **Solicitar…** → **Confirmar**.
- **Diga (uma frase):** *"Estou pedindo agora um desktop Linux sob demanda; ele é clonado e ligado em segundo plano enquanto eu apresento o resto."*
- **Por quê agora:** o clone + boot + xrdp leva de 2 a 7 minutos (mediu-se na seção 8 do guia: **anote aqui o seu tempo real: ____ s**).

### 0:10 – 1:00 — Problema e arquitetura (slides 2 e 3)

- **Diga:** *"Uma empresa precisa operar seus serviços de rede e entregar desktops de laboratório sem acesso direto ao servidor. O console web é o único plano de controle: ele valida, autoriza, audita e delega a dois agentes pequenos — um no Debian (root, lista fechada de operações) e um no Windows (único que fala com o VirtualBox). Nada executa texto livre."*
- **Aponte no diagrama:** Navegador → Console → agente root (socket Unix) → BIND9 / Kea / `tc`; Console → agente do host (HMAC, rede host-only) → VirtualBox → clones.
- **Frase de fechamento do bloco:** *"Cada mudança vira uma tarefa com resultado, versão e trilha de auditoria."*

### 1:00 – 2:10 — DNS (BIND9)

1. **DNS → Novo registro:** `demo` · `A` · `192.168.100.88` → **Criar…** → **Confirmar**. *"O console gera a zona, roda `named-checkzone` antes de trocar, aumenta o serial, recarrega e **consulta o servidor** para confirmar."*
2. **Ubuntu (terminal):** `dig +short @192.168.100.10 demo.empresa.test` → `192.168.100.88`. *"A prova é a resposta do servidor, não o arquivo."*
3. **Entrada inválida:** tentar `ruim` · `A` · `10.0.0.5` → **recusado** ("fora da rede do laboratório"). *"A zona anterior continua valendo."*
4. **Mostrar** a aba **Versões**: nova versão **atual**, anterior preservada.

### 2:10 – 3:00 — DHCP (Kea)

1. **DHCP → Concessões:** linha do Ubuntu (`192.168.100.20`, reserva) e, se já ligou, a do clone novo.
2. **Ubuntu:** `bash ~/para-ubuntu/ubuntu-rede.sh estado` → destacar `dhcp_server_identifier = 192.168.100.10`, DNS `192.168.100.10`, endereço `.20`. *"O cliente recebe do **nosso** servidor, com o mesmo IP por reserva."*
3. **Frase:** *"Sem opção de roteador: os desktops do laboratório não saem para a Internet. Cada alteração valida com `kea-dhcp4 -t` antes de entrar em vigor."*

### 3:00 – 6:00 — Laboratório virtual (peso maior)

1. **Laboratório (3:00):** mostrar a instância da demo. Se *disponível*: ótimo. Se ainda *aguardando o desktop*: **mostrar o progresso como funcionalidade** (estados, tempos, tarefa) e seguir com a instância pré-criada de `operador1` (**plano B** — dizer: *"esta já estava pronta; a outra termina em instantes"*).
2. **Capacidade e cota (≈ 3:30):** painel "Host físico e capacidade" (memória real livre, limite de instâncias). Tentar **Solicitar** de novo como `admin` até esgotar → **recusa por capacidade/cota** com mensagem clara. *"A admissão reserva recursos antes de clonar; não existe criação sem vaga."*
3. **Conexão (≈ 4:00):** **Conexão** → host, usuário e **senha** (derivada, **não gravada**, visível só ao dono, acesso auditado).
4. **RDP (≈ 4:15):** Remmina → conectar → no terminal do desktop: `hostname; nproc; free -m`. *"Hostname próprio (`lab-…`, não `cliente`), 1 vCPU e ~1 GiB: é o perfil leve, não o Ubuntu-Cliente."*
5. **Indicadores (≈ 5:00):** CPU/memória da instância **com a fonte** (medidos pelo host).
6. **Ciclo e proteção (≈ 5:20):** *"Desligar e excluir removem **apenas** a VM `LAB-…` daquela instância; a base `BASE-LINUX-v1` e as outras VMs são protegidas por nome, marca e UUID."* (não precisa executar; se sobrar tempo, **Desligar**.)
7. **Fechar:** *"Se o agente cair no meio de uma criação, a tarefa vira *resultado desconhecido* e a **reconciliação** consulta o host antes de qualquer nova ação — evidência T-VDI-03 no repositório."*

### 6:00 – 8:00 — Serviço exclusivo: QoS e banda dinâmica

1. **Slide 9 (30 s):** *"Problema: uma cópia grande enche a fila e o tráfego interativo espera. Hipótese: com classes HTB + fq_codel o p95 interativo fica perto do valor sem carga."*
2. **QoS (45 s):** mostrar a política **classes** em vigor: prioritária (garantia 4 Mbit/s), padrão, volume (garantia 6, teto 18) e a proteção de SSH/console. **Aplicar** ao vivo? Só se houver folga: *"A política nasce pendente; se ninguém confirmar em 60 s, o **agente** reverte sozinho."* (mostrar a faixa de confirmação).
3. **`tc` real (15 s):** no Debian ou na página (contadores): `tc -s class show dev enp0s8`.
4. **Resultado medido (45 s):** slide 10 com a **tabela comparativa registrada** (`evidencias/qos/comparacao-qos.md`): fila única × classes, mediana de 3 repetições. *"Estes números foram medidos antes da demo; dizer o que **confirmou** e o que **não confirmou** (H1–H4)."* Se alguma hipótese foi refutada, **diga**: é mais forte que esconder.

### 8:00 – 9:00 — Autorização, auditoria e recuperação

1. **Autorização (20 s):** janela anônima de `leitor1` → **DNS → criar**: botão ausente/recusa `403`; em seguida mostrar na **Auditoria** a tentativa negada. *"Mesmo chamando a API direto, o backend recusa: o teste de aceitação prova isso."*
2. **Auditoria (20 s):** Auditoria (admin) → filtrar `dns`/`lab`: usuário, recurso, ação, resultado, **correlação**. *"A mesma correlação aparece no log do agente (`journalctl -u console-agente`)."*
3. **Recuperação (20 s):** **DNS → Versões → Restaurar** a versão anterior à de `demo` → confirmar → Ubuntu: `dig +short @192.168.100.10 demo.empresa.test` → **vazio**. *"Toda configuração é versionada e reversível; falha na validação nunca derruba a versão em vigor."*

### 9:00 – 10:00 — Repositório, documentação e limites

1. **GitHub** na tag `entrega-final-n2`: ler **URL, tag e hash** (`git rev-parse HEAD`). Mostrar `README.md`, `docs/` (requisitos, infraestrutura, arquitetura, **6 ADRs**, testes e rastreabilidade, operação, guia de execução), `evidencias/`, `tools/`.
2. **Testes:** *"301 testes automáticos com simuladores — **isso é nível A**. O que valida o requisito é o nível C, manual, e está em `evidencias/` com versão, ambiente, ação e resultado."*
3. **Limites (diga em voz alta):** um único host físico (sem alta disponibilidade); no máximo **2 ambientes simultâneos** e **1 por usuário** (9,8 GiB de RAM); o clone leva **minutos** (disco do notebook); QoS medido em rede **virtual** (o gargalo de 20 Mbit/s é imposto pelo `tc`); só o sentido Debian→Ubuntu é moldado; **sessões efetivamente testadas: ____** (preencher com o número real).
4. **Encerrar:** *"Obrigado. Posso mostrar qualquer evidência ou o código de um componente."*

## 3. Planos B (decida antes, não durante)

| Problema na hora | Faça |
|---|---|
| Ambiente da demo não ficou *disponível* até 3:30 | Use a instância pré-criada de `operador1` (entre como `operador1` na outra janela); mostre o estado da nova como prova do fluxo |
| Admissão recusa por **capacidade** | É o comportamento correto: mostre a mensagem, **exclua** a pré-criada de `operador1` ou use o perfil leve e siga |
| Agente do host "indisponível" | Mostre o aviso (é requisito: o console **não** inventa VMs), use as evidências T-VDI e o vídeo/captura do RDP; religue com `Start-ScheduledTask N2-Lab-Agente` e siga |
| RDP não conecta | Mostre `ping`/`ss` do IP e os dados de conexão; use o túnel do Windows (`ssh -L 3390:IP:3389 …` + `mstsc /v:127.0.0.1:3390`) |
| `dig` não responde | Mostre o botão **Consultar** da página DNS (a mesma consulta, feita pelo console) e `systemctl status named` |
| QoS travou o acesso | Janela da VM Debian: `tc qdisc del dev enp0s8 root` (a reversão automática age em 60 s) |
| Estourou o tempo | Corte o bloco 4 (QoS) para o **slide 10 (resultados)** e mantenha os blocos 5 e 6 — o enunciado cobra autorização, auditoria e limites |

## 4. Perguntas prováveis (resposta curta)

| Pergunta | Resposta |
|---|---|
| Por que dois agentes? | Privilégio mínimo: o agente root do Debian só conhece operações nomeadas; o do Windows é o **único** executor do VBoxManage. O console nunca recebe privilégio nem executa texto livre. |
| Como evita criar a mesma VM duas vezes? | Chave de idempotência por solicitação + tarefa persistente com recurso **exclusivo** imposto pelo banco; "resultado desconhecido" exige reconciliação antes de repetir. |
| Onde está a senha do desktop? | Derivada por HMAC do segredo do console + código + dono; **não é gravada**; só o dono a vê; cada consulta é auditada. |
| O que acontece se faltar memória? | A admissão recusa **antes** de clonar (capacidade real do host, não só soma de cotas). |
| Mocks provam alguma coisa? | Provam lógica, autorização e recuperação; **não** provam o VirtualBox/BIND/Kea reais — por isso existem o diagnóstico no ambiente real (`--diagnostico`, `autoteste_*`) e os testes T-* manuais. |
| QoS melhorou? | Responder com a **tabela medida**, incluindo hipóteses refutadas. |
| E se o professor pedir ao vivo algo que não preparou? | Dizer o que está registrado e executar o comando equivalente do guia, sem inventar resultado. |
