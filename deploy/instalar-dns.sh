#!/bin/bash
# Instala e restringe o BIND9 para o laboratório. Executar como root, no Debian:
#   bash /opt/console/app/deploy/instalar-dns.sh [IP_DO_SERVIDOR] [REDE_DO_LABORATORIO]
# Depois: bash deploy/instalar-agente.sh (agente v3) e  manage.py dns_inicializar  (aplica a zona inicial).
set -euo pipefail
IP="${1:-192.168.100.10}"
REDE="${2:-192.168.100.0/24}"
export DEBIAN_FRONTEND=noninteractive

# --force-confold: se o BIND já existia com arquivos de configuração alterados, mantém os do administrador
# (o script os copia para *.orig-n2 antes de reescrevê-los) em vez de parar numa pergunta do dpkg.
apt-get install -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold bind9 bind9-utils bind9-dnsutils

# cópias do que veio da distribuição (só na primeira execução; -n não sobrescreve)
for f in named.conf.options named.conf.local; do
  [ -e "/etc/bind/$f" ] && cp -n "/etc/bind/$f" "/etc/bind/$f.orig-n2"
done

cat > /etc/bind/named.conf.options <<CONF
// Gerenciado pelo Console N2 (instalar-dns.sh). Servidor autoritativo do laboratório
// com recursão SOMENTE para a rede interna: não é um resolvedor aberto.
acl "laboratorio" { 127.0.0.1; ${REDE}; };

options {
    directory "/var/cache/bind";
    listen-on { 127.0.0.1; ${IP}; };     // não escuta na interface NAT
    listen-on-v6 { none; };
    allow-query { laboratorio; };
    allow-recursion { laboratorio; };
    allow-query-cache { laboratorio; };
    allow-transfer { none; };
    recursion yes;
    dnssec-validation auto;
    version "none";
};
CONF

cat > /etc/bind/named.conf.local <<'CONF'
// Zonas do laboratório. Os arquivos são gerados pelo agente do Console N2.
zone "empresa.test" {
    type master;
    file "/etc/bind/db.empresa.test";
    allow-update { none; };
};
zone "100.168.192.in-addr.arpa" {
    type master;
    file "/etc/bind/db.192.168.100";
    allow-update { none; };
};
CONF

# zonas mínimas (serial 1) só para o BIND subir limpo; a zona real vem de `manage.py dns_inicializar`
SOA='$TTL 300
@ IN SOA ns1.empresa.test. admin.empresa.test. (
        1 ; serial
        3600 ; refresh
        600 ; retry
        86400 ; expire
        300 ) ; negative cache
@ IN NS ns1.empresa.test.'
[ -e /etc/bind/db.empresa.test ] || printf '%s\nns1 300 IN A %s\n' "$SOA" "$IP" > /etc/bind/db.empresa.test
[ -e /etc/bind/db.192.168.100 ] || printf '%s\n' "$SOA" > /etc/bind/db.192.168.100
chown root:bind /etc/bind/db.empresa.test /etc/bind/db.192.168.100
chmod 0644 /etc/bind/db.empresa.test /etc/bind/db.192.168.100

named-checkconf /etc/bind/named.conf
named-checkzone empresa.test /etc/bind/db.empresa.test
named-checkzone 100.168.192.in-addr.arpa /etc/bind/db.192.168.100

systemctl enable named.service
systemctl restart named.service
sleep 2
echo "named: $(systemctl is-active named.service)"
ss -lntup | grep -E ':53\b' || echo "ATENÇÃO: nada escutando na porta 53"
dig +short @"$IP" ns1.empresa.test A || true
