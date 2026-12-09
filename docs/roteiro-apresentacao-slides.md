# Roteiro de apresentação, slide a slide

> Acompanha o deck **"Console integrado e laboratório virtual — N2"** (16 slides). O mesmo texto de fala está nas **notas do apresentador** de cada slide.
> A demonstração tem **no máximo 10 minutos** e segue a distribuição do enunciado. Os slides 4, 7, 15 e 16 são de **apoio**: não entram no cronômetro dos 10 minutos.
> O ambiente do laboratório deve ser **solicitado no segundo zero**, antes de começar a falar (ver `docs/roteiro-demo.md`).

## Antes de apresentar: três campos para preencher

| Slide | Campo | Como preencher |
|---|---|---|
| 10 (QoS: o que foi medido) | `[medir]` e `[confirmada?]` | Números **reais** do experimento (`qos_medidor.py comparar`). Sem medição, apresente o slide como protocolo e diga isso. **Nunca** coloque valor esperado. |
| 13 (Repositório) | `[colar o resultado de git rev-parse HEAD]` | Depois de criar e enviar a tag: `git tag -a entrega-final-n2 -m "Versao apresentada na avaliacao"`, `git push origin entrega-final-n2`, `git rev-parse HEAD`. |
| 12, 14 e 16 | "301 testes" | Conferir que o número é o da **última** execução da suíte (`evidencias/suite-automatica-clone-limpo.txt`). |

## Mapa de tempo (≤ 10 min)

| Tempo | Bloco | Slides | Tela principal |
|---|---|---|---|
| 0:00 a 0:10 | Disparar o ambiente | 1 | console: Laboratório → Solicitar |
| 0:10 a 1:00 | Problema e arquitetura | 2, 3 | slides |
| 1:00 a 2:10 | DNS | 5 | console + terminal do Ubuntu |
| 2:10 a 3:00 | DHCP | 6 | console + terminal do Ubuntu |
| 3:00 a 6:00 | Laboratório virtual | 8 (7 de apoio) | console: Laboratório e Remmina |
| 6:00 a 8:00 | Serviço exclusivo (QoS) | 9, 10 | slides + página QoS |
| 8:00 a 9:00 | Autorização, auditoria, recuperação | 11 | janela do leitor1, Auditoria, DNS |
| 9:00 a 10:00 | Repositório, testes e limites | 12, 13, 14 | GitHub (tag) + slides |
| depois | Perguntas | 15, 16 (4 e 7 se pedirem) | slides de consulta |

## Slide a slide

### Slide 1 — Console integrado de serviços e laboratório virtual

**Quando:** 0:00 a 0:10 — antes de falar, dispare o ambiente no console

**O que está na tela:**

- REDES DE COMPUTADORES II · N2 · PROJETO FINAL
- Operar DNS, DHCP e QoS pelo navegador e entregar desktops Linux sob demanda, com autorização, auditoria e recuperação.
- DNS · BIND9
- DHCP · Kea
- Desktops sob demanda · VirtualBox
- QoS · tc/HTB

**O que falar:**

> Abertura (≈10 s). Vou apresentar o console que construí para operar os serviços de rede de uma empresa fictícia e entregar desktops Linux sob demanda. São quatro peças: DNS, DHCP, o laboratório virtual e um serviço exclusivo de QoS. Antes de falar, já disparei a criação de um ambiente no laboratório: ele leva alguns minutos e vai ficar pronto enquanto eu apresento o resto.

### Slide 2 — Operar sem abrir o servidor

**Quando:** 0:10 a 0:30

**O que está na tela:**

- PROBLEMA E OBJETIVO
- O PROBLEMA
- Administração manual e arriscada
- Editar zona DNS e faixa DHCP à mão exige acesso root. Um erro de sintaxe derruba o serviço e ninguém sabe quem mudou o quê.
- O OBJETIVO
- Um console web como único plano de controle
- DNS, DHCP e QoS operados pelo navegador, e desktops Linux entregues sob demanda, cada um com dono, cota e prazo.
- A RESTRIÇÃO
- Um único host físico
- Um Windows com 9,8 GiB de RAM. Cabem 2 ambientes ao mesmo tempo, então o sistema recusa o que não cabe.
- Critério de sucesso: tudo pelo navegador, com autorização no backend, auditoria completa e recuperação depois de falhas.

**O que falar:**

> Tempo: 20 s. A empresa fictícia empresa.test precisa operar DNS e DHCP e entregar desktops de laboratório. Fazer isso na mão exige root no servidor: um erro de sintaxe derruba o serviço e não fica registro de quem mexeu. O objetivo foi construir um console web como único plano de controle. A restrição é real: o host é um Windows com 9,8 GiB de RAM, então só cabem dois ambientes ao mesmo tempo, e o sistema recusa o que não cabe. Termine com o critério de sucesso e passe para a arquitetura.

### Slide 3 — Um console, dois agentes

**Quando:** 0:30 a 1:00

**O que está na tela:**

- ARQUITETURA
- Ubuntu-Cliente
- 192.168.100.20
- Navegador
- Usa o console em HTTPS e abre o desktop por RDP
- dig · qos_medidor
- Provas de DNS e de QoS feitas pelo cliente
- HTTPS 8443 rede interna lab
- Debian-Servidor
- 192.168.100.10 · 192.168.56.10
- Console Django
- API, tarefas e auditoria
- console-agente (root)
- Socket Unix, lista fechada
- BIND9 · Kea · tc/HTB
- DNS, DHCP e QoS reais
- HTTP assinado (HMAC) rede host-only
- Host Windows
- VirtualBox · 192.168.56.1
- Agente do laboratório
- Único que executa o VBoxManage
- Clones LAB-*
- Xfce + xrdp; o cliente entra por RDP 3389
- Nenhum agente executa texto livre: só operações nomeadas, com parâmetros validados.

**O que falar:**

> Tempo: 35 s. Aponte da esquerda para a direita. O Ubuntu-Cliente é onde o usuário trabalha: ele enxerga o console por HTTPS e os desktops por RDP. O Debian-Servidor guarda o console Django, o agente root e os serviços reais, BIND9, Kea e tc. O agente root escuta num socket Unix, confere quem chamou e só aceita uma lista fechada de operações. O host Windows tem o agente do laboratório: ele é o único que executa o VBoxManage e só aceita chamadas assinadas com HMAC, vindas do Debian pela rede host-only. Os clones LAB ficam na rede interna, e o cliente entra neles direto por RDP. Frase de fechamento: cada camada confia no mínimo possível da camada vizinha.

### Slide 4 — Toda ação vira tarefa, com prova e trilha

**Quando:** apoio — pule na demonstração de 10 min

**O que está na tela:**

- COMO UMA AÇÃO PERCORRE O SISTEMA
- 1
- Pedido
- POST com CSRF, por HTTPS, de uma sessão autenticada.
- 2
- Autorização
- O backend confere o perfil. Esconder o botão não basta.
- 3
- Tarefa
- Gravada com chave de idempotência e recurso exclusivo.
- 4
- Agente
- Executa uma operação nomeada, com parâmetros validados.
- 5
- Prova e registro
- Confirma no serviço real e audita com ID de correlação.
- Por que tarefa persistente
- Se o console cair no meio, a tarefa continua visível. Resultado incerto vira “desconhecido” e é reconciliado, nunca “sucesso”.
- Por que agente de lista fechada
- O console não roda como root. Comprometer a camada web não entrega um shell no servidor.
- Por que auditoria append-only
- Um gatilho no banco bloqueia alterar e apagar registros. A trilha serve de prova.

**O que falar:**

> Slide de apoio. Na demonstração de 10 minutos, pule este slide ou use só a frase final. Tempo, se usado: 25 s. Explique o caminho de uma ação qualquer, como criar um registro DNS: o navegador envia o pedido com CSRF; o backend confere o perfil, porque esconder o botão não protege nada; a ação vira uma tarefa gravada, com chave de idempotência, para não executar duas vezes e para não haver duas tarefas disputando o mesmo recurso; o agente executa só uma operação nomeada; e o console confirma no serviço real antes de dizer que deu certo. Tudo isso entra na auditoria com um ID de correlação que liga pedido, tarefa e resultado. Frase final: cada mudança tem dono, resultado e trilha.

### Slide 5 — DNS com BIND9: validar, aplicar, conferir

**Quando:** 1:00 a 2:10 (tela do console + terminal do Ubuntu)

**O que está na tela:**

- DNS
- O QUE FOI FEITO
- Zona empresa.test pelo painel
- Registros A, CNAME, MX e PTR, zona reversa, histórico de versões e restauração. Recursão só para a rede do laboratório.
- POR QUÊ
- Erro de digitação não derruba a rede
- BIND9 é um servidor autoritativo de verdade, e a zona em arquivo é auditável e reproduzível.
- COMO
- Cinco etapas, com reversão
- 1. O console valida nome, tipo e IP (só da rede do laboratório). 2. Gera a zona com serial maior. 3. O agente roda named-checkzone, troca o arquivo e faz rndc reload. 4. O console consulta o servidor e confere o serial novo. 5. Se a conferência falha, volta à zona anterior.
- Testes T-DNS-01 e T-DNS-02: dig no Ubuntu devolve o IP criado; IP fora da rede é recusado e a zona anterior continua valendo.

**O que falar:**

> Tempo na demonstração: 70 s, com a tela do console aberta; este slide serve de apoio. Mostre o ciclo: primeiro crie o registro demo, tipo A, 192.168.100.88, no painel. Explique que o console não confia no próprio comando: ele valida a entrada, gera a zona com serial maior, o agente confere com named-checkzone antes de trocar o arquivo e recarrega o BIND com rndc. Depois o console pergunta ao servidor e só então diz que deu certo. No terminal do Ubuntu, rode dig +short @192.168.100.10 demo.empresa.test e mostre o IP. Em seguida tente criar um registro com IP 10.0.0.5: o console recusa, e a zona anterior continua valendo. Por fim, mostre a aba de versões: cada mudança é uma versão, e restaurar cria uma nova versão com o conteúdo antigo. Se alguém perguntar pelo que ficou de fora: não há DNSSEC nem transferência de zona.

### Slide 6 — DHCP com Kea: faixa, reservas e concessões

**Quando:** 2:10 a 3:00 (tela do console + terminal do Ubuntu)

**O que está na tela:**

- DHCP
- O QUE FOI FEITO
- Kea DHCPv4 na rede interna
- Faixa .100 a .150, validade de 1 hora, DNS e domínio entregues, reservas por MAC. O Ubuntu-Cliente passou a usar DHCP e manteve o IP .20 por reserva.
- POR QUÊ
- Clones sem configuração manual
- Cada desktop do laboratório precisa de endereço sozinho, e o console precisa descobrir o IP dele. Sem opção de roteador, os desktops não saem para a Internet.
- COMO
- Configuração gerada e testada
- O agente gera o kea-dhcp4.conf da versão atual, valida com kea-dhcp4 -t e reinicia o serviço. O console lê as concessões do arquivo do Kea. Reserva com IP ou MAC repetido é recusada antes de chegar ao servidor.
- Testes T-DHCP-01 e T-DHCP-02: o Ubuntu recebe do servidor 192.168.100.10; reserva criada aparece, e conflito é recusado.

**O que falar:**

> Tempo na demonstração: 50 s. Abra a página DHCP e mostre as concessões: a linha do Ubuntu-Cliente com 192.168.100.20, que é uma reserva, e a do clone novo, se já tiver ligado. No terminal do Ubuntu, rode bash ~/para-ubuntu/ubuntu-rede.sh estado e aponte três coisas: o servidor DHCP que respondeu é o 192.168.100.10, o DNS recebido é o mesmo, e o endereço continua .20. A frase central: o cliente recebe do nosso servidor, com o mesmo IP, por reserva. Diga também que o Kea não anuncia roteador, então os desktops do laboratório não saem para a Internet, e que toda alteração passa por kea-dhcp4 -t antes de entrar em vigor. Limite honesto: não há failover; reiniciar o Kea interrompe novas concessões por alguns segundos.

### Slide 7 — Do pedido ao desktop, em seis etapas

**Quando:** apoio dentro de 3:00 a 6:00 (a demonstração é feita no console)

**O que está na tela:**

- LABORATÓRIO VIRTUAL SOB DEMANDA
- 1
- Admissão
- Confere cota, capacidade e memória livre real do host.
- 2
- Clone
- Copia a BASE-LINUX-v1 e marca a VM com dono e operação.
- 3
- Identidade
- MAC novo, vCPU e RAM do perfil; hostname e senha no serial DMI.
- 4
- Primeiro boot
- O convidado valida os campos e cria o usuário.
- 5
- Prontidão
- Espera a concessão DHCP e o handshake RDP.
- 6
- Disponível
- Senha derivada, visível só ao dono; credencial inicial apagada.
- Clone completo da base
- Isola a base de corrupção e funciona sem Internet.
- Identidade pelo serial DMI
- O VirtualBox entrega o dado ao convidado, sem credencial no host.
- Pronto é desktop respondendo
- O sinal é o RDP do xrdp, não “VM ligada”.

**O que falar:**

> Tempo na demonstração: este slide é de apoio; o bloco de 3 minutos é feito na tela do console. Percorra as etapas. Um: a admissão reserva recursos antes de clonar, então não existe criação sem vaga. Dois: o agente do Windows clona a imagem-base BASE-LINUX-v1, que fica desligada e com checksum, e marca a VM com dono e operação. Três: configura MAC novo e o perfil, e grava hostname, usuário e senha no serial DMI da VM. Quatro: no primeiro boot, um serviço do convidado valida cada campo e cria o usuário. Cinco: o console só considera pronto quando o DHCP entrega o endereço e o xrdp responde ao handshake RDP. Seis: a senha é derivada por HMAC, aparece só para o dono e nunca é gravada. Frase de fechamento: a prova de pronto é o efeito, o desktop respondendo, e não o estado da VM. Se alguém perguntar o tempo, use o número que você mediu no ensaio, em geral de 2 a 7 minutos.

### Slide 8 — Cota, proteção e recuperação

**Quando:** dentro de 3:00 a 6:00 (cerca de 60 s)

**O que está na tela:**

- LABORATÓRIO VIRTUAL: LIMITES E PROTEÇÕES
- COTA
- 1 ambiente por usuário (administrador: 2) e 2 ao mesmo tempo no host.
- CAPACIDADE
- Mede a memória livre real do Windows antes de clonar. Leve: 1 vCPU, 1 GiB. Padrão: 2 vCPU, 2 GiB.
- CANAL
- Console para Windows em HTTP assinado: HMAC, timestamp, nonce de uso único e origem única.
- SENHA
- Derivada por HMAC e nunca gravada. Só o dono vê, e o acesso é auditado.
- EXCLUSÃO
- Só alcança VMs LAB-* com a marca do projeto, o UUID e o dono certos. A base fica protegida.
- FALHA
- Se o agente cai no meio, a tarefa vira “resultado desconhecido” e a reconciliação consulta o host.

**O que falar:**

> Tempo na demonstração: cerca de 60 s, dentro do bloco de 3 minutos do laboratório. Ao lado esquerdo estão os limites. A cota impede que um usuário monopolize o host; a capacidade usa a memória livre medida no Windows, não um número teórico, e por isso o sistema recusa com mensagem clara quando não cabe. O canal entre o console e o Windows é assinado com HMAC, com timestamp, nonce de uso único e origem única, então uma chamada gravada não pode ser repetida. Ao lado direito estão as proteções: a senha de cada desktop é derivada e nunca fica guardada; o dono a vê, e cada acesso entra na auditoria. Desligar e excluir só alcançam VMs cujo nome, marca e UUID pertencem àquela instância; a imagem-base e as outras VMs ficam intocadas. E se o agente do Windows cair no meio de uma criação, o console não inventa sucesso: marca resultado desconhecido e a reconciliação consulta o host antes de qualquer nova ação. Testes de referência: T-VDI-02, T-VDI-03 e T-VDI-04.

### Slide 9 — QoS: problema, política e método

**Quando:** 6:00 a 6:30, depois a página QoS do console

**O que está na tela:**

- SERVIÇO EXCLUSIVO: QoS E BANDA DINÂMICA
- O PROBLEMA
- A cópia grande atrasa o interativo
- Uma transferência grande enche a fila do enlace, e SSH, DNS e console esperam atrás dela: mais latência e perda.
- A POLÍTICA · HTB + FQ_CODEL
- Classes com garantia e teto
- Prioritária garante 4 Mbit/s, com SSH e console sempre nela. Volume garante 6 e vai até 18. A sobra é emprestada. Sem confirmar em 60 s, o agente reverte.
- O MÉTODO
- Fila única contra classes
- Enlace de 20 Mbit/s imposto pelo tc, no sentido Debian para Ubuntu, com 4 transferências. Três medições de cada, com mediana e p95.
- Hipóteses: H1 a fila única eleva o RTT · H2 classes mantêm o p95 perto do enlace livre · H3 o volume mantém 70% da vazão · H4 o volume passa da garantia quando o interativo para.

**O que falar:**

> Tempo na demonstração: 30 s, de 6:00 a 6:30, antes de ir à página QoS. O problema: numa rede compartilhada, uma cópia grande enche a fila e o tráfego interativo, como SSH, DNS e o próprio console, espera atrás dela. A solução do serviço exclusivo é política de classes no Linux: HTB com fq_codel. A classe prioritária tem 4 Mbit/s garantidos e carrega SSH e console sempre; o volume garante 6 e pode usar até 18, porque o que a prioritária não usa é emprestado. Isso é a banda dinâmica. A política nasce pendente: se ninguém confirmar em 60 segundos, o próprio agente reverte, então uma regra errada não prende o administrador fora. Método: o gargalo de 20 Mbit/s é imposto pelo tc na saída do Debian, com 4 transferências simultâneas; medi fila única e classes, três vezes cada, e comparo mediana, p95 e vazão. Deixe claro que H1 a H4 são hipóteses a confirmar, não resultados. Aviso de validação: a escolha deste serviço foi postada no Classroom e depende da validação do professor.

### Slide 10 — QoS: o que foi medido

**Quando:** 7:15 a 8:00

**O que está na tela:**

- SERVIÇO EXCLUSIVO: RESULTADOS
- Métrica (mediana de 3 medições)
- Fila única
- Classes
- Interativo TCP · mediana (ms)
- [medir]
- [medir]
- Interativo TCP · p95 (ms)
- [medir]
- [medir]
- Interativo TCP · perda (%)
- [medir]
- [medir]
- Interativo UDP · p95 (ms)
- [medir]
- [medir]
- Volume · vazão (Mbit/s)
- [medir]
- [medir]
- Hipótese
- Resultado
- H1 fila única eleva o RTT
- [confirmada?]
- H2 p95 com classes perto do livre
- [confirmada?]
- H3 volume mantém 70% da vazão
- [confirmada?]
- H4 volume passa da garantia
- [confirmada?]
- Os campos entre colchetes recebem os números do experimento real, medidos com tools/qos_medidor.py. Enlace virtual: o gargalo é imposto pelo tc, só no sentido Debian para Ubuntu.

**O que falar:**

> ANTES DE APRESENTAR: preencha os campos entre colchetes com os números reais do seu experimento (arquivos fila_unica-1 a 3 e classes-1 a 3, e a tabela do comando comparar). Se não tiver medido, apresente este slide como protocolo e diga isso. Não preencha com valores esperados. Tempo na demonstração: 45 s, de 7:15 a 8:00. Mostre primeiro a coluna de fila única, depois a de classes, e leia só o que importa: a mediana e o p95 do interativo e a vazão do volume. Conclua cada hipótese com o que a medição mostrou, inclusive quando refuta: se H3 não se confirmar, explique por quê. Deixe os limites à vista: a rede é virtual, o gargalo de 20 Mbit/s é imposto pelo tc, só o sentido Debian para Ubuntu é moldado, e o medidor em Python adiciona ruído de alguns milissegundos. Referências: T-EXT-01 para a medição, T-EXT-02 para a falha controlada, com a reversão automática depois de 60 segundos sem confirmação.

### Slide 11 — Quem pode, o que ficou registrado, como volta

**Quando:** 8:00 a 9:00 (janela do leitor1, Auditoria, DNS)

**O que está na tela:**

- AUTORIZAÇÃO, AUDITORIA E RECUPERAÇÃO
- AUTORIZAÇÃO
- Três perfis, checados no backend
- Leitor só consulta. Operador gerencia DNS, DHCP e laboratório. Administrador também gerencia QoS e usuários. Negado vira 403 e entra na auditoria. Cinco falhas de login bloqueiam por 15 minutos.
- AUDITORIA
- Trilha que ninguém edita
- Um gatilho no banco impede alterar ou apagar eventos. Cada evento guarda autor, ação, resultado e um ID de correlação que liga pedido, tarefa e resultado.
- RECUPERAÇÃO
- Voltar atrás sem improviso
- DNS, DHCP e QoS são versionados, e restaurar cria uma nova versão. O QoS reverte sozinho em 60 s sem confirmação. Resultado desconhecido é reconciliado com o serviço real.
- Testes T-SEG (leitor tenta escrever e é recusado) e T-AUD (a trilha continua consultável depois de sair e entrar).

**O que falar:**

> Tempo na demonstração: 60 s, de 8:00 a 9:00. Faça três gestos curtos. Um: abra a janela anônima já logada como leitor1 e tente criar um registro DNS ou aplicar QoS; o backend responde 403, o que prova que a autorização não depende de esconder botão. Dois: na página Auditoria, mostre o evento dessa tentativa negada e o evento do registro DNS que você criou antes, cada um com autor, resultado e ID de correlação; diga que a trilha não pode ser editada porque um gatilho no banco bloqueia alterar e apagar. Três: na página DNS, restaure a versão anterior e mostre que isso cria uma nova versão, em vez de apagar a história. Se sobrar tempo, cite a reversão automática do QoS, que desfaz a política em 60 segundos sem confirmação, e o bloqueio de login depois de cinco falhas. Fecho: o sistema não só faz, ele prova o que fez e sabe voltar atrás.

### Slide 12 — Três níveis de prova, ditos como são

**Quando:** 9:00 a 9:15

**O que está na tela:**

- TESTES E EVIDÊNCIAS
- NÍVEL A · AUTOMÁTICO
- 301
- testes, com simuladores
- Rodam o código real dos agentes por socket e HTTP, mas systemctl, named, kea, tc e VBoxManage são simulados.
- NÍVEL B · AMBIENTE REAL
- Autotestes nas máquinas
- autoteste_dns, autoteste_dhcp e autoteste_qos no Debian, diagnóstico do agente no VirtualBox real e verificadores de aceitação.
- NÍVEL C · MANUAL
- Testes T-* com evidência
- Executados no ambiente real, com versão, ambiente, ação e resultado em evidencias/. O que não consta lá não foi comprovado.
- T-BASE · T-DNS-01/02 · T-DHCP-01/02 · T-EXT-01/02 · T-VDI-01 a 04 · T-SEG · T-AUD · T-DEP, ligados aos requisitos na matriz de rastreabilidade.

**O que falar:**

> Tempo na demonstração: 15 s, de 9:00 a 9:15. Seja franco sobre os níveis. O nível A são 301 testes automáticos que passam, mas que usam simuladores para systemctl, named, kea, tc e VBoxManage; eles provam a lógica, a autorização e a recuperação, e rodam o código real dos agentes, mas não provam que o BIND ou o VirtualBox reais se comportam assim. O nível B são os autotestes que rodam nas máquinas de verdade. O nível C são os testes manuais do enunciado, T-DNS, T-DHCP, T-EXT, T-VDI, T-SEG, T-AUD e T-DEP, cada um com um arquivo de evidência em evidencias/. Regra que eu adotei: o que não está registrado lá não foi comprovado, e eu não afirmo. A matriz de rastreabilidade liga cada requisito a um teste e a uma evidência. Antes de apresentar, confira que o número da primeira coluna é o da última execução da suíte.

### Slide 13 — O que foi entregue e onde está

**Quando:** 9:15 a 9:40 (página da tag no GitHub)

**O que está na tela:**

- REPOSITÓRIO E DOCUMENTAÇÃO
- REPOSITÓRIO
- Jota-Victor/console-redes-n2
- TAG DA ENTREGA
- entrega-final-n2
- COMMIT
- [colar o resultado de git rev-parse HEAD]
- IMPLANTAÇÃO
- Scripts idempotentes e passo a passo por seção; segredos fora do repositório.
- Documento
- Conteúdo
- 01 e 02
- Requisitos, casos de uso, topologia e portas
- 03
- Arquitetura, modelo de dados e contratos
- ADR-001 a 006
- Seis decisões, com alternativas e consequências
- 05
- Testes e matriz de rastreabilidade
- 06 e guia
- Operação, implantação e passo a passo
- evidencias/
- Versão, ambiente, ação e resultado

**O que falar:**

> ANTES DE APRESENTAR: troque o campo entre colchetes pelo hash real, depois de criar a tag. Comandos: git tag -a entrega-final-n2 -m "Versao apresentada na avaliacao", git push origin entrega-final-n2 e git rev-parse HEAD, e confira o hash na página da tag no GitHub. Tempo na demonstração: 25 s, de 9:15 a 9:40. Abra a página da tag no GitHub e mostre que a versão apresentada é exatamente a que está marcada. Aponte a documentação: requisitos e infraestrutura, a arquitetura com o modelo de dados e os contratos, seis decisões de arquitetura com alternativas e consequências, a matriz de rastreabilidade que liga requisito, teste e evidência, e o guia de operação para reproduzir a implantação em outra máquina. Diga que nenhum segredo está no repositório: o segredo do agente do Windows é gerado na própria máquina e a senha de cada desktop é derivada e nunca guardada. Antes de apresentar, confirme que o professor já tem acesso de leitura ao repositório.

### Slide 14 — O que o sistema não faz ou não provou

**Quando:** 9:40 a 10:00

**O que está na tela:**

- LIMITES DECLARADOS
- UM ÚNICO HOST
- Um Windows com 9,8 GiB: no máximo 2 ambientes ao mesmo tempo e 1 por usuário. Sem alta disponibilidade.
- TEMPO DE CRIAÇÃO
- Leva minutos: clone, boot e xrdp, com prazo de 420 s. A demonstração usa um ambiente pré-criado como plano B.
- QoS EM REDE VIRTUAL
- O gargalo de 20 Mbit/s é imposto pelo tc, só no sentido Debian para Ubuntu.
- FORA DO ESCOPO
- Sem QoS das sessões do laboratório, sem DNSSEC, sem transferência de zona e sem failover do Kea.
- SIMULADORES
- Os 301 testes automáticos usam simuladores e não substituem os testes no ambiente real.
- EVIDÊNCIAS
- O que não consta em evidencias/ não foi comprovado, e por isso não é afirmado.

**O que falar:**

> Tempo na demonstração: 20 s, de 9:40 a 10:00. Este é o slide da honestidade técnica, e vale pontos. Leia os limites sem se desculpar. Um host físico só: nove vírgula oito gigabytes de RAM, então no máximo dois ambientes ao mesmo tempo e um por usuário, sem alta disponibilidade. Criar um ambiente leva minutos, e por isso a demonstração começa no segundo zero e tem um ambiente pré-criado como plano B. O QoS foi medido numa rede virtual: o gargalo é imposto pelo tc, só no sentido Debian para Ubuntu. Ficaram de fora o QoS das sessões do laboratório, DNSSEC, transferência de zona e failover do Kea. Os 301 testes automáticos usam simuladores. E a regra final: o que não está registrado em evidencias/ não foi comprovado, e não estou afirmando. Se perguntarem pela validação do serviço exclusivo, diga que a escolha foi registrada no Classroom e aguarda a validação do professor, ou informe a data da validação, se já tiver recebido.

### Slide 15 — O que foi feito, por quê e como

**Quando:** depois dos 10 min, ou para perguntas

**O que está na tela:**

- RESUMO FINAL · SERVIÇOS
- Serviço
- O que foi feito
- Por quê
- Como
- Console web (Django)
- Painel único com login, perfis e uma página por serviço.
- Operar tudo sem dar acesso ao servidor.
- HTTPS 8443, SQLite; pede aos agentes, nunca executa comando.
- DNS (BIND9)
- Zona empresa.test direta e reversa, com versões e restauração.
- Erro de digitação não pode derrubar o DNS.
- Valida, gera zona com serial maior, named-checkzone, rndc reload e consulta ao servidor.
- DHCP (Kea)
- Faixa .100 a .150, reservas por MAC e concessões na tela.
- Clones recebem endereço sozinhos; o Ubuntu mantém o .20.
- Configuração gerada e testada com kea-dhcp4 -t; concessões lidas do arquivo do Kea.
- Laboratório virtual
- Desktops Linux sob demanda, com cota, dono e senha própria.
- Entregar ambiente de prática sem acesso ao host.
- O agente do Windows clona a base, grava identidade no DMI e espera DHCP e RDP.
- QoS (tc HTB)
- Classes com garantia e teto, e medidor comparativo.
- O interativo não espera atrás de cópia grande.
- HTB com fq_codel; reverte em 60 s sem confirmação; medidor registra p95 e vazão.

**O que falar:**

> Slide de fechamento, com o que foi feito, por quê e como em cada serviço. Tempo: 60 s se usado como resumo; também serve como slide de consulta para perguntas. Leia por linha. Console: é o plano de controle único; roda em HTTPS, guarda tudo em SQLite e nunca executa comando, só pede aos agentes. DNS: BIND9 com zona direta e reversa; o motivo é que um erro de digitação não pode derrubar o DNS da empresa, e por isso cada mudança é validada, aplicada e conferida no servidor. DHCP: Kea com faixa de .100 a .150 e reservas; o motivo é que os clones precisam de endereço sozinhos, e o método é gerar a configuração e testá-la com kea-dhcp4 -t antes de aplicar. Laboratório: desktops sob demanda com cota, dono e senha própria; o agente do Windows clona a base, grava a identidade no serial DMI e espera DHCP e RDP. QoS: classes HTB com garantia e teto; o motivo é proteger o tráfego interativo, e o método inclui reversão automática e um medidor que compara fila única com classes. Se o tempo estiver curto, fale só o nome de cada serviço e o motivo.

### Slide 16 — Como o sistema se mantém confiável

**Quando:** depois dos 10 min, ou para perguntas

**O que está na tela:**

- RESUMO FINAL · PROCESSOS
- Processo
- O que foi feito
- Por quê
- Como
- Autorização
- Três perfis: leitor, operador e administrador.
- Esconder o botão não protege nada.
- Checagem refeita no backend em toda rota; negado vira 403 auditado.
- Auditoria
- Trilha de quem fez o quê, com o resultado.
- Provar o que aconteceu, inclusive tentativas negadas.
- Gatilho no banco bloqueia alterar e apagar; ID de correlação liga tudo.
- Tarefas e idempotência
- Toda ação longa vira tarefa persistente.
- Não duplicar VM nem ter ações disputando o mesmo recurso.
- Chave de idempotência e recurso exclusivo imposto pelo banco.
- Recuperação
- Versões, reversão automática e reconciliação.
- Falha no meio não pode quebrar nem mentir.
- Restaurar cria nova versão; resultado desconhecido consulta o serviço real.
- Testes e implantação
- 301 testes com simuladores, autotestes e roteiro manual T-*.
- Mostrar o que foi provado e o que não foi.
- Níveis A, B e C; scripts idempotentes; segredos fora do repositório.

**O que falar:**

> Último slide de conteúdo; use como encerramento e como slide de consulta. Tempo: 45 s se usado. Autorização: três perfis, com a checagem refeita no backend em toda rota; o motivo é que esconder um botão não protege nada. Auditoria: uma trilha de quem fez o quê e com qual resultado, incluindo tentativas negadas, protegida por um gatilho no banco; o ID de correlação liga pedido, tarefa e resultado. Tarefas e idempotência: toda ação longa vira tarefa persistente, com chave de idempotência e recurso exclusivo imposto pelo banco, para não duplicar VM nem ter duas ações disputando o mesmo recurso. Recuperação: versões, reversão automática e reconciliação; quando o resultado é desconhecido, o sistema consulta o serviço real antes de agir. Testes e implantação: 301 testes com simuladores, autotestes no ambiente real e o roteiro manual T-*, em três níveis declarados, com scripts de implantação idempotentes e segredos fora do repositório. Encerre agradecendo e abrindo para perguntas.

