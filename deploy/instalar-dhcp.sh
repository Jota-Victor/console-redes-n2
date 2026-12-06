#!/bin/bash
# Instala o Kea DHCPv4 para a rede interna do laboratório. Executar como root, no Debian:
#   bash /opt/console/app/deploy/instalar-dhcp.sh [IP_DO_SERVIDOR]
# Depois:  bash deploy/instalar-agente.sh   e   manage.py dhcp_inicializar --ubuntu-mac <MAC do Ubuntu-Cliente>
#
# Cuidados (o DHCP é o serviço que mais prejudica a rede se for instalado errado):
#   1. O Kea só pode escutar na interface da REDE INTERNA (a que tem o IP do servidor). Nunca na NAT.
#   2. A configuração que vem do pacote escuta em eth0; por isso ela é trocada ANTES de o serviço subir.
#   3. Não pode haver outro servidor DHCP respondendo no mesmo segmento (dois servidores = clientes com IPs trocados).
set -euo pipefail
IP="${1:-192.168.100.10}"
export DEBIAN_FRONTEND=noninteractive

# --- 1. interface da rede interna: a que tem o IP do servidor ----------------------------------------------------
IFACE="$(ip -o -4 addr show | awk -v ip="$IP" '{split($4,a,"/"); if (a[1]==ip) {print $2; exit}}')"
if [ -z "$IFACE" ]; then
  echo "ERRO: nenhuma interface tem o endereço $IP. Confira a placa interna (ip -br addr)." >&2
  exit 1
fi
echo "interface da rede interna: $IFACE ($IP)"

# --- 2. outro servidor DHCP neste computador? ------------------------------------------------------------------------
OUTRO=0
for u in isc-dhcp-server dnsmasq udhcpd; do
  if systemctl is-active --quiet "$u" 2>/dev/null; then
    echo "ATENÇÃO: o serviço $u está ativo neste computador e pode responder DHCP. Pare-o: systemctl disable --now $u" >&2
    OUTRO=1
  fi
done
if ss -lunp 2>/dev/null | awk '$5 ~ /:67$/' | grep -v kea-dhcp4 | grep -q .; then
  echo "ATENÇÃO: já existe um processo na porta UDP 67 que não é o Kea:" >&2
  ss -lunp | awk '$5 ~ /:67$/' >&2
  OUTRO=1
fi

# --- 3. instalar e preparar ------------------------------------------------------------------------------------------------
apt-get install -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold kea-dhcp4-server
systemctl stop kea-dhcp4-server.service 2>/dev/null || true   # o pacote pode ter subido com a config de fábrica

[ -e /etc/kea/kea-dhcp4.conf ] && cp -n /etc/kea/kea-dhcp4.conf /etc/kea/kea-dhcp4.conf.orig-n2

# Configuração-base SEGURA: escuta só na interface interna e ainda não atende nenhuma sub-rede.
# A configuração real (faixa, reservas, DNS) é escrita e validada pelo console (agente → kea-dhcp4 -t).
cat > /etc/kea/kea-dhcp4.conf <<CONF
{
  "Dhcp4": {
    "interfaces-config": { "interfaces": [ "$IFACE" ] },
    "lease-database": { "type": "memfile", "persist": true, "name": "/var/lib/kea/kea-leases4.csv", "lfc-interval": 3600 },
    "valid-lifetime": 3600,
    "subnet4": [],
    "loggers": [ { "name": "kea-dhcp4", "output_options": [ { "output": "syslog" } ], "severity": "INFO" } ]
  }
}
CONF
chown root:root /etc/kea/kea-dhcp4.conf
chmod 0644 /etc/kea/kea-dhcp4.conf

install -d -m 0750 /var/lib/kea
if getent passwd _kea >/dev/null; then chown -R _kea:_kea /var/lib/kea; fi

# O perfil AppArmor do kea-dhcp4 (Debian 13) impede o root de abrir /etc/kea (dono _kea, 0750): o teste roda como _kea.
if getent passwd _kea >/dev/null; then runuser -u _kea -- kea-dhcp4 -t /etc/kea/kea-dhcp4.conf; else kea-dhcp4 -t /etc/kea/kea-dhcp4.conf; fi

# habilita no boot, mas NÃO inicia agora: quem coloca no ar é o console, com a configuração validada e conferida
systemctl enable kea-dhcp4-server.service
echo
echo "Kea instalado e desabilitado até a primeira configuração (interface: $IFACE)."
echo "Próximo passo:  runuser -u console -- /opt/console/app/bin/manage dhcp_inicializar --ubuntu-mac <MAC>"
if [ "$OUTRO" -ne 0 ]; then
  echo "RESOLVA os avisos acima antes de continuar." >&2
  exit 2
fi
echo "No computador físico, confirme que o VirtualBox não tem servidor DHCP na rede interna 'lab':  VBoxManage list dhcpservers"
