# ADR-004 — Provisionamento de VMs: clone completo da base, identidade por DMI, prontidão por DHCP + RDP

- **Status:** aceita · **Escopo:** laboratório virtual sob demanda (incremento de 3 pontos)

## Contexto
O usuário escolhe imagem e perfil; a plataforma reserva recursos, cria uma VM individual, **personaliza identidade** (hostname, usuário, senha, MAC), e só
libera o acesso quando o **desktop** responde. O VirtualBox está no Windows; o Debian não o alcança diretamente. Não há Internet no Ubuntu, nem
clipboard nas VMs.

## Alternativas
1. **Clone vinculado (linked clone)**: rápido, mas depende de snapshot da base e não isola a base de corrupção.
2. **cloud-init/NoCloud**: ideal, mas a base Ubuntu Desktop sem Internet e sem ISO de seed torna o preparo frágil no laboratório.
3. **Guest Additions `guestcontrol`**: executa comandos no convidado, mas exige credencial no host e Additions funcionando.
4. **SSH no convidado para configurar:** exige chave e rede antes da identidade existir.
5. **Clone completo + identidade pelo serial DMI + serviço de primeiro boot** — **escolhida**.

## Decisão
1. O console **admite** (cota, capacidade, memória livre **real** do host, trava de capacidade) e cria a tarefa.
2. O agente do host **clona** `BASE-LINUX-v1` (desligada, checksum registrado), **marca** a VM (`lab/projeto`, `lab/operacao`, `lab/dono`, `lab/base`),
   **configura** vCPU/RAM/MAC novo/rede interna e grava `lab1;<hostname>;<usuário>;<senha>` no **serial DMI** (BIOS e EFI).
3. No primeiro boot, `lab-firstboot` **valida cada campo**, define hostname, cria o usuário (recusando conta existente) e define a senha por *stdin*.
4. O console espera a **concessão DHCP** do MAC e o **handshake RDP** (X.224) do xrdp; só então marca *disponível* e manda **limpar a credencial inicial** da VM.
5. A senha é **derivada** (HMAC) e mostrada só ao dono, nunca armazenada.
6. Qualquer falha remove **somente** a VM da operação (nome, marca e `operacao_id`), nunca a base nem VMs de fora.

## Justificativa
Funciona offline, usa só o que o VirtualBox oferece (extradata/DMI), é idempotente (`operacao_id`) e prova prontidão **pelo efeito** (RDP respondendo), não por "VM running".

## Consequências
- (+) Sem credencial persistente no host; identidade por clone; limpeza segura por marca + UUID + dono.
- (+) Cada etapa é testável com um VirtualBox simulado e diagnosticável no real (`lab_agent.py --diagnostico`).
- (−) Clone completo consome disco e tempo (reserva de 12 GiB por instância, uma clonagem por vez).
- (−) Dependência de convenções do VirtualBox (chave DMI, grafia do `modifyvm`): mitigada por detecção de grafia, dupla chave BIOS/EFI e diagnóstico.
