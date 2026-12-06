#!/bin/bash
# Debian (root): reúne em /tmp/para-ubuntu os arquivos que o Ubuntu-Cliente precisa (ele não tem internet nem git).
#   bash /opt/console/app/deploy/pacote-ubuntu.sh
# Depois, NO UBUNTU:  scp -r -i ~/.ssh/id_ed25519_redes_n1 administrador@192.168.100.10:/tmp/para-ubuntu ~/
# Só copia scripts e ferramentas. Nenhum segredo, banco ou configuração do console entra aqui.
set -eu
APP="${N2_APP:-/opt/console/app}"
DEST="${N2_DEST:-/tmp/para-ubuntu}"
for f in deploy/ubuntu-rede.sh tools/qos_medidor.py tools/evidencia.sh tools/verificar_lab.py tools/verificar_console.py tools/inventario.sh \
         lab-host/convidado/preparar-base.sh lab-host/convidado/lab-firstboot.sh lab-host/convidado/lab-firstboot.service; do
  [ -f "$APP/$f" ] || { echo "Falta $APP/$f (o pacote foi extraído em $APP?)." >&2; exit 1; }
done
rm -rf "$DEST"
install -d -m 0755 "$DEST" "$DEST/convidado"
cp "$APP/deploy/ubuntu-rede.sh" "$APP/tools/qos_medidor.py" "$APP/tools/evidencia.sh" "$APP/tools/verificar_lab.py" \
   "$APP/tools/verificar_console.py" "$APP/tools/inventario.sh" "$DEST/"
cp "$APP/lab-host/convidado/preparar-base.sh" "$APP/lab-host/convidado/lab-firstboot.sh" \
   "$APP/lab-host/convidado/lab-firstboot.service" "$DEST/convidado/"
chmod -R a+rX "$DEST"
echo "Pronto em $DEST:"
ls -R "$DEST"
