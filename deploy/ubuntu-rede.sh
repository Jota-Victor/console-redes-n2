#!/bin/bash
# Ubuntu-Cliente: alterna a rede interna entre IP FIXO e DHCP (reserva do Kea), guardando o que existia e revertendo sozinho
# se o DHCP não responder. Executar NO UBUNTU:
#   bash ubuntu-rede.sh estado                 # só mostra (não altera nada)
#   sudo bash ubuntu-rede.sh dhcp   [perfil]   # troca para DHCP (se não vier endereço em ~25 s, volta ao fixo sozinho)
#   sudo bash ubuntu-rede.sh estatico [perfil] # volta ao IP fixo (o que foi guardado; senão 192.168.100.20/24, DNS 192.168.100.10)
# Só mexe no perfil Ethernet ativo (NetworkManager). Não inicia outro cliente DHCP. O console da VM (janela do VirtualBox)
# continua funcionando mesmo sem rede.
set -u
MODO="${1:-estado}"
PERFIL_ARG="${2:-}"
ESTADO_DIR="${N2_ESTADO_DIR:-/var/lib/n2-rede}"
ESPERA="${N2_ESPERA:-25}"
IP_FIXO="${N2_IP_FIXO:-192.168.100.20/24}"
DNS_FIXO="${N2_DNS_FIXO:-192.168.100.10}"

ok()    { echo "[ OK  ] $*"; }
info()  { echo "[ ..  ] $*"; }
falha() { echo "[FALHA] $*" >&2; }

command -v nmcli >/dev/null 2>&1 || { falha "nmcli não encontrado (este script usa o NetworkManager)."; exit 1; }
case "$MODO" in estado|dhcp|estatico) ;; *) falha "modo inválido: use estado, dhcp ou estatico"; exit 2 ;; esac
if [ "$MODO" != "estado" ] && [ "$(id -u)" -ne 0 ]; then falha "rode com sudo para o modo '$MODO'."; exit 1; fi

# --- perfil e dispositivo -----------------------------------------------------------------------------------------
if [ -n "$PERFIL_ARG" ]; then
  PERFIL="$PERFIL_ARG"
else
  mapfile -t LISTA < <(nmcli -t -f NAME,TYPE connection show --active | awk -F: '$2=="802-3-ethernet"{print $1}')
  if [ "${#LISTA[@]}" -ne 1 ]; then
    falha "esperava 1 conexão Ethernet ativa e achei ${#LISTA[@]}. Conexões ativas:"
    nmcli -t -f NAME,TYPE,DEVICE connection show --active >&2
    falha "repita informando o nome: bash ubuntu-rede.sh $MODO \"<nome>\""
    exit 1
  fi
  PERFIL="${LISTA[0]}"
fi
DEV="$(nmcli -t -f NAME,DEVICE connection show --active | awk -F: -v n="$PERFIL" '$1==n{print $2; exit}')"
if [ -z "$DEV" ]; then falha "o perfil '$PERFIL' não está ativo em nenhum dispositivo."; exit 1; fi
SEGURO="$(printf '%s' "$PERFIL" | tr -c 'A-Za-z0-9_.-' '_')"
ARQ="$ESTADO_DIR/$SEGURO.bak"

campo() { nmcli -g "$1" connection show "$PERFIL" 2>/dev/null | head -n1; }
tem_ipv4() { ip -4 -o addr show dev "$DEV" 2>/dev/null | grep -q 'inet '; }
espera_ipv4() {
  local i=0
  while [ "$i" -lt "$ESPERA" ]; do tem_ipv4 && return 0; sleep 1; i=$((i + 1)); done
  return 1
}
mostrar() {
  echo "Perfil: $PERFIL   Dispositivo: $DEV"
  echo "  método:   $(campo ipv4.method)"
  echo "  endereços (perfil): $(campo ipv4.addresses)"
  echo "  DNS (perfil):       $(campo ipv4.dns)"
  echo "  endereço IPv4 agora: $(ip -4 -o addr show dev "$DEV" 2>/dev/null | awk '{print $4}' | paste -sd' ' -)"
  echo "  dados recebidos por DHCP:"
  nmcli -f DHCP4 device show "$DEV" 2>/dev/null | grep -E "dhcp_server_identifier|ip_address|domain_name_servers|domain_name |dhcp_lease_time|routers" \
    | sed 's/^/    /' || true
  if [ -f "$ARQ" ]; then echo "  cópia da configuração fixa original: $ARQ"; fi
  return 0
}

guardar_fixa() {
  [ -f "$ARQ" ] && return 0                     # nunca sobrescreve a primeira cópia
  [ "$(campo ipv4.method)" = "manual" ] || return 0
  install -d -m 0700 "$ESTADO_DIR"
  {
    echo "addresses=$(campo ipv4.addresses)"
    echo "gateway=$(campo ipv4.gateway)"
    echo "dns=$(campo ipv4.dns)"
  } >"$ARQ"
  chmod 0600 "$ARQ"
  ok "configuração fixa atual guardada em $ARQ"
}
valor() { grep -m1 "^$1=" "$ARQ" 2>/dev/null | cut -d= -f2-; }
valida() { printf '%s' "$1" | grep -qE '^[0-9./, ]*$'; }

aplicar_fixa() {
  local a="$IP_FIXO" g="" d="$DNS_FIXO"
  if [ -f "$ARQ" ]; then
    local ga gg gd
    ga="$(valor addresses)"; gg="$(valor gateway)"; gd="$(valor dns)"
    if [ -n "$ga" ] && valida "$ga" && valida "$gg" && valida "$gd"; then a="$ga"; g="$gg"; d="$gd"; fi
  fi
  nmcli connection modify "$PERFIL" ipv4.method manual ipv4.addresses "$a" ipv4.gateway "$g" ipv4.dns "$d" ipv4.ignore-auto-dns yes \
    || { falha "não consegui gravar a configuração fixa."; return 1; }
  nmcli connection up "$PERFIL" >/dev/null || { falha "não consegui reativar '$PERFIL'."; return 1; }
  ok "IP fixo restaurado: $a (DNS $d)"
}

case "$MODO" in
  estado)
    mostrar
    ;;
  dhcp)
    guardar_fixa
    info "trocando '$PERFIL' para DHCP..."
    nmcli connection modify "$PERFIL" ipv4.method auto ipv4.addresses "" ipv4.gateway "" ipv4.dns "" ipv4.dns-search "" \
      ipv4.ignore-auto-dns no || { falha "não consegui gravar a configuração."; exit 1; }
    nmcli connection up "$PERFIL" >/dev/null || info "reativação devolveu erro; conferindo o endereço mesmo assim"
    if espera_ipv4; then
      ok "endereço recebido por DHCP"
      mostrar
    else
      falha "nenhum endereço em ${ESPERA}s (o Kea respondeu?). Voltando ao IP fixo para não perder a rede."
      aplicar_fixa
      exit 1
    fi
    ;;
  estatico)
    aplicar_fixa || exit 1
    espera_ipv4 && mostrar || { falha "o endereço fixo não apareceu em ${ESPERA}s."; exit 1; }
    ;;
esac
