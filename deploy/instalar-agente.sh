#!/bin/bash
# Instala o agente de controle. Executar como root, no Debian:  bash /opt/console/app/deploy/instalar-agente.sh
set -euo pipefail
cd "$(dirname "$0")/.."
install -o root -g root -m 0750 agente/console_agente.py /usr/local/sbin/console-agente
install -o root -g root -m 0644 deploy/console-agente.service /etc/systemd/system/console-agente.service
systemctl daemon-reload
systemctl enable console-agente.service
systemctl restart console-agente.service  # reinicia também numa reinstalação (código novo)
sleep 1
echo "estado: $(systemctl is-active console-agente.service)"
ls -l /run/console-agente/
