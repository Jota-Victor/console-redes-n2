#!/bin/bash
# Registra uma evidência com versão, ambiente, ação e resultado (o enunciado não aceita captura solta, sem contexto).
#   bash tools/evidencia.sh <ID> "<descrição>" -- <comando> [argumentos...]
# Exemplo:  bash tools/evidencia.sh T-DNS-01 "consulta do Ubuntu ao registro criado" -- dig +short @192.168.100.10 teste.empresa.test
# Grava evidencias/<ID>_<data-hora>.txt. O comando roda SEM shell (argumentos literais). Senhas/segredos óbvios são mascarados,
# mas CONFIRA o arquivo antes do commit (git diff --cached).
set -u
[ $# -ge 4 ] && [ "$3" = "--" ] || { echo 'Uso: evidencia.sh <ID> "<descrição>" -- <comando> [args...]' >&2; exit 2; }
ID="$1"; DESC="$2"; shift 3
[[ "$ID" =~ ^[A-Z][A-Za-z0-9-]{1,20}$ ]] || { echo "ID inválido (ex.: T-DNS-01)." >&2; exit 2; }
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
PASTA="${EVIDENCIAS_DIR:-$RAIZ/evidencias}"
mkdir -p "$PASTA"
ARQ="$PASTA/${ID}_$(date +%Y%m%d-%H%M%S).txt"
# Em máquinas sem git (o Ubuntu), informe a versão implantada:  export N2_VERSAO=<hash curto do commit>
VERSAO="${N2_VERSAO:-$(git -C "$RAIZ" describe --tags --always --dirty 2>/dev/null || echo 'sem-git')}"
COMMIT="${N2_VERSAO:-$(git -C "$RAIZ" rev-parse --short HEAD 2>/dev/null || echo '-')}"
mascarar() { sed -E 's/((senha|password|passwd|secret|segredo|token)[A-Za-z_]*[=: ]+)[^[:space:]]+/\1***/Ig; s/[0-9a-f]{64}/<64-hex-oculto>/g'; }
{
  echo "Evidência : $ID"
  echo "Descrição : $DESC"
  echo "Versão    : $VERSAO (commit $COMMIT)"
  echo "Ambiente  : $(id -un)@$(hostname) · $(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-$(uname -s)}") · kernel $(uname -r)"
  echo "Data/hora : $(date -Is)"
  echo "Ação      : $*" | mascarar
  echo "--- saída ---"
} > "$ARQ"
"$@" 2>&1 | mascarar >> "$ARQ"
RC=${PIPESTATUS[0]}
{
  echo "--- fim ---"
  echo "Código de saída: $RC"
  echo "Resultado (preencher à mão: APROVADO / REPROVADO e por quê): "
} >> "$ARQ"
cat "$ARQ"
echo
echo "Evidência gravada em: $ARQ"
exit "$RC"
