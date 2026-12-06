#!/bin/bash
# Registra no console o segredo compartilhado com o agente do host (Windows) e o endereço do agente.
# Executar como root, no Debian, DEPOIS de copiar o segredo do Windows (sem digitar):
#   (no Windows)  scp -P 2222 "$env:USERPROFILE\LabAgente\segredo.txt" administrador@127.0.0.1:/tmp/lab-segredo.txt
#   (no Debian)   bash /opt/console/app/deploy/configurar-lab.sh [URL_DO_AGENTE]
# O segredo não é impresso nem vai para o histórico; o arquivo temporário é apagado.
set -euo pipefail
ENV="${CONSOLE_ENV_FILE:-/etc/console/console.env}"
TMP="${LAB_SEGREDO_TMP:-/tmp/lab-segredo.txt}"
URL="${1:-http://192.168.56.1:8765}"

[ "$(id -u)" -eq 0 ] || [ -n "${CONSOLE_ENV_FILE:-}" ] || { echo "Execute como root." >&2; exit 1; }
[ -f "$ENV" ] || { echo "Não achei $ENV (o console está instalado?)." >&2; exit 1; }
[ -f "$TMP" ] || { echo "Não achei $TMP. Copie o segredo do Windows com o scp indicado no guia." >&2; exit 1; }
[[ "$URL" =~ ^http://[0-9.]+:[0-9]{2,5}$ ]] || { echo "URL do agente fora do padrão (ex.: http://192.168.56.1:8765): $URL" >&2; exit 1; }

# tira o BOM e as quebras de linha que o PowerShell possa ter gravado; espaços DENTRO do valor tornam o segredo inválido
SEGREDO="$(sed '1s/^\xEF\xBB\xBF//' "$TMP" | tr -d '\r\n')"
if ! [[ "$SEGREDO" =~ ^[[:space:]]*[A-Za-z0-9]{32,128}[[:space:]]*$ ]]; then
  echo "O arquivo não contém um segredo válido (32 a 128 letras/dígitos). Nada foi alterado." >&2
  exit 1
fi
SEGREDO="${SEGREDO//[[:space:]]/}"

cp -p "$ENV" "$ENV.bak-lab"
trocar() {  # trocar CHAVE VALOR: remove a linha antiga (se houver) e acrescenta a nova
  grep -v "^$1=" "$ENV" > "$ENV.novo" || true
  printf '%s=%s\n' "$1" "$2" >> "$ENV.novo"
  cat "$ENV.novo" > "$ENV"      # preserva dono e permissões do arquivo original
  rm -f "$ENV.novo"
}
trocar CONSOLE_LAB_SEGREDO "$SEGREDO"
trocar CONSOLE_LAB_AGENTE_URL "$URL"
unset SEGREDO
shred -u "$TMP" 2>/dev/null || rm -f "$TMP"

echo "Segredo e URL do agente gravados em $ENV (backup: $ENV.bak-lab)."
echo "Permissões: $(stat -c '%a %U:%G' "$ENV")"
echo "Reinicie o console para valer:  systemctl restart console"
