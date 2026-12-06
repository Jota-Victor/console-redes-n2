#!/bin/bash
# Inventário de uma VM Linux (Debian ou Ubuntu) para a documentação de infraestrutura (seção 9.2 do enunciado).
# Só LÊ; não altera nada e não imprime segredos. Uso:   bash tools/inventario.sh > inventario-$(hostname).txt
set -u
t() { echo; echo "== $* =="; }
echo "Inventário gerado em $(date -Is) por $(id -un)@$(hostname)"
t "Sistema";            . /etc/os-release 2>/dev/null && echo "$PRETTY_NAME"; uname -sr
t "Recursos";           echo "vCPUs: $(nproc)"; free -m | awk 'NR==2{print "RAM: "$2" MiB (livre "$7" MiB)"}'; df -h / | awk 'NR==2{print "Disco /: "$2" (usado "$3", livre "$4")"}'
t "Interfaces, MACs e IPs (ip -br)"; ip -br link; ip -br -4 addr
t "Rotas";              ip -4 route
t "DNS em uso";         resolvectl status 2>/dev/null | grep -E "Link|DNS Server|DNS Domain" || grep -v '^#' /etc/resolv.conf
t "Portas em escuta (TCP/UDP)"; ss -lntu 2>/dev/null | awk 'NR==1 || /LISTEN|UNCONN/'
t "Serviços do projeto (systemctl is-active)"
for u in console console-agente apache2 vsftpd postfix dovecot ssh named kea-dhcp4-server NetworkManager networking; do
  printf '%-22s %s\n' "$u" "$(systemctl is-active "$u" 2>/dev/null || true)"
done
t "Versões"
for c in "python3 --version" "named -v" "kea-dhcp4 -V" "tc -V" "apache2 -v" "git --version"; do
  printf '%-22s ' "${c%% *}"; $c 2>&1 | head -1
done
