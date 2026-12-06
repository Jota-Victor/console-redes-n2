# Guia de execução por seções — terminar o laboratório

> Este guia leva do **pacote entregue** até a **tag `entrega-final-n2`**. Cada seção diz **em qual máquina** rodar, traz **um comando por bloco** e o
> **resultado esperado**. Nada aqui é "supor que funcionou": cada seção termina com uma **conferência** e, quando for um teste do enunciado, com o
> comando que **grava a evidência**.
>
> **Etiquetas:** 🪟 **Windows** (PowerShell, usuário `jvito`) · 🐧 **Debian** (`root`) · 🖥️ **Ubuntu** (usuário `vboxuser`) · 🌐 **Navegador** (no Ubuntu).
> **Regras de ouro:** (1) **nenhum comando muda a rede do Debian sem você ter o console da VM aberto** (a janela do VirtualBox continua funcionando sem rede);
> (2) **cole** nos terminais do Windows (SSH para o Debian); no **Ubuntu digite** (por isso os comandos de lá são curtos e usam scripts);
> (3) se um resultado **não** for o esperado, **pare e me mande a saída** — não pule a seção.

**Tempo total estimado:** 3 a 4 horas (a maior parte é espera: clonar e preparar a imagem-base, e as medições do QoS).

| Seção | O que faz | Máquinas | Teste do enunciado |
|---|---|---|---|
| 0 | Preparar o terreno e conferir os pré-requisitos | Windows · Debian | — |
| 1 | Instalar o pacote no Debian, migrar o banco, subir agente e console | Windows · Debian | — |
| 2 | DNS (BIND9) | Debian · Ubuntu · Navegador | T-DNS-01 · T-DNS-02 |
| 3 | DHCP (Kea) e Ubuntu passando a usar DHCP | Debian · Ubuntu · Navegador | T-DHCP-01 · T-DHCP-02 |
| 4 | Placa host-only do Debian (canal console → Windows) | Windows · Debian | — |
| 5 | Agente do laboratório no Windows + diagnóstico real do VirtualBox | Windows · Debian | — |
| 6 | Cliente RDP no Ubuntu (internet temporária) | Windows · Ubuntu | — |
| 7 | Imagem-base `BASE-LINUX-v1` | Windows · Ubuntu | — |
| 8 | Registrar a base e testar o laboratório | Debian · Navegador · Ubuntu | T-VDI-01 · T-VDI-02 · T-VDI-04 |
| 9 | Falha controlada e reconciliação | Windows · Debian · Navegador | T-VDI-03 |
| 10 | Serviço exclusivo: QoS e banda dinâmica | Debian · Ubuntu · Navegador | T-EXT-01 · T-EXT-02 |
| 11 | Segurança e auditoria | Ubuntu · Navegador | T-SEG · T-AUD |
| 12 | Regressão da base (Parte 1) | Ubuntu | T-BASE |
| 13 | Implantação em clone limpo | Debian | T-DEP |
| 14 | Fechamento: evidências, commit, tag e hash | Debian | — |
| 15 | O que só você pode fazer | — | — |

---

## Seção 0 — Preparar o terreno

**0.1 🪟 Windows** — deixe os dois arquivos do pacote em `Downloads`: `fase7-final.tar.gz` (Debian) e `lab-host.zip` (Windows). Abra o **Windows Terminal / PowerShell**.

**0.2 🪟 Windows** — guarde o caminho do VBoxManage numa variável (vale enquanto esta janela estiver aberta; se fechar, repita):

```powershell
$vb = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
```

**0.3 🪟 Windows** — confira a versão do VirtualBox:

```powershell
& $vb --version
```

Esperado: `7.2.8r…`.

**0.4 🪟 Windows** — confira o espaço livre em disco (cada instância do laboratório copia a base; **precisa de pelo menos 40 GB livres**):

```powershell
Get-PSDrive C | Select-Object Used, Free
```

**0.5 🪟 Windows** — confira que o Python 3.9+ existe (o agente do laboratório é em Python, só biblioteca padrão):

```powershell
py -3 --version
```

Esperado: `Python 3.x.y`. Se der erro: `winget install -e --id Python.Python.3.12`, feche e abra o PowerShell.

**0.6 🪟 Windows** — confira que **não** existe servidor DHCP do VirtualBox na rede interna `lab` (dois servidores DHCP no mesmo segmento = clientes com IP trocado):

```powershell
& $vb list dhcpservers
```

Esperado: nada com `NetworkName: lab` (pode aparecer o da rede NAT ou nenhum). Se aparecer `lab`, remova: `& $vb dhcpserver remove --network=lab` e me avise.

**0.7 🪟 Windows** — extraia o pacote do Windows:

```powershell
Expand-Archive "$env:USERPROFILE\Downloads\lab-host.zip" -DestinationPath "$env:USERPROFILE\lab-n2" -Force
```

**0.8 🪟 Windows** — entre na pasta (todas as seções 4, 5 e 7 partem daqui):

```powershell
cd "$env:USERPROFILE\lab-n2\lab-host"
```

---

## Seção 1 — Instalar o pacote no Debian

**1.1 🪟 Windows** — envie o pacote (porta 2222 = redirecionamento NAT para o SSH do Debian):

```powershell
scp -P 2222 "$env:USERPROFILE\Downloads\fase7-final.tar.gz" administrador@127.0.0.1:/tmp/
```

**1.2 🪟 Windows** — entre no Debian:

```powershell
ssh -p 2222 administrador@127.0.0.1
```

**1.3 🐧 Debian** — vire root:

```bash
su -
```

**1.4 🐧 Debian** — **backup do banco antes de qualquer mudança**:

```bash
cp -a /var/lib/console/db.sqlite3 /var/lib/console/db-antes-fase7.sqlite3
```

**1.5 🐧 Debian** — extraia o pacote sobre o código atual (só sobrescreve arquivos do pacote):

```bash
tar xzf /tmp/fase7-final.tar.gz -C /opt/console/app --no-same-owner
```

**1.6 🐧 Debian** — rode a suíte de testes **no ambiente real** (leva alguns minutos; não interrompa):

```bash
runuser -u console -- /opt/console/app/bin/manage test painel 2>&1 | tail -5
```

Esperado: `Ran 29x tests in …s` e `OK` (o número exato está em `evidencias/suite-automatica.txt`). **Se aparecer FAILED, pare e me mande a saída.**

**1.7 🐧 Debian** — aplique a migração `0007` (só **cria** tabelas novas; o código antigo continua funcionando com o banco novo):

```bash
runuser -u console -- /opt/console/app/bin/manage migrate
```

Esperado: `Applying painel.0007_dns_dhcp_qos_lab... OK`.

**1.8 🐧 Debian** — atualize os perfis com as permissões novas (`gerir_dns`, `gerir_dhcp`, `gerir_qos`, `usar_lab`):

```bash
runuser -u console -- /opt/console/app/bin/manage criar_perfis
```

Esperado: três linhas (`atualizado: administrador -> …`, `operador`, `leitor`).

**1.9 🐧 Debian** — arquivos estáticos (como root, como na Parte 1):

```bash
/opt/console/app/bin/manage collectstatic --noinput
```

**1.10 🐧 Debian** — instale o agente root **v4** (operações de DNS, DHCP e QoS):

```bash
bash /opt/console/app/deploy/instalar-agente.sh
```

Esperado: `estado: active`.

**1.11 🐧 Debian** — reinicie o console:

```bash
systemctl restart console
```

**1.12 🐧 Debian** — confirme os dois serviços:

```bash
systemctl is-active console console-agente
```

Esperado: duas linhas `active`.

**1.13 🌐 Navegador (Ubuntu)** — abra `https://192.168.100.10:8443`, entre como `admin` e confira que o menu agora tem **DNS · DHCP · QoS · Laboratório**.

**1.14 🐧 Debian** — **versione já**, para que todas as evidências carreguem um hash real (se `git config user.name` ainda não existir, o git avisa e você me manda a mensagem):

```bash
cd /opt/console/app && git add -A && git status --short | head -20
```

Confira que **não** aparece `CHECKPOINT`, `segredo`, `.env` nem `*.sqlite3` na lista. Se aparecer, **pare**.

```bash
git commit -m "Fase 7: DNS, DHCP, laboratorio virtual, QoS exclusivo, documentacao e guias" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>" -m "Claude-Session: https://claude.ai/code/session_01QEYe7FSrqFvxqcY4Ta8bdT"
```

```bash
git push origin main
```

```bash
git rev-parse --short HEAD
```

Anote o hash curto (use como `N2_VERSAO` no Ubuntu, seção 2).

---

## Seção 2 — DNS (BIND9) · T-DNS-01 e T-DNS-02

**2.1 🐧 Debian** — instale e restrinja o BIND9 (precisa da internet pela placa NAT; é idempotente):

```bash
bash /opt/console/app/deploy/instalar-dns.sh
```

Esperado: termina com `named: active` e uma linha do `ss` mostrando a porta **53**.

**2.2 🐧 Debian** — aplique a **zona inicial** (versão 1):

```bash
runuser -u console -- /opt/console/app/bin/manage dns_inicializar
```

Esperado: `DNS inicializado: versão 1, serial …, 9 registros.`

**2.3 🐧 Debian** — **teste real** do BIND (consulta UDP e TCP, registros e zona reversa):

```bash
runuser -u console -- /opt/console/app/bin/manage autoteste_dns
```

Esperado: várias linhas `PASS …` e **nenhuma** `FALHA`.

**2.4 🐧 Debian** — o mesmo teste, agora **alterando** a zona (cria, altera, restaura e remove um registro de teste; deixa a zona como estava):

```bash
runuser -u console -- /opt/console/app/bin/manage autoteste_dns --alterar
```

Esperado: tudo `PASS`, terminando com a versão em vigor.

**2.5 🖥️ Ubuntu** — traga os arquivos que o Ubuntu precisa (scripts e medidor). Primeiro **no Debian** reúna-os:

```bash
bash /opt/console/app/deploy/pacote-ubuntu.sh
```

Esperado: `Pronto em /tmp/para-ubuntu:` e a lista de arquivos.

**2.6 🖥️ Ubuntu** — copie para o Ubuntu (a chave SSH da Parte 1 entra sem senha; na primeira vez ele pergunta `yes/no` sobre a impressão digital: responda `yes`):

```bash
scp -r -i ~/.ssh/id_ed25519_redes_n1 administrador@192.168.100.10:/tmp/para-ubuntu ~/
```

Esperado: lista de arquivos copiados; `ls ~/para-ubuntu` mostra `ubuntu-rede.sh`, `qos_medidor.py`, `evidencia.sh`, `verificar_lab.py`, `verificar_console.py`, `convidado`.

**2.7 🖥️ Ubuntu** — informe a versão implantada nas evidências (troque `HASH` pelo hash da seção 1.14):

```bash
export N2_VERSAO=HASH
```

**T-DNS-01 — criar um registro e provar que o servidor responde**

**2.8 🌐 Navegador** — **DNS → Novo registro**: nome `teste`, tipo `A`, valor `192.168.100.77` → **Criar…** → **Confirmar**. Esperado: tarefa **concluída**, uma versão nova marcada como **atual**, e a auditoria `dns · criar · sucesso`.

**2.9 🖥️ Ubuntu** — consulte o servidor e **grave a evidência**:

```bash
bash ~/para-ubuntu/evidencia.sh T-DNS-01 "Ubuntu consulta o registro criado pelo console" -- dig +short @192.168.100.10 teste.empresa.test
```

Esperado: `192.168.100.77`. (Se aparecer `dig: command not found`: use o botão **Consultar o servidor DNS** da própria página e, depois da seção 3, `getent hosts teste.empresa.test`, que usa o DNS do Ubuntu. Confira antes com `which dig`.)

**T-DNS-02 — NXDOMAIN, entrada inválida e restauração**

**2.10 🖥️ Ubuntu** — nome que não existe:

```bash
bash ~/para-ubuntu/evidencia.sh T-DNS-02a "consulta de nome inexistente" -- dig @192.168.100.10 inexistente.empresa.test
```

Esperado: `status: NXDOMAIN` no cabeçalho.

**2.11 🌐 Navegador** — tente criar `ruim` / `A` / `10.0.0.5`. Esperado: **recusado** na própria tela ("fora da rede do laboratório"), e a zona continua igual. Tire uma captura mostrando a mensagem **e** o relógio/versão da página (salve em `evidencias/img/`).

**2.12 🌐 Navegador** — **Versões → restaurar a versão anterior** (a que existia antes do `teste`) → **Confirmar**.

**2.13 🖥️ Ubuntu** — o registro deve ter sumido:

```bash
bash ~/para-ubuntu/evidencia.sh T-DNS-02c "registro some depois de restaurar a versão anterior" -- dig +short @192.168.100.10 teste.empresa.test
```

Esperado: resposta **vazia**.

---

## Seção 3 — DHCP (Kea) e o Ubuntu em DHCP · T-DHCP-01 e T-DHCP-02

**3.1 🐧 Debian** — instale o Kea (ele só escuta na placa da rede interna e **fica desabilitado até a primeira configuração**):

```bash
bash /opt/console/app/deploy/instalar-dhcp.sh
```

Esperado: `interface da rede interna: enp0s8 (192.168.100.10)` e `Kea instalado e desabilitado…`. **Se aparecer `ATENÇÃO`, pare e me avise.**

**3.2 🖥️ Ubuntu** — anote o **MAC** da placa da rede interna:

```bash
ip -br link
```

Procure a linha da placa (não a `lo`): o MAC é o valor `08:00:27:..:..:..`.

**3.3 🐧 Debian** — aplique a configuração inicial com a **reserva** do Ubuntu (troque pelo MAC real):

```bash
runuser -u console -- /opt/console/app/bin/manage dhcp_inicializar --ubuntu-mac 08:00:27:AA:BB:CC
```

Esperado: `DHCP inicializado: versão 1, 1 reserva(s), faixa 192.168.100.100 – 192.168.100.150.`

**3.4 🐧 Debian** — o serviço deve estar ativo:

```bash
systemctl is-active kea-dhcp4-server
```

Esperado: `active`.

**3.5 🐧 Debian** — **teste real** do Kea:

```bash
runuser -u console -- /opt/console/app/bin/manage autoteste_dhcp
```

Esperado: `PASS` em todas as linhas (serviço ativo, UDP/67, arquivo = versão em vigor).

**3.6 🖥️ Ubuntu** — veja o estado **antes** (não altera nada):

```bash
bash ~/para-ubuntu/ubuntu-rede.sh estado
```

Esperado: `método: manual` e `192.168.100.20/24`.

**3.7 🖥️ Ubuntu** — troque para DHCP. O script guarda a configuração fixa, troca, espera o endereço e, **se o Kea não responder em ~25 s, volta sozinho ao IP fixo**:

```bash
sudo bash ~/para-ubuntu/ubuntu-rede.sh dhcp
```

Esperado: `[ OK ] endereço recebido por DHCP` e, na lista, `dhcp_server_identifier = 192.168.100.10` e `ip_address = 192.168.100.20`.

> Se o script disser `FALHA … Voltando ao IP fixo`, a rede **continua funcionando** como antes. Me mande a saída e `journalctl -u kea-dhcp4-server -n 30` do Debian.

**T-DHCP-01 — o cliente recebeu o que foi configurado**

**3.8 🖥️ Ubuntu** — grave a evidência:

```bash
bash ~/para-ubuntu/evidencia.sh T-DHCP-01 "Ubuntu recebe endereco, DNS e servidor DHCP do Kea" -- bash ~/para-ubuntu/ubuntu-rede.sh estado
```

**3.9 🖥️ Ubuntu** — DNS entregue pelo DHCP:

```bash
bash ~/para-ubuntu/evidencia.sh T-DHCP-01b "DNS recebido por DHCP" -- resolvectl status
```

Esperado: `DNS Servers: 192.168.100.10`.

**3.10 🌐 Navegador** — página **DHCP → Concessões**: a linha do Ubuntu (`192.168.100.20`, MAC, nome `cliente`) deve aparecer. Capture a tela.

**T-DHCP-02 — reserva, renovação, conflito e restauração**

**3.11 🌐 Navegador** — **DHCP → Nova reserva**: MAC `08:00:27:11:22:33`, endereço `192.168.100.60`, nome `teste` → **Confirmar**. Esperado: versão 2 aplicada.

**3.12 🌐 Navegador** — repita com **o mesmo endereço** `192.168.100.60` e outro MAC. Esperado: **recusado** ("endereço já reservado") e **o serviço continua `active`**.

**3.13 🖥️ Ubuntu** — renove a concessão (prova que o servidor segue atendendo depois de mudar a configuração):

```bash
sudo nmcli device reapply enp0s3
```

(troque `enp0s3` pelo nome da sua placa, o de `ip -br link`). Depois:

```bash
bash ~/para-ubuntu/evidencia.sh T-DHCP-02 "concessao renovada apos nova versao do DHCP" -- bash ~/para-ubuntu/ubuntu-rede.sh estado
```

**3.14 🐧 Debian** — o serviço segue ativo e a configuração em vigor é a da versão atual:

```bash
runuser -u console -- /opt/console/app/bin/manage autoteste_dhcp
```

**3.15 🌐 Navegador** — **DHCP → Versões → restaurar a versão 1** → **Confirmar** (a reserva `teste` some). Capture a tela.

**Reverter o Ubuntu ao IP fixo (só se precisar):**

```bash
sudo bash ~/para-ubuntu/ubuntu-rede.sh estatico
```

---

## Seção 4 — Placa host-only do Debian

O console (Debian) fala com o agente do laboratório (Windows) por uma rede **host-only** isolada (192.168.56.0/24), **sem rota** para a rede interna nem para a Internet.

**4.1 🐧 Debian** — desligue o Debian (a placa só pode ser adicionada com a VM desligada). Você perde o SSH; é esperado.

```bash
poweroff
```

**4.2 🪟 Windows** — espere o estado `poweroff`:

```powershell
& $vb showvminfo Debian-Servidor --machinereadable | Select-String '^VMState='
```

Esperado: `VMState="poweroff"` (repita até aparecer).

**4.3 🪟 Windows** — crie/valide a interface host-only `192.168.56.1` e ligue-a à **placa 3** do Debian (o Windows pode pedir permissão: aceite):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\configurar-hostonly.ps1
```

Esperado: `[ OK ] Interface host-only …` e `[ OK ] Placa 3 de 'Debian-Servidor' = host-only …`.

**4.4 🪟 Windows** — ligue o Debian:

```powershell
& $vb startvm Debian-Servidor
```

**4.5 🪟 Windows** — aguarde ~1 min, entre de novo e vire root:

```powershell
ssh -p 2222 administrador@127.0.0.1
```

```bash
su -
```

**4.6 🐧 Debian** — descubra o nome da placa nova (a que **não** tem endereço IPv4 ainda):

```bash
ip -br link
```

Normalmente é `enp0s9` (`enp0s3` = NAT, `enp0s8` = rede interna).

**4.7 🐧 Debian** — configure `192.168.56.10/24` **sem gateway** (o script recusa a placa NAT e a da rede interna):

```bash
bash /opt/console/app/deploy/rede-hostonly.sh enp0s9
```

Esperado: `OK: enp0s9 = 192.168.56.10/24 via …`.

**4.8 🐧 Debian** — confirme que o acesso por SSH e a Internet **continuam** (rota padrão ainda pela NAT):

```bash
ip -br addr
```

```bash
ip route
```

Esperado: `enp0s8 192.168.100.10/24`, `enp0s9 192.168.56.10/24` e **uma única** rota `default` (pela `enp0s3`).

> Para desfazer: `bash /opt/console/app/deploy/rede-hostonly.sh --desfazer enp0s9`.

---

## Seção 5 — Agente do laboratório no Windows

**5.1 🪟 Windows** — instale o agente. O script confere Python e VirtualBox, gera o segredo, **roda o diagnóstico no VirtualBox real** (cria e apaga uma VM descartável `LAB-DIAG0000`), cria a regra de firewall (só `192.168.56.10` → porta `8765`) e a tarefa agendada:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\instalar-agente.ps1
```

O Windows vai pedir **permissão de administrador** para o firewall: aceite. Esperado, em verde: `Python`, `VBoxManage`, `Rede host-only presente`, `Diagnóstico sem falhas`, `Firewall: entrada TCP 8765 liberada somente de 192.168.56.10`, `Agente em execução e escutando em 192.168.56.1:8765`.

> **O diagnóstico é o teste que decide se o VirtualBox 7.2.8 aceita a sintaxe que o agente usa.** Se ele terminar com `[FALHA]`, **copie a saída inteira e me envie** — não siga para a seção 6.

**5.2 🪟 Windows** — guarde a saída do diagnóstico como evidência (nível B). Ele cria e apaga a VM de teste de novo (usa o mesmo Python que o instalador escolheu):

```powershell
& (Get-Content "$env:USERPROFILE\LabAgente\python-caminho.txt") "$env:USERPROFILE\LabAgente\lab_agent.py" --config "$env:USERPROFILE\LabAgente\agente-lab.json" --diagnostico | Tee-Object "$env:USERPROFILE\lab-n2\diagnostico-lab-agent.txt"
```

Esperado: cada passo `OK` (o passo **Imagens-base** pode ficar `AVISO: BASE-LINUX-v1: ainda não registrada`: normal até a seção 7).

**5.3 🪟 Windows** — leve o segredo ao Debian **sem digitar** (o arquivo não é impresso):

```powershell
scp -P 2222 "$env:USERPROFILE\LabAgente\segredo.txt" administrador@127.0.0.1:/tmp/lab-segredo.txt
```

**5.4 🐧 Debian (root)** — registre o segredo no console (grava em `/etc/console/console.env`, mantém `0640 root:console`, apaga o temporário):

```bash
bash /opt/console/app/deploy/configurar-lab.sh
```

Esperado: `Segredo e URL do agente gravados em /etc/console/console.env …` e `Permissões: 640 root:console`.

**5.5 🐧 Debian** — reinicie o console para ele ler o segredo:

```bash
systemctl restart console
```

**5.6 🐧 Debian** — prove que o Debian **alcança** o agente e que o agente **recusa** pedido sem assinatura:

```bash
curl -s -m 5 -o /dev/null -w "%{http_code}\n" http://192.168.56.1:8765/v1/estado
```

Esperado: `401` (alcançou e foi recusado). `000` = não alcançou: verifique firewall (5.1) e a seção 4.

**5.7 🌐 Navegador** — **Laboratório**: o painel "Host físico e capacidade" deve mostrar o VirtualBox `7.2.8`, a memória do Windows e a capacidade; **sem** o aviso "agente indisponível".

---

## Seção 6 — Cliente RDP no Ubuntu

O Ubuntu não tem internet; vamos dar uma placa **NAT temporária**, instalar o cliente RDP e **remover** a placa.

**6.1 🖥️ Ubuntu** — desligue:

```bash
sudo poweroff
```

**6.2 🪟 Windows** — espere `poweroff`:

```powershell
& $vb showvminfo Ubuntu-Cliente --machinereadable | Select-String '^VMState='
```

**6.3 🪟 Windows** — placa 2 em NAT (temporária) e ligue:

```powershell
& $vb modifyvm Ubuntu-Cliente --nic2 nat
```

```powershell
& $vb startvm Ubuntu-Cliente
```

**6.4 🖥️ Ubuntu** — confira a internet e instale:

```bash
ping -c 2 archive.ubuntu.com
```

```bash
sudo apt update
```

```bash
sudo apt install -y remmina remmina-plugin-rdp
```

**6.5 🖥️ Ubuntu** — desligue e **remova a placa temporária**:

```bash
sudo poweroff
```

```powershell
& $vb modifyvm Ubuntu-Cliente --nic2 none
```

(🪟 Windows, depois de `VMState="poweroff"`.) **Não ligue o Ubuntu ainda:** a seção 7 clona uma VM **desligada**.

> **Plano B sem instalar nada:** a partir do Windows, abra um túnel pelo SSH do Debian e use o `mstsc`: `ssh -p 2222 -L 3390:IP-DO-CLONE:3389 administrador@127.0.0.1` e, em outro PowerShell, `mstsc /v:127.0.0.1:3390`.

---

## Seção 7 — Imagem-base `BASE-LINUX-v1`

A base é um **clone do Ubuntu-Cliente** com Xfce + xrdp, rede por DHCP e um serviço de **primeiro boot** (cada clone se identifica por hostname, usuário e senha próprios, recebidos pela BIOS virtual e logo apagados). Ela é **versionada e nunca é ligada de novo** depois de pronta.

**7.1 🪟 Windows** — clone o Ubuntu (desligado) e ligue uma placa NAT temporária na base (leva vários minutos; copia o disco):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\criar-base.ps1 -Etapa Preparar
```

Esperado: `[ OK ] Clone criado. Placa 1 = intnet (lab), placa 2 = nat (temporária)`.

**7.2 🪟 Windows** — ligue a base:

```powershell
& $vb startvm BASE-LINUX-v1
```

**7.3 🖥️ Ubuntu (a janela da `BASE-LINUX-v1`)** — entre como `vboxuser` e confira a internet:

```bash
ping -c 2 archive.ubuntu.com
```

**7.4 🖥️ Ubuntu (base)** — confira que a pasta de trabalho veio no clone:

```bash
ls ~/para-ubuntu/convidado
```

Esperado: `lab-firstboot.service  lab-firstboot.sh  preparar-base.sh`.

**7.5 🖥️ Ubuntu (base)** — prepare a imagem (instala Xfce + xrdp, instala o primeiro boot, **limpa** chaves SSH, histórico e `machine-id`, tranca a conta da base; 5 a 15 min):

```bash
sudo bash ~/para-ubuntu/convidado/preparar-base.sh
```

Esperado: seis blocos `== n/6 ==` e, no fim, `Base pronta. Agora DESLIGUE esta VM: poweroff`. **Qualquer `[FALHA]` = pare e me mande a saída.**

**7.6 🖥️ Ubuntu (base)** — desligue:

```bash
sudo poweroff
```

**7.7 🪟 Windows** — finalize (remove a placa NAT e confere o estado final):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\criar-base.ps1 -Etapa Finalizar
```

Esperado: `[ OK ]` para a base **desligada**, só com a placa da rede interna `lab`.

**7.8 🪟 Windows** — ligue o **Ubuntu-Cliente original** (a base não volta a ser ligada):

```powershell
& $vb startvm Ubuntu-Cliente
```

---

## Seção 8 — Registrar a base e testar o laboratório · T-VDI-01, T-VDI-02 e T-VDI-04

**8.1 🐧 Debian** — registre a imagem e os perfis `leve` (1 vCPU/1 GiB) e `padrao` (2 vCPU/2 GiB). Isso lê o disco inteiro para calcular o **SHA-256** que garante a versão da base (demora alguns minutos):

```bash
runuser -u console -- /opt/console/app/bin/manage lab_inicializar --calcular-checksum
```

Esperado: `Catálogo pronto: Linux Desktop (Xfce + xrdp) v1 · base BASE-LINUX-v1 · SHA-256 <64 hex>`.

**8.2 🐧 Debian** — crie o **segundo usuário** operador (necessário para provar o isolamento); a senha é pedida sem eco:

```bash
runuser -u console -- /opt/console/app/bin/manage criar_usuario operador2 operador
```

Esperado: `Usuário operador2 criado com o perfil operador.`

**T-VDI-01 — criar um ambiente leve e entrar nele**

**8.3 🌐 Navegador** — entre como **`operador1`** → **Laboratório** → Imagem `Linux Desktop…` · Perfil `leve` → **Solicitar…** → **Confirmar**.

Acompanhe: a tarefa passa por *solicitada → em criação → ligando → aguardando o desktop → disponível* (**2 a 7 minutos**). Esperado: estado **disponível**, UUID da VM, dono `operador1`, 1 vCPU · 1 GiB, IP na faixa `192.168.100.100–150`.

**8.4 🌐 Navegador** — **Conexão** (botão da linha): mostra host, usuário e **senha** (derivada, não gravada no banco; só o dono vê; a consulta é auditada). Deixe a janela aberta.

**8.5 🖥️ Ubuntu** — abra o **Remmina**, **+ novo**: Protocolo **RDP**, Servidor `IP:3389` (o da tela), Usuário e Senha da tela → **Salvar e conectar**; aceite o certificado.

**8.6 🖥️ Ubuntu (dentro do desktop do clone)** — abra o terminal (Xfce Terminal) e rode, **na mesma captura** em que o Remmina mostra o IP de destino:

```bash
hostname; nproc; free -m
```

Esperado: `lab-<código>` (≠ `cliente`), `1` e uns 900–1000 MiB de memória total. Tire a captura **com o terminal e a barra do Remmina visíveis** e salve em `evidencias/img/T-VDI-01.png` (registre também a página Laboratório com os **indicadores** de CPU/memória e a fonte).

**8.7 🌐 Navegador** — **Laboratório → indicadores**: CPU/RAM da instância aparecem com a fonte (medidos pelo host). Capture.

**8.8 🌐 Navegador** — **Desligar** a instância (confirme) e depois **Excluir**. Esperado: estados *desligando → desligada → excluindo → excluída*, e a base `BASE-LINUX-v1` **continua** na lista de VMs do Windows:

```powershell
& $vb list vms
```

Esperado: `Debian-Servidor`, `Ubuntu-Cliente`, `BASE-LINUX-v1` e **nenhuma** `LAB-…`.

**T-VDI-02 e T-VDI-04 — idempotência, cota, isolamento, senha só do dono, leitor recusado**

**8.9 🖥️ Ubuntu** — rode o **verificador de aceitação**. Ele cria **uma** instância como `operador1`, repete a solicitação com a **mesma chave**, tenta uma 2ª, testa `operador2`, `admin` e `leitor1`, espera a instância ficar disponível e a **exclui**. Ele pede as 4 senhas sem eco:

```bash
bash ~/para-ubuntu/evidencia.sh T-VDI-02-04 "idempotencia, cota, isolamento e negacoes pela API" -- python3 ~/para-ubuntu/verificar_lab.py --inseguro --esperar --limpar
```

Esperado: todas as linhas `PASS` e `RESUMO: 0 falha(s)` (≈ 3 a 7 min). Nenhuma senha é impressa. O `--inseguro` existe porque o certificado do console é autoassinado.

**8.10 🪟 Windows** — prove que **não sobrou VM duplicada nem órfã**:

```powershell
& $vb list vms
```

Esperado: nenhuma `LAB-…`.

**8.11 🌐 Navegador** — **Auditoria** (como `admin`): eventos `lab · criar`, `lab · excluir`, `lab · revelar_conexao` e as negações `403`, cada um com **correlação**. Capture.

---

## Seção 9 — Falha controlada e reconciliação · T-VDI-03

Prova que, se o agente do Windows cair no meio de uma criação, o console **não deixa VM órfã** nem registro inconsistente.

**9.1 🌐 Navegador** — como `operador1`, **Solicitar** um ambiente leve (como em 8.3).

**9.2 🪟 Windows** — assim que a tarefa mostrar *em criação*, **pare o agente** (a tarefa agendada e o processo dela):

```powershell
Stop-ScheduledTask -TaskName N2-Lab-Agente
```

Confira que **nada escuta** mais na porta do agente (a saída deve ser vazia):

```powershell
Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
```

**9.3 🌐 Navegador** — a tarefa termina em **falha** ou **resultado desconhecido** (timeout depois de a ação possivelmente ter ocorrido). Não repita antes de reconciliar.

**9.4 🪟 Windows** — religue o agente:

```powershell
Start-ScheduledTask -TaskName N2-Lab-Agente
```

**9.5 🌐 Navegador** — se a tarefa estiver em *resultado desconhecido*, clique em **Reconciliar**. Esperado: o console consulta o host, acha (ou não) a VM e **fecha o estado**: ou a instância segue até *disponível*, ou a VM parcial é **removida** e a instância vira *falha* com a causa.

**9.6 🐧 Debian** — varredura geral (instâncias do banco × VMs do host):

```bash
runuser -u console -- /opt/console/app/bin/manage lab_reconciliar
```

**9.7 🪟 Windows** — **sem VM `LAB-…` sem dono**:

```powershell
& $vb list vms
```

**9.8 🖥️ Ubuntu** — grave a evidência com o texto da tarefa e da auditoria (copie da tela para `evidencias/T-VDI-03.md`, a partir de `MODELO.md`, dizendo o que cada imagem prova). Depois **exclua** a instância pela página, se ela tiver ficado disponível.

---

## Seção 10 — Serviço exclusivo: QoS e banda dinâmica · T-EXT-01 e T-EXT-02

> **Antes de medir:** a escolha do serviço (opção 1, QoS) precisa estar **postada no Classroom e validada pelo professor** (seção 15). O experimento **não depende** disso para rodar, mas o registro oficial sim.

**Conceito:** o gargalo é a saída do Debian na rede interna (enlace de **20 Mbit/s**). A **fila única** é a linha de base; as **classes** (HTB + fq_codel) garantem banda ao tráfego interativo mesmo com o enlace cheio. Medimos antes e depois, com o mesmo programa (`qos_medidor.py`).

**10.1 🐧 Debian** — numa **segunda janela SSH** (🪟 `ssh -p 2222 administrador@127.0.0.1`), deixe o **servidor de medição** rodando (não precisa ser root):

```bash
python3 /opt/console/app/tools/qos_medidor.py servidor --bind 192.168.100.10
```

Esperado: ele imprime as portas (volume 5301, eco TCP 5302, eco UDP 5303) e **fica rodando**. Não feche essa janela.

**Linha de base — fila única**

**10.2 🌐 Navegador** — como `admin`: **QoS** → Modelo **Fila única** · enlace `20000` → **Aplicar…** → **Confirmar** → e **dentro de 60 s** clique em **Confirmar política** (senão o agente reverte sozinho).

**10.3 🐧 Debian (janela principal)** — guarde o estado real do `tc`:

```bash
bash /opt/console/app/tools/evidencia.sh T-EXT-01-tc-fila "tc com fila unica" -- tc -s qdisc show dev enp0s8
```

**10.4 🖥️ Ubuntu** — 1ª medição (≈ 50 s: 8 s sem carga + 30 s com 4 transferências):

```bash
python3 ~/para-ubuntu/qos_medidor.py cliente --rotulo fila_unica-1 --saida ~/fila_unica-1.json
```

**10.5 🖥️ Ubuntu** — 2ª e 3ª (mesmo comando, troque o número):

```bash
python3 ~/para-ubuntu/qos_medidor.py cliente --rotulo fila_unica-2 --saida ~/fila_unica-2.json
```

```bash
python3 ~/para-ubuntu/qos_medidor.py cliente --rotulo fila_unica-3 --saida ~/fila_unica-3.json
```

**Com a política — classes**

**10.6 🌐 Navegador** — **QoS** → Modelo **Classes com banda dinâmica** · enlace `20000` · **Garantido da classe prioritária** em branco (padrão 20 % = 4000 kbit/s) · **Teto da classe volume** `18000` (90 %: assim a hipótese H3 do documento é testável; a garantia do volume é 30 % = 6000 kbit/s) → **Aplicar…** → **Confirmar** → **Confirmar política** (em 60 s). Anote os valores que a página mostrar.

**10.7 🐧 Debian** — estado real com as classes e os filtros (SSH 22 e console 8443 aparecem **protegidos** na classe prioritária):

```bash
bash /opt/console/app/tools/evidencia.sh T-EXT-01-tc-classes "tc com classes" -- tc -s class show dev enp0s8
```

```bash
bash /opt/console/app/tools/evidencia.sh T-EXT-01-tc-filtros "filtros por porta de origem" -- tc filter show dev enp0s8
```

**10.8 🖥️ Ubuntu** — as 3 medições com as classes:

```bash
python3 ~/para-ubuntu/qos_medidor.py cliente --rotulo classes-1 --saida ~/classes-1.json
```

```bash
python3 ~/para-ubuntu/qos_medidor.py cliente --rotulo classes-2 --saida ~/classes-2.json
```

```bash
python3 ~/para-ubuntu/qos_medidor.py cliente --rotulo classes-3 --saida ~/classes-3.json
```

**10.9 🖥️ Ubuntu** — **tabela comparativa** (mediana das 3 repetições de cada lado; só números medidos, sem interpretação):

```bash
python3 ~/para-ubuntu/qos_medidor.py comparar ~/fila_unica-1.json,~/fila_unica-2.json,~/fila_unica-3.json ~/classes-1.json,~/classes-2.json,~/classes-3.json --markdown | tee ~/comparacao-qos.md
```

Copie a tabela para a **Tabela 1** de `docs/servico-exclusivo-qos.md` (seção 6) e **escreva o que os números mostraram**, mesmo que contrariem a hipótese. Se a melhora for pequena ou nula, **registre assim** — o enunciado avalia o método e a honestidade, não o resultado.

**10.10 — H4 (redistribuição):** nas medições `classes-N` o tráfego interativo é desprezível (sondas de 32 bytes a cada 100 ms), então o volume está praticamente **sozinho**. Leia na tabela a **vazão do volume** e compare: **garantia 6 Mbit/s** × **teto 18 Mbit/s**. Se a vazão ficou **acima de 6**, o volume tomou emprestada a banda ociosa (H4 confirmada); se ficou em 6, **refutada** — registre o que mediu.

**T-EXT-02 — falha controlada, correção e reteste**

**10.11 🌐 Navegador** — **(a) entrada inválida:** tente aplicar com **Garantido da classe prioritária** = `30000` (maior que o enlace de 20000). Esperado: **recusado** antes de chegar ao agente; `tc qdisc show dev enp0s8` não muda.

**10.12 🌐 Navegador** — **(b) reversão automática:** aplique **Fila única** e **não confirme**. Espere os 60 s.

**10.13 🐧 Debian** — o agente reverteu sozinho; a página QoS mostra a versão anterior como atual e a nova como **revertida**:

```bash
bash /opt/console/app/tools/evidencia.sh T-EXT-02b "reversao automatica sem confirmacao" -- tc qdisc show dev enp0s8
```

**10.14 🌐 Navegador** — **(d) reteste:** aplique de novo e **confirme**; rode **uma** medição extra (`classes-reteste`) e registre.

**10.15 🐧 Debian** — feche o servidor de medição (`Ctrl+C` na segunda janela) e **deixe a política "classes" ativa** para a demonstração (ou remova pelo painel: **Remover política**).

**10.16 🖥️ Ubuntu** — guarde os resultados para levar ao repositório:

```bash
ls ~/evidencias ~/*.json ~/comparacao-qos.md
```

(A seção 14 leva esses arquivos ao Debian.)

---

## Seção 11 — Segurança e auditoria · T-SEG e T-AUD

**T-SEG** — o backend recusa o que o perfil não permite. O verificador da seção 8 já prova, **pela API**, que `leitor1` não cria ambiente/DNS/DHCP e que `leitor1` e `operador1` não aplicam QoS. Complete **pela tela**:

**11.1 🌐 Navegador** — entre como **`leitor1`** e tente **DNS → Criar registro**. Esperado: botões de escrita **ausentes** ou ação recusada com `403`. Capture.

**11.2 🌐 Navegador** — como **`operador1`**: **QoS** mostra o estado, mas **Aplicar** é recusado (só administrador).

**11.3 🖥️ Ubuntu** — a evidência de que a recusa vem do **servidor**, e não só da tela, já foi gravada nas seções 8.9 (`leitor tenta criar … => 403`, `API sem sessão responde 401`) e 12.2. Abra o arquivo mais recente para conferir:

```bash
ls -t ~/evidencias | head
```

**T-AUD** — a trilha sobrevive a sair e entrar:

**11.4 🌐 Navegador** — como `admin`: execute **uma operação** (ex.: criar e remover o registro DNS `auditoria`), **saia**, **entre de novo**, abra **Auditoria**, filtre por `dns`. Esperado: os eventos continuam lá, com **usuário, recurso, ação, resultado e correlação**; a correlação liga ao log do agente:

**11.5 🐧 Debian** — procure no log do agente a correlação mostrada (troque `ID` pelo valor):

```bash
journalctl -u console-agente --no-pager | grep ID | head
```

Capture a tela da Auditoria **e** a saída do `journalctl`.

---

## Seção 12 — Regressão da base · T-BASE

Prova que HTTP, FTP, e-mail e SSH da Parte 1 **continuam** funcionando.

**12.1 🖥️ Ubuntu** — o verificador da Parte 1 pede as senhas no ambiente (`ADM_USER=admin`):

```bash
read -rsp "Senha do admin: " ADM_PASS; export ADM_PASS
```

```bash
read -rsp "Senha do operador1: " OP_PASS; export OP_PASS
```

```bash
read -rsp "Senha do leitor1: " LEI_PASS; export LEI_PASS
```

**12.2 🖥️ Ubuntu** — aponte para o console por HTTPS (o certificado é autoassinado; `CONSOLE_INSEGURO=1` dispensa a validação **só neste teste**):

```bash
export ADM_USER=admin CONSOLE_URL=https://192.168.100.10:8443 CONSOLE_INSEGURO=1
```

```bash
bash ~/para-ubuntu/evidencia.sh T-BASE "regressao da Parte 1" -- python3 -u ~/para-ubuntu/verificar_console.py
```

Esperado: `RESUMO: 0 falha(s)`.

---

## Seção 13 — Implantação em clone limpo · T-DEP

Prova que o repositório **sozinho** reconstrói o sistema (sem depender de arquivos que só existem na sua máquina).

**13.1 🐧 Debian** — clone o repositório em outra pasta (troque pela URL do repositório; a chave do GitHub já está configurada):

```bash
git clone git@github.com:Jota-Victor/console-redes-n2.git /tmp/clone-limpo
```

**13.2 🐧 Debian** — ambiente virtual novo **só para o teste**:

```bash
python3 -m venv /tmp/clone-limpo/venv && /tmp/clone-limpo/venv/bin/pip install -q -r /tmp/clone-limpo/requirements.txt
```

**13.3 🐧 Debian** — migrações do zero, verificação e suíte **completa**, sempre com banco **temporário** (não toca no banco real):

```bash
cd /tmp/clone-limpo && CONSOLE_SECRET_KEY=teste CONSOLE_DB=/tmp/clone-limpo/teste.sqlite3 ./venv/bin/python manage.py migrate
```

```bash
cd /tmp/clone-limpo && CONSOLE_SECRET_KEY=teste CONSOLE_DB=/tmp/clone-limpo/teste.sqlite3 ./venv/bin/python manage.py check
```

```bash
cd /tmp/clone-limpo && CONSOLE_SECRET_KEY=teste CONSOLE_DB=/tmp/clone-limpo/teste.sqlite3 ./venv/bin/python manage.py test painel 2>&1 | tail -5
```

Esperado: migrações aplicadas até `0007`, `no issues`, `OK`. Guarde a saída:

```bash
cd /opt/console/app && bash tools/evidencia.sh T-DEP "clone limpo: migrate, check e testes" -- bash -c 'cd /tmp/clone-limpo && CONSOLE_SECRET_KEY=teste CONSOLE_DB=/tmp/clone-limpo/teste2.sqlite3 ./venv/bin/python manage.py check && CONSOLE_SECRET_KEY=teste CONSOLE_DB=/tmp/clone-limpo/teste2.sqlite3 ./venv/bin/python manage.py test painel 2>&1 | tail -4'
```

**13.4 🐧 Debian** — limpe:

```bash
rm -rf /tmp/clone-limpo
```

---

## Seção 14 — Fechamento: evidências, commit, tag e hash

**14.1 🖥️ Ubuntu** — leve as evidências do Ubuntu ao Debian (junte numa pasta e copie):

```bash
scp -r -i ~/.ssh/id_ed25519_redes_n1 ~/evidencias ~/fila_unica-1.json ~/fila_unica-2.json ~/fila_unica-3.json ~/classes-1.json ~/classes-2.json ~/classes-3.json ~/comparacao-qos.md administrador@192.168.100.10:/tmp/evid-ubuntu/
```

(Se der erro por a pasta não existir, antes no Debian: `mkdir -p /tmp/evid-ubuntu && chmod 777 /tmp/evid-ubuntu`.)

**14.2 🪟 Windows** — leve o diagnóstico do agente e as capturas:

```powershell
scp -P 2222 "$env:USERPROFILE\lab-n2\diagnostico-lab-agent.txt" administrador@127.0.0.1:/tmp/evid-ubuntu/
```

**14.3 🐧 Debian** — coloque tudo em `evidencias/` (as capturas de tela entram em `evidencias/img/`, com um `.md` copiado de `MODELO.md` para cada uma):

```bash
mkdir -p /opt/console/app/evidencias/qos && cp -a /tmp/evid-ubuntu/evidencias/. /opt/console/app/evidencias/ && cp /tmp/evid-ubuntu/*.json /tmp/evid-ubuntu/comparacao-qos.md /opt/console/app/evidencias/qos/ && cp /tmp/evid-ubuntu/diagnostico-lab-agent.txt /opt/console/app/evidencias/
```

**14.4 🐧 Debian** — **procure segredos antes do commit** (nenhuma linha deve aparecer):

```bash
cd /opt/console/app && grep -rniE "senha *[:=] *[^ *]|password *[:=] *[^ *]|BEGIN (RSA|OPENSSH|EC) PRIVATE|[0-9a-f]{64}" evidencias/ | grep -v "64-hex-oculto" | head
```

**14.5 🐧 Debian** — complete as tabelas de resultado (`docs/05-testes-rastreabilidade.md` §5.4 coluna **Obtido**, `docs/servico-exclusivo-qos.md` §6) com o que **realmente** aconteceu e o índice de `evidencias/README.md`. Se algum teste **falhou**, registre assim, com a correção e o reteste.

**14.6 🐧 Debian** — commit das evidências:

```bash
cd /opt/console/app && git add -A && git status --short | head -30
```

Confira de novo que **não** há `CHECKPOINT`, `segredo`, `.env` ou `*.sqlite3`.

```bash
git commit -m "Evidencias dos testes de aceitacao e resultados do experimento de QoS" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>" -m "Claude-Session: https://claude.ai/code/session_01QEYe7FSrqFvxqcY4Ta8bdT"
```

```bash
git push origin main
```

**14.7 🐧 Debian** — **tag da entrega** (comandos do enunciado):

```bash
git tag -a entrega-final-n2 -m "Versao apresentada na avaliacao"
```

```bash
git push origin entrega-final-n2
```

**14.8 🐧 Debian** — **o hash que vai na entrega**:

```bash
git rev-parse HEAD
```

```bash
git describe --tags
```

Esperado: `entrega-final-n2`. Anote **URL do repositório + tag + hash** para o Classroom.

**14.9 🐧 Debian** — remova o backup local de histórico, se ele existir (sobra de reescritas anteriores; não deve ir para o remoto):

```bash
git for-each-ref refs/original
```

Se listar algo: `git update-ref -d refs/original/refs/heads/main` (e repita para cada linha listada), depois `git gc --prune=now`.

**14.10 🌐 Navegador (GitHub)** — **Settings → Collaborators** do repositório: convide o usuário do professor com acesso de **leitura** (seção 15). Abra a tag `entrega-final-n2` e confira que o `README.md`, `docs/`, `evidencias/` e o código aparecem e que **não há** arquivo com senha.

---

## Seção 15 — O que só você pode fazer

| # | Pendência | Onde |
|---|---|---|
| 1 | **Postar a escolha do serviço exclusivo (QoS — opção 1) no Classroom** e obter a **validação do professor**; anexar `docs/servico-exclusivo-qos.md` (seções 1 a 3) | Classroom |
| 2 | **Informar o usuário do GitHub do professor** e dar acesso de **leitura** ao repositório | GitHub |
| 3 | Testar o botão **Desbloquear login** (Usuários) com um usuário bloqueado por tentativas | Navegador (admin) |
| 4 | Confirmar `max_clients` do **vsftpd restaurado a 2000** (se ainda estiver baixo da época do teste de limite) | Debian: `grep max_clients /etc/vsftpd.conf` |
| 5 | **Ensaiar a demonstração** com o `docs/roteiro-demo.md` e cronômetro (≤ 10 min) | — |
| 6 | Anexar na entrega: URL + tag + hash, console completo, registro do serviço validado, docs, código sem segredos, roteiro da demo | Classroom |

---

## Apêndice A — Se algo der errado

| Sintoma | O que fazer |
|---|---|
| `manage test` falha no Debian | Pare. Me mande as últimas 40 linhas. Nada foi migrado ainda. |
| Esqueci de ligar o `$vb` | `$vb = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"` |
| Perdi o SSH do Debian | Use a janela da VM (usuário `root`). O console e os agentes **não dependem do SSH**. |
| Ubuntu sem rede depois da seção 3 | Janela da VM → `sudo bash ~/para-ubuntu/ubuntu-rede.sh estatico` |
| Política de QoS travou o acesso | Janela da VM Debian → `tc qdisc del dev enp0s8 root` (a reversão automática também age em 60 s) |
| `instalar-agente.ps1` diz "Nenhuma placa tem o IP 192.168.56.1" | Refaça a seção 4.3 com a VM **desligada** |
| Criação de ambiente termina em *falha* "desktop não ficou disponível" | `docs/06-operacao.md` §4; `journalctl -u console-agente`; em `LAB-…` o log é `/var/log/lab-firstboot.log` (sem senha) |
| Disco do Windows cheio | Exclua instâncias pelo painel; `& $vb list vms` e `& $vb unregistervm LAB-XXXXXXXX --delete` **só** para `LAB-*` órfãs |

## Apêndice B — Para desfazer cada parte

| Parte | Desfazer |
|---|---|
| DHCP no Ubuntu | `sudo bash ~/para-ubuntu/ubuntu-rede.sh estatico` |
| Kea | `systemctl disable --now kea-dhcp4-server` e `cp /etc/kea/kea-dhcp4.conf.orig-n2 /etc/kea/kea-dhcp4.conf` |
| Host-only do Debian | `bash /opt/console/app/deploy/rede-hostonly.sh --desfazer enp0s9` |
| Agente do Windows | `powershell -NoProfile -ExecutionPolicy Bypass -File .\remover-agente.ps1` |
| QoS | painel → **Remover política** ou `tc qdisc del dev enp0s8 root` |
| Migração 0007 | `docs/06-operacao.md` §6 (restaurar `db-antes-fase7.sqlite3`) |
