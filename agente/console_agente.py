#!/usr/bin/python3
"""Agente de controle do Console N2: iniciar, parar e reiniciar serviços SEM depender do SSH.

Roda como root, só com a biblioteca padrão. Escuta apenas num socket Unix local; quem conecta é
identificado pelo kernel (SO_PEERCRED), não por senha. Aceita só operações fixas sobre uma lista
fixa de serviços; nada do que o cliente envia vira comando de shell.
Protocolo: uma linha JSON por pedido e uma linha JSON de resposta.
  {"op": "ping"} | {"op": "status"|"start"|"stop"|"restart", "servico": "<chave>"}
  {"op": "config_ler"|"config_aplicar"|"config_restaurar", "parametro": "<serv.param>", ...}
Configurações: só os parâmetros da tabela PARAMETROS, com faixa validada aqui também; cada aplicação
guarda uma cópia do arquivo anterior, valida, recarrega e, se algo falhar, restaura a cópia.
"""

import json
import logging
import os
import pwd
import re
import shutil
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

VERSAO = "2"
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
CABECALHO = "# Gerenciado pelo Console N2 (agente de controle). Não edite à mão.\n"
ID_VALIDO = re.compile(r"^[a-z0-9-]{1,40}$")
# Parâmetros alteráveis. Não existe campo livre: só estas chaves, nestes arquivos, nestas faixas.
PARAMETROS = {
    "vsftpd.max_clients": {
        "servico": "vsftpd", "minimo": 1, "maximo": 2000, "tipo": "chave_valor",
        "arquivo": "/etc/vsftpd.conf", "chave": "max_clients", "padrao": "2000",
        "validar": None,  # o vsftpd não tem verificador de sintaxe: o valor é um inteiro dentro da faixa
        "aplicar": ("systemctl", ["restart", "vsftpd.service"]),
    },
    "postfix.message_size_limit": {
        "servico": "postfix", "minimo": 1048576, "maximo": 52428800, "tipo": "postconf",
        "arquivo": "/etc/postfix/main.cf", "chave": "message_size_limit",
        "validar": ("postfix", ["check"]), "aplicar": ("postfix", ["reload"]),
        "ler": ("postconf", ["-h", "message_size_limit"]),
    },
    "dovecot.mail_max_userip_connections": {
        "servico": "dovecot", "minimo": 1, "maximo": 50, "tipo": "dropin",
        "arquivo": "/etc/dovecot/conf.d/99-console-limites.conf", "chave": "mail_max_userip_connections",
        "formato": "{chave} = {valor}\n", "validar": ("doveconf", ["-n"]),
        "aplicar": ("systemctl", ["reload", "dovecot.service"]),
        "ler": ("doveconf", ["-h", "mail_max_userip_connections"]),
    },
    "ssh.MaxAuthTries": {
        "servico": "ssh", "minimo": 1, "maximo": 10, "tipo": "dropin",
        # "05-" vem antes de "10-console.conf": no OpenSSH vale o primeiro valor lido
        "arquivo": "/etc/ssh/sshd_config.d/05-console-tentativas.conf", "chave": "MaxAuthTries",
        "formato": "{chave} {valor}\n", "validar": ("sshd", ["-t"]),
        "aplicar": ("systemctl", ["reload", "ssh.service"]), "ler": ("sshd", ["-T"]),
    },
}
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
        self.raiz = os.environ.get("AGENTE_RAIZ", "")  # prefixo dos caminhos (usado nos testes)
        self.backups = os.environ.get("AGENTE_BACKUPS", "/var/lib/console-agente/backups")
        self.bins = {
            "systemctl": self.systemctl, "postfix": "/usr/sbin/postfix", "postconf": "/usr/sbin/postconf",
            "doveconf": "/usr/bin/doveconf", "sshd": "/usr/sbin/sshd",
        }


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
        log.info("uid=%s op=%s alvo=%s ok=%s erro=%s ms=%d", uid, str(pedido.get("op"))[:16],
                 str(pedido.get("servico") or pedido.get("parametro"))[:40], resposta.get("ok"), resposta.get("erro", "-"),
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

    # --- configurações -----------------------------------------------------------------------
    def _arq(self, parametro):
        return self.cfg.raiz + PARAMETROS[parametro]["arquivo"]

    def _executar(self, comando, timeout=20):
        nome, args = comando
        return subprocess.run(
            [self.cfg.bins[nome], *args], capture_output=True, text=True, timeout=timeout, check=False,
            env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"},
        )

    @staticmethod
    def _gravar_atomico(caminho, texto, modelo=None):
        pasta, nome = os.path.split(caminho)
        os.makedirs(pasta, exist_ok=True)
        tmp = os.path.join(pasta, f".{nome}.console-tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(texto)
        if modelo and os.path.exists(modelo):
            shutil.copymode(modelo, tmp)
            try:
                st = os.stat(modelo)
                os.chown(tmp, st.st_uid, st.st_gid)
            except PermissionError:
                pass
        else:
            os.chmod(tmp, 0o644)
        os.replace(tmp, caminho)

    def _snapshot(self, parametro, id_):
        pasta = os.path.join(self.cfg.backups, parametro, id_)
        os.makedirs(pasta, mode=0o700, exist_ok=True)
        origem = self._arq(parametro)
        existia = os.path.exists(origem)
        if existia:
            shutil.copy2(origem, os.path.join(pasta, "arquivo.bak"))
        with open(os.path.join(pasta, "manifesto.json"), "w") as f:
            json.dump({"parametro": parametro, "arquivo": PARAMETROS[parametro]["arquivo"],
                       "existia": existia, "hora": _agora()}, f)

    def _restaurar_snapshot(self, parametro, id_):
        pasta = os.path.join(self.cfg.backups, parametro, id_)
        with open(os.path.join(pasta, "manifesto.json")) as f:
            manifesto = json.load(f)
        destino = self._arq(parametro)
        if manifesto["existia"]:
            with open(os.path.join(pasta, "arquivo.bak"), encoding="utf-8") as f:
                self._gravar_atomico(destino, f.read(), modelo=destino)
        elif os.path.exists(destino):
            os.unlink(destino)

    def _escrever_valor(self, parametro, valor):
        p, destino = PARAMETROS[parametro], self._arq(parametro)
        if p["tipo"] == "postconf":
            r = self._executar(("postconf", ["-e", f"{p['chave']}={valor}"]))
            if r.returncode != 0:
                raise OSError(r.stderr.strip()[:200] or "postconf falhou")
        elif p["tipo"] == "dropin":
            self._gravar_atomico(destino, CABECALHO + p["formato"].format(chave=p["chave"], valor=valor))
        else:  # chave_valor: troca a primeira linha ativa da chave ou acrescenta ao fim
            texto = open(destino, encoding="utf-8").read() if os.path.exists(destino) else ""
            novo, n = re.subn(rf"(?m)^[ \t]*{re.escape(p['chave'])}[ \t]*=.*$", f"{p['chave']}={valor}", texto, count=1)
            if n == 0:
                novo = texto + ("" if texto.endswith("\n") or not texto else "\n") + f"{p['chave']}={valor}\n"
            self._gravar_atomico(destino, novo, modelo=destino)

    def _ler_valor(self, parametro):
        p = PARAMETROS[parametro]
        if p["tipo"] == "chave_valor":
            arq = self._arq(parametro)
            if os.path.exists(arq):
                for linha in open(arq, encoding="utf-8"):
                    m = re.match(rf"^[ \t]*{re.escape(p['chave'])}[ \t]*=[ \t]*(\S+)", linha)
                    if m:
                        return m.group(1)
            return p["padrao"]
        r = self._executar(p["ler"])
        if r.returncode != 0:
            raise OSError("leitura falhou")
        if p["chave"] == "MaxAuthTries":  # sshd -T lista "chave valor" em minúsculas
            for linha in r.stdout.splitlines():
                if linha.lower().startswith(p["chave"].lower() + " "):
                    return linha.split()[1]
            raise OSError("chave ausente na saída do sshd -T")
        return r.stdout.strip()

    def _validar_e_aplicar(self, parametro):
        """Valida o arquivo já alterado e recarrega o serviço. Retorna None se tudo certo, ou (erro, msg)."""
        p = PARAMETROS[parametro]
        if p["validar"]:
            r = self._executar(p["validar"])
            if r.returncode != 0:
                return "validacao", (r.stderr.strip() or r.stdout.strip() or "validação falhou")[:300]
        r = self._executar(p["aplicar"], self.cfg.timeout_acao)
        if r.returncode != 0:
            return "aplicacao", (r.stderr.strip() or "o serviço não aceitou a configuração")[:300]
        return None

    def _config(self, op, pedido):
        parametro, id_ = pedido.get("parametro"), pedido.get("id")
        if not isinstance(parametro, str) or parametro not in PARAMETROS:
            return {"ok": False, "erro": "parametro_invalido", "mensagem": "Parâmetro não permitido."}
        p = PARAMETROS[parametro]
        try:
            if op == "config_ler":
                return {"ok": True, "dados": {"parametro": parametro, "valor": self._ler_valor(parametro)}}
            if not isinstance(id_, str) or not ID_VALIDO.match(id_):
                return {"ok": False, "erro": "id_invalido", "mensagem": "Identificador de cópia inválido."}
            valor = pedido.get("valor")
            if op == "config_aplicar":
                if not isinstance(valor, str) or not re.fullmatch(r"\d{1,10}", valor) \
                        or not p["minimo"] <= int(valor) <= p["maximo"]:
                    return {"ok": False, "erro": "valor_invalido",
                            "mensagem": f"Valor fora da faixa {p['minimo']}–{p['maximo']}."}
            trava = self._travas[p["servico"]]
            if not trava.acquire(blocking=False):
                return {"ok": False, "erro": "ocupado", "mensagem": "Já há uma ação em andamento neste serviço."}
            try:
                if op == "config_aplicar":
                    self._snapshot(parametro, id_)  # cópia da configuração anterior
                    try:
                        self._escrever_valor(parametro, valor)
                    except OSError as e:
                        self._restaurar_snapshot(parametro, id_)
                        return {"ok": False, "erro": "escrita", "mensagem": str(e)[:200]}
                else:  # config_restaurar
                    self._restaurar_snapshot(parametro, id_)
                falha = self._validar_e_aplicar(parametro)
                if falha and op == "config_aplicar":
                    self._restaurar_snapshot(parametro, id_)  # a versão válida anterior continua em vigor
                    if falha[0] == "aplicacao":
                        self._validar_e_aplicar(parametro)  # recarrega de novo a configuração antiga
                    return {"ok": False, "erro": falha[0], "mensagem": falha[1]}
                if falha:
                    return {"ok": False, "erro": falha[0], "mensagem": falha[1]}
                return {"ok": True, "dados": {"parametro": parametro, "valor": self._ler_valor(parametro),
                                              "backup_id": id_, "hora": _agora()}}
            finally:
                trava.release()
        except subprocess.TimeoutExpired:
            return {"ok": False, "erro": "timeout", "mensagem": "O comando não concluiu no prazo."}
        except (OSError, ValueError, KeyError):
            log.exception("falha em %s %s", op, parametro)
            return {"ok": False, "erro": "interno", "mensagem": "Falha ao tratar a configuração."}

    def processar(self, pedido):
        op, chave = pedido.get("op"), pedido.get("servico")
        if op == "ping":
            return {"ok": True, "dados": {"versao": VERSAO, "hora": _agora()}}
        if op in ("config_ler", "config_aplicar", "config_restaurar"):
            return self._config(op, pedido)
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
