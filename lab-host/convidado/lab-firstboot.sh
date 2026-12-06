#!/bin/bash
# lab-firstboot: roda UMA vez, no primeiro boot de cada clone do laboratório (lab-firstboot.service).
#
# O host entrega a identidade do clone pelo "número de série" DMI da VM (legível só pelo root do convidado):
#     lab1;<hostname>;<usuário>;<senha>
# Este script valida cada campo, ajusta hostname, cria o usuário e deixa o clone com identidade própria.
# A senha nunca é escrita em log, em arquivo nem na linha de comando de nenhum processo.
set -u
# Os caminhos podem ser trocados por variáveis só para os testes automáticos; o systemd não define nenhuma delas.
PASTA="${LAB_FIRSTBOOT_DIR:-/var/lib/lab-firstboot}"
MARCA="$PASTA/feito"
LOG="${LAB_FIRSTBOOT_LOG:-/var/log/lab-firstboot.log}"
DMI="${LAB_DMI_DIR:-/sys/class/dmi/id}"
ETC="${LAB_ETC_DIR:-/etc}"
umask 077
mkdir -p "$PASTA"
exec >>"$LOG" 2>&1
log() { echo "$(date -Is) $*"; }

[ -e "$MARCA" ] && { log "já executado: nada a fazer"; exit 0; }

PRODUTO="$(cat "$DMI/product_name" 2>/dev/null || true)"
if [ "$PRODUTO" != "LAB-N2" ]; then
  log "VM sem a marca LAB-N2 (a base em manutenção?): nenhuma identidade aplicada"
  exit 0
fi

SERIAL="$(cat "$DMI/product_serial" 2>/dev/null || true)"
IFS=';' read -r VERSAO HOST USUARIO SENHA EXTRA <<<"$SERIAL"
unset SERIAL

recusar() { log "identidade recusada: $1"; exit 1; }
[ "$VERSAO" = "lab1" ] || recusar "versão do formato desconhecida"
[ -z "${EXTRA:-}" ] || recusar "campos a mais"
[[ "$HOST" =~ ^[a-z][a-z0-9-]{2,40}$ ]] || recusar "hostname fora do padrão"
[[ "$USUARIO" =~ ^[a-z][a-z0-9_-]{0,31}$ ]] || recusar "usuário fora do padrão"
[[ "$SENHA" =~ ^[a-z2-7]{14}$ ]] || recusar "senha fora do padrão"
# nunca reaproveitar conta existente: mudaria a senha de uma conta do sistema
if id "$USUARIO" >/dev/null 2>&1; then recusar "o usuário $USUARIO já existe nesta imagem"; fi

# hostname (sem D-Bus: este serviço roda antes da rede e do systemd-hostnamed)
hostname "$HOST"
printf '%s\n' "$HOST" >"$ETC/hostname"
sed -i '/# lab-firstboot$/d' "$ETC/hosts"
printf '127.0.1.1 %s # lab-firstboot\n' "$HOST" >>"$ETC/hosts"

useradd --create-home --shell /bin/bash --comment "Usuário do laboratório" "$USUARIO" || recusar "não consegui criar o usuário"
printf '%s:%s\n' "$USUARIO" "$SENHA" | chpasswd || recusar "não consegui definir a senha"
unset SENHA

# chaves próprias do clone (as da base seriam iguais em todas as VMs)
if [ -x /usr/sbin/sshd ] && [ -z "${LAB_ETC_DIR:-}" ]; then rm -f /etc/ssh/ssh_host_*; ssh-keygen -A >/dev/null; fi
if command -v make-ssl-cert >/dev/null 2>&1; then make-ssl-cert generate-default-snakeoil --force-overwrite >/dev/null 2>&1 || true; fi

touch "$MARCA"
log "identidade aplicada: hostname=$HOST usuario=$USUARIO"
