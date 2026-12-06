#!/bin/bash
# Prepara a imagem-base do laboratório (BASE-LINUX-v1) DENTRO da VM base. Executar como root:
#     sudo bash ~/convidado/preparar-base.sh
#
# Pré-condições (o guia mostra como):
#   - a VM é um CLONE do Ubuntu-Cliente, com a placa 1 na rede interna "lab" e a placa 2 em NAT (internet temporária);
#   - o Ubuntu-Cliente original está DESLIGADO (o clone herdou o IP fixo 192.168.100.20).
#
# O que faz: instala Xfce mínimo + xrdp, troca a rede para DHCP, instala o serviço de primeiro boot, limpa tudo que
# não pode ser copiado para os clones (machine-id, chaves SSH, histórico) e tranca a conta da base.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Execute como root (sudo)." >&2; exit 1; }
AQUI="$(cd "$(dirname "$0")" && pwd)"
for f in lab-firstboot.sh lab-firstboot.service; do [ -f "$AQUI/$f" ] || { echo "Falta $AQUI/$f" >&2; exit 1; }; done
export DEBIAN_FRONTEND=noninteractive
ok()   { echo "[ OK  ] $*"; }
FALHAS=0
falha() { echo "[FALHA] $*"; FALHAS=$((FALHAS + 1)); }

echo "== 1/6  Pacotes (precisa de internet pela placa NAT) =="
apt-get update
# Xfce mínimo, sem GNOME: o clone usa 1 GiB de RAM no perfil "leve"
apt-get install -y --no-install-recommends xrdp xorgxrdp dbus-x11 xfce4-session xfwm4 xfce4-panel xfdesktop4 \
  xfce4-settings xfce4-terminal thunar mousepad adwaita-icon-theme ssl-cert polkitd
ok "pacotes instalados"

echo "== 2/6  xrdp + Xfce =="
adduser xrdp ssl-cert >/dev/null 2>&1 || true
install -d /etc/skel
printf 'xfce4-session\n' >/etc/skel/.xsession
chmod 0644 /etc/skel/.xsession
# evita a janela "Authentication required to create a color managed device" na sessão remota
install -d /etc/polkit-1/rules.d
cat >/etc/polkit-1/rules.d/45-lab-colord.rules <<'RULE'
polkit.addRule(function(action, subject) {
    if (action.id.indexOf("org.freedesktop.color-manager.") == 0) { return polkit.Result.YES; }
});
RULE
systemctl enable xrdp.service >/dev/null 2>&1
# sem tela local: o xrdp abre a sessão gráfica de cada usuário; sem GNOME/GDM ligado o clone gasta menos memória
systemctl set-default multi-user.target >/dev/null 2>&1
ok "xrdp habilitado; sessão = Xfce; alvo padrão = multi-user"

echo "== 3/6  Serviço de primeiro boot =="
install -o root -g root -m 0750 "$AQUI/lab-firstboot.sh" /usr/local/sbin/lab-firstboot
install -o root -g root -m 0644 "$AQUI/lab-firstboot.service" /etc/systemd/system/lab-firstboot.service
systemctl daemon-reload
systemctl enable lab-firstboot.service >/dev/null 2>&1
rm -rf /var/lib/lab-firstboot
install -d -m 0700 /var/lib/lab-firstboot
rm -f /var/log/lab-firstboot.log
ok "lab-firstboot habilitado"

echo "== 4/6  Limpeza: nada daqui pode ir para os clones =="
# a conta da base e as chaves dela (inclusive a que entra no servidor Debian) não são copiadas
for h in /home/*; do
  [ -d "$h" ] || continue
  rm -f "$h"/.ssh/id_* "$h"/.ssh/known_hosts* "$h"/.bash_history "$h"/.python_history 2>/dev/null || true
  rm -rf "$h"/convidado "$h"/para-ubuntu 2>/dev/null || true   # esta própria pasta e a cópia de trabalho
done
rm -f /root/.bash_history
if id vboxuser >/dev/null 2>&1; then usermod --lock --expiredate 1 vboxuser; ok "conta vboxuser trancada na base"; fi
sed -i 's/^AutomaticLogin/#AutomaticLogin/' /etc/gdm3/custom.conf 2>/dev/null || true
if [ -x /usr/sbin/sshd ]; then rm -f /etc/ssh/ssh_host_*; fi
: >/etc/machine-id                    # vazio: cada clone gera o seu no primeiro boot (o DHCP e o journal dependem disso)
rm -f /var/lib/dbus/machine-id
ln -sf /etc/machine-id /var/lib/dbus/machine-id
journalctl --rotate >/dev/null 2>&1 || true
journalctl --vacuum-time=1s >/dev/null 2>&1 || true
apt-get clean
rm -rf /var/lib/apt/lists/* /tmp/* 2>/dev/null || true
ok "limpeza feita"

echo "== 5/6  Rede: DHCP em qualquer placa Ethernet =="
if grep -qs "addresses" /etc/netplan/*.yaml 2>/dev/null; then
  falha "há endereço fixo em /etc/netplan/*.yaml; remova-o antes de usar esta base"
fi
if command -v nmcli >/dev/null 2>&1; then
  nmcli -t -f NAME,TYPE connection show | awk -F: '$2=="802-3-ethernet"{print $1}' | while read -r c; do nmcli connection delete "$c" >/dev/null; done
  # client-id = MAC: com o machine-id apagado e MAC novo por clone, o Kea enxerga cada clone como um cliente distinto
  nmcli connection add type ethernet con-name lab-dhcp ifname "*" ipv4.method auto ipv4.dhcp-client-id mac \
        ipv6.method ignore connection.autoconnect yes >/dev/null
  ok "perfil de rede lab-dhcp (DHCP, client-id=mac)"
else
  falha "nmcli não encontrado: configure DHCP manualmente"
fi

echo "== 6/6  Verificação final =="
systemctl is-enabled --quiet xrdp.service && ok "xrdp habilitado no boot" || falha "xrdp não está habilitado"
systemctl is-enabled --quiet lab-firstboot.service && ok "lab-firstboot habilitado no boot" || falha "lab-firstboot não está habilitado"
[ ! -s /etc/machine-id ] && ok "machine-id vazio" || falha "machine-id não está vazio"
ls /home/*/.ssh/id_* >/dev/null 2>&1 && falha "ainda há chave privada SSH em /home" || ok "nenhuma chave privada SSH em /home"
[ -x /usr/bin/startxfce4 ] && ok "Xfce instalado" || falha "Xfce não instalado"
[ "$(systemctl get-default)" = "multi-user.target" ] && ok "alvo padrão multi-user" || falha "alvo padrão incorreto"
bash -n /usr/local/sbin/lab-firstboot && ok "lab-firstboot sem erro de sintaxe" || falha "lab-firstboot com erro de sintaxe"
echo
if [ "$FALHAS" -eq 0 ]; then
  echo "Base pronta. Agora DESLIGUE esta VM:   poweroff"
  echo "Depois, no Windows: remova a placa NAT (modifyvm --nic2 none) e NÃO ligue mais esta base (para mudar a base, faça outra versão)."
else
  echo "$FALHAS verificação(ões) falharam: corrija antes de desligar." >&2
  exit 1
fi
