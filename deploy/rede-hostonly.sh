#!/bin/bash
# Configura a placa HOST-ONLY do Debian (192.168.56.10/24): o canal entre o console e o agente do Windows.
#   bash /opt/console/app/deploy/rede-hostonly.sh <interface>            # ex.: enp0s9
#   bash /opt/console/app/deploy/rede-hostonly.sh --desfazer <interface>
# Sem gateway e sem DNS: essa placa NÃO dá saída para lugar nenhum e não encaminha pacotes.
# Descubra o nome da interface nova com:  ip -br link   (a que não tem endereço IPv4 ainda)
set -euo pipefail
ETC="${LAB_ETC_DIR:-/etc}"
IP="192.168.56.10/24"

DESFAZER=0
if [ "${1:-}" = "--desfazer" ]; then DESFAZER=1; shift; fi
IFACE="${1:-}"
[[ "$IFACE" =~ ^[a-z][a-z0-9]{1,14}$ ]] || { echo "Uso: $0 [--desfazer] <interface>   (veja:  ip -br link)" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || [ -n "${LAB_ETC_DIR:-}" ] || { echo "Execute como root." >&2; exit 1; }
ip link show "$IFACE" >/dev/null 2>&1 || { echo "A interface $IFACE não existe. Confira com:  ip -br link" >&2; exit 1; }

usa_ifupdown() { [ -f "$ETC/network/interfaces" ] && command -v ifup >/dev/null 2>&1 && grep -qE '^\s*(iface|auto|allow-hotplug)\s' "$ETC/network/interfaces"; }
usa_nm() { command -v nmcli >/dev/null 2>&1 && nmcli -t -f RUNNING general 2>/dev/null | grep -q '^running'; }

if [ "$DESFAZER" -eq 1 ]; then
  if usa_ifupdown && [ -f "$ETC/network/interfaces.d/hostonly-lab" ]; then
    ifdown "$IFACE" 2>/dev/null || true
    rm -f "$ETC/network/interfaces.d/hostonly-lab"
  elif usa_nm; then
    nmcli connection delete hostonly-lab >/dev/null 2>&1 || true
  fi
  ip addr flush dev "$IFACE" 2>/dev/null || true
  echo "Configuração host-only removida de $IFACE."
  exit 0
fi

# nunca mexer na placa NAT (rota padrão) nem na rede interna do laboratório
if ip -4 route show default 2>/dev/null | grep -qE " dev $IFACE( |\$)"; then echo "RECUSADO: $IFACE tem a rota padrão (é a placa NAT)." >&2; exit 1; fi
if ip -4 addr show dev "$IFACE" 2>/dev/null | grep -q "inet 192.168.100\."; then echo "RECUSADO: $IFACE é a placa da rede interna do laboratório." >&2; exit 1; fi

if usa_ifupdown; then
  grep -qE '^\s*source(-directory)?\s+.*interfaces\.d' "$ETC/network/interfaces" || printf '\nsource /etc/network/interfaces.d/*\n' >> "$ETC/network/interfaces"
  mkdir -p "$ETC/network/interfaces.d"
  cat > "$ETC/network/interfaces.d/hostonly-lab" <<CONF
# Placa host-only: canal console <-> agente do Windows. Sem gateway.
auto $IFACE
iface $IFACE inet static
    address $IP
CONF
  ifup "$IFACE" 2>&1 || true
  METODO="ifupdown (/etc/network/interfaces.d/hostonly-lab)"
elif usa_nm; then
  nmcli connection delete hostonly-lab >/dev/null 2>&1 || true
  nmcli connection add type ethernet ifname "$IFACE" con-name hostonly-lab ipv4.method manual ipv4.addresses "$IP" \
        ipv4.never-default yes ipv6.method ignore connection.autoconnect yes >/dev/null
  nmcli connection up hostonly-lab >/dev/null
  METODO="NetworkManager (perfil hostonly-lab)"
else
  echo "Não reconheci o gerenciador de rede (nem ifupdown nem NetworkManager). Configure $IP em $IFACE à mão, SEM gateway." >&2
  exit 1
fi

if ip -4 addr show dev "$IFACE" | grep -q "inet ${IP%/*}/"; then
  echo "OK: $IFACE = $IP via $METODO"
else
  echo "ATENÇÃO: configurei via $METODO, mas $IFACE ainda não tem ${IP%/*}. Veja:  ip -br addr" >&2
  exit 1
fi
ping -c1 -W2 192.168.56.1 >/dev/null 2>&1 && echo "O Windows (192.168.56.1) respondeu ao ping." \
  || echo "O Windows não respondeu ao ping (normal: o firewall dele bloqueia ICMP). O teste de verdade é o agente, no guia."
