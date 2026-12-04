#!/usr/bin/python3
"""Agente de controle do Console N2: iniciar, parar e reiniciar serviços SEM depender do SSH.

Roda como root, só com a biblioteca padrão. Escuta apenas num socket Unix local; quem conecta é
identificado pelo kernel (SO_PEERCRED), não por senha. Aceita só operações fixas sobre uma lista
fixa de serviços; nada do que o cliente envia vira comando de shell.
Protocolo: uma linha JSON por pedido e uma linha JSON de resposta.
  {"op": "ping"} | {"op": "status"|"start"|"stop"|"restart", "servico": "<chave>"}
"""

import json
import logging
import os
import pwd
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

VERSAO = "1"
# chave usada pelo console -> unidade systemd. O próprio console e este agente NÃO estão na lista.
SERVICOS = {
    "apache": "apache2.service",
    "vsftpd": "vsftpd.service",
    "postfix": "postfix@-.service",
    "dovecot": "dovecot.service",
    "ssh": "ssh.service",
}
ACOES = ("start", "stop", "restart")
LIMITE_PEDIDO = 4096
log = logging.getLogger("console-agente")


def _agora():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Configuracao:
    def __init__(self):
        self.socket = os.environ.get("AGENTE_SOCKET", "/run/console-agente/agente.sock")
        self.systemctl = os.environ.get("AGENTE_SYSTEMCTL", "/usr/bin/systemctl")
        self.usuario_console = os.environ.get("AGENTE_USUARIO_CONSOLE", "console")
        self.timeout_acao = int(os.environ.get("AGENTE_TIMEOUT_ACAO", 30))
        self.servicos = dict(SERVICOS)


class Manipulador(socketserver.StreamRequestHandler):
    timeout = 10  # segundos para o cliente enviar o pedido

    def handle(self):
        _, uid, _ = struct.unpack("3i", self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        if uid not in self.server.uids_permitidos:
            log.warning("recusado: uid=%s não autorizado", uid)
            return self._responder({"ok": False, "erro": "nao_autorizado", "mensagem": "Origem não autorizada."})
        try:
            linha = self.rfile.readline(LIMITE_PEDIDO + 1)
        except OSError:
            return
        if len(linha) > LIMITE_PEDIDO:
            return self._responder({"ok": False, "erro": "pedido_grande", "mensagem": "Pedido grande demais."})
        try:
            pedido = json.loads(linha.decode("utf-8"))
            if not isinstance(pedido, dict):
                raise ValueError
        except ValueError:
            return self._responder({"ok": False, "erro": "pedido_invalido", "mensagem": "Pedido inválido."})
        inicio = time.monotonic()
        resposta = self.server.processar(pedido)
        log.info("uid=%s op=%s servico=%s ok=%s erro=%s ms=%d", uid, str(pedido.get("op"))[:10],
                 str(pedido.get("servico"))[:20], resposta.get("ok"), resposta.get("erro", "-"),
                 (time.monotonic() - inicio) * 1000)
        self._responder(resposta)

    def _responder(self, resposta):
        try:
            self.wfile.write(json.dumps(resposta).encode("utf-8") + b"\n")
        except OSError:
            pass  # o cliente desistiu


class ServidorAgente(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, cfg, uids_permitidos):
        self.cfg = cfg
        self.uids_permitidos = set(uids_permitidos)
        self._travas = {chave: threading.Lock() for chave in cfg.servicos}
        pasta = os.path.dirname(cfg.socket)
        os.makedirs(pasta, exist_ok=True)
        if os.path.exists(cfg.socket):
            os.unlink(cfg.socket)
        super().__init__(cfg.socket, Manipulador)

    # --- operações -----------------------------------------------------------------------
    def _systemctl(self, args, timeout):
        return subprocess.run(
            [self.cfg.systemctl, *args], capture_output=True, text=True, timeout=timeout, check=False,
            env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"},
        )

    def _estado(self, unidade):
        r = self._systemctl(["show", unidade, "-p", "LoadState", "-p", "ActiveState", "-p", "SubState", "--no-pager"], 5)
        dados = dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l)
        if r.returncode != 0 or dados.get("LoadState") != "loaded":
            return None
        return {"estado": dados.get("ActiveState", "unknown"), "subestado": dados.get("SubState", "?")}

    def processar(self, pedido):
        op, chave = pedido.get("op"), pedido.get("servico")
        if op == "ping":
            return {"ok": True, "dados": {"versao": VERSAO, "hora": _agora()}}
        if op not in ("status", *ACOES):
            return {"ok": False, "erro": "operacao_invalida", "mensagem": "Operação não permitida."}
        if not isinstance(chave, str) or chave not in self.cfg.servicos:
            return {"ok": False, "erro": "servico_invalido", "mensagem": "Serviço não permitido."}
        unidade = self.cfg.servicos[chave]
        try:
            if op == "status":
                estado = self._estado(unidade)
                if estado is None:
                    return {"ok": False, "erro": "unidade_ausente", "mensagem": "Unidade não encontrada."}
                return {"ok": True, "dados": {"servico": chave, "unidade": unidade, **estado, "hora": _agora()}}
            trava = self._travas[chave]
            if not trava.acquire(blocking=False):  # defesa extra: o console também impede a concorrência
                return {"ok": False, "erro": "ocupado", "mensagem": "Já há uma ação em andamento neste serviço."}
            try:
                r = self._systemctl([op, unidade], self.cfg.timeout_acao)
            finally:
                trava.release()
            if r.returncode != 0:
                return {"ok": False, "erro": "falhou", "mensagem": (r.stderr.strip() or "systemctl falhou")[:200]}
            return {"ok": True, "dados": {"servico": chave, "unidade": unidade, "acao": op, "hora": _agora()}}
        except subprocess.TimeoutExpired:
            return {"ok": False, "erro": "timeout", "mensagem": "O systemd não concluiu no prazo."}
        except OSError:
            return {"ok": False, "erro": "interno", "mensagem": "Falha ao executar o systemctl."}

    def preparar_permissoes(self, gid):
        """Pasta e socket acessíveis só por root e pelo grupo do console."""
        pasta = os.path.dirname(self.cfg.socket)
        os.chown(pasta, 0, gid)
        os.chmod(pasta, 0o750)
        os.chown(self.cfg.socket, 0, gid)
        os.chmod(self.cfg.socket, 0o660)


def main():
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    cfg = Configuracao()
    try:
        conta = pwd.getpwnam(cfg.usuario_console)
    except KeyError:
        sys.exit(f"usuário {cfg.usuario_console!r} não existe")
    servidor = ServidorAgente(cfg, {0, conta.pw_uid})
    servidor.preparar_permissoes(conta.pw_gid)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=servidor.shutdown, daemon=True).start())
    log.info("agente %s pronto em %s (serviços: %s)", VERSAO, cfg.socket, ", ".join(cfg.servicos))
    try:
        servidor.serve_forever()
    finally:
        servidor.server_close()
        if os.path.exists(cfg.socket):
            os.unlink(cfg.socket)


if __name__ == "__main__":
    main()
