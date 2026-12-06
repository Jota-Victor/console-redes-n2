#!/usr/bin/python3
"""Agente de controle do Console N2: iniciar, parar e reiniciar serviços SEM depender do SSH.

Roda como root, só com a biblioteca padrão. Escuta apenas num socket Unix local; quem conecta é
identificado pelo kernel (SO_PEERCRED), não por senha. Aceita só operações fixas sobre uma lista
fixa de serviços; nada do que o cliente envia vira comando de shell.
Protocolo: uma linha JSON por pedido e uma linha JSON de resposta.
  {"op": "ping"} | {"op": "status"|"start"|"stop"|"restart", "servico": "<chave>"}
  {"op": "config_ler"|"config_aplicar"|"config_restaurar", "parametro": "<serv.param>", ...}
  {"op": "dns_aplicar", "id": "<cópia>", "serial": N, "registros": [...]} | {"op": "dns_estado"}
  {"op": "dhcp_aplicar", "id": "<cópia>", "config": {...}} | {"op": "dhcp_estado"} | {"op": "dhcp_concessoes"}
  {"op": "qos_aplicar", "id": "<cópia>", "config": {...}|null, "janela_s": N} | {"op": "qos_confirmar", "id": "<cópia>"} | {"op": "qos_estado"}
Configurações: só os parâmetros da tabela PARAMETROS, com faixa validada aqui também; cada aplicação
guarda uma cópia do arquivo anterior, valida, recarrega e, se algo falhar, restaura a cópia.
DNS: o console envia registros estruturados; o agente os valida de novo (tipos, nomes, valores), gera os
arquivos das duas zonas, confere cada um com named-checkzone ANTES de trocar o arquivo e só então recarrega.
"""

import hashlib
import ipaddress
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

VERSAO = "4"
# chave usada pelo console -> unidade systemd. O próprio console e este agente NÃO estão na lista.
SERVICOS = {
    "apache": "apache2.service",
    "vsftpd": "vsftpd.service",
    "postfix": "postfix@-.service",
    "dovecot": "dovecot.service",
    "ssh": "ssh.service",
    "dns": "named.service",
    "dhcp": "kea-dhcp4-server.service",
}
ACOES = ("start", "stop", "restart")
LIMITE_PEDIDO = 65536  # cabe uma zona inteira (até DNS_MAX_REGISTROS registros)
CABECALHO = "# Gerenciado pelo Console N2 (agente de controle). Não edite à mão.\n"
CABECALHO_ZONA = "; " + CABECALHO[2:]  # arquivo de zona do BIND só aceita ';' como comentário ('#' vira registro e é recusado)
ID_VALIDO = re.compile(r"^[a-z0-9-]{1,40}$")
# Parâmetros alteráveis. Não existe campo livre: só estas chaves, nestes arquivos, nestas faixas.
PARAMETROS = {
    "vsftpd.max_clients": {
        "servico": "vsftpd", "minimo": 1, "maximo": 2000, "tipo": "chave_valor",  # 2000 = padrão do vsftpd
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

# --- DNS (BIND9) -------------------------------------------------------------------------
DNS_ZONAS = {  # fixas: o cliente não escolhe zona nem arquivo
    "direta": {"nome": "empresa.test", "arquivo": "/etc/bind/db.empresa.test", "tipos": ("A", "CNAME", "MX", "TXT")},
    "reversa": {"nome": "100.168.192.in-addr.arpa", "arquivo": "/etc/bind/db.192.168.100", "tipos": ("PTR",)},
}
DNS_MAX_REGISTROS = 200
DNS_TTL = (60, 86400)
DNS_TTL_PADRAO = 300
DNS_REDES = ["192.168.100.0/24"]
DNS_SOA = {"mname": "ns1.empresa.test.", "rname": "admin.empresa.test.", "refresh": 3600, "retry": 600,
           "expire": 86400, "negativo": 300}
_ROTULO = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
RE_NOME_DIRETA = re.compile(rf"^(?:@|{_ROTULO}(?:\.{_ROTULO})*)$")
RE_NOME_REVERSA = re.compile(r"^(?:[1-9]|[1-9]\d|1\d\d|2[0-4]\d|25[0-4])$")
RE_ALVO = re.compile(rf"^(?:{_ROTULO}\.)+empresa\.test\.$")
RE_TXT = re.compile(r"^[A-Za-z0-9 ._:=/+@-]{1,200}$")
RE_SERIAL_ARQ = re.compile(r"(?m)^\s*(\d{1,10})\s*;\s*serial\b")

# --- DHCP (Kea DHCPv4) ------------------------------------------------------------------------
DHCP_ARQUIVO = "/etc/kea/kea-dhcp4.conf"
DHCP_CONCESSOES = "/var/lib/kea/kea-leases4.csv"
DHCP_UNIDADE = "kea-dhcp4-server.service"
DHCP_MAX_RESERVAS = 50
DHCP_VALIDADE = (60, 604800)
RE_MAC = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}")
RE_HOST = re.compile(_ROTULO)
RE_DOMINIO = re.compile(rf"(?:{_ROTULO}\.)*{_ROTULO}")

# --- QoS (tc/HTB na interface da rede interna) ------------------------------------------------
QOS_LINK_KBIT = (2000, 1000000)
QOS_MAX_CLASSES = 8
QOS_MAX_FILTROS = 8
QOS_MINORS = ("10", "20", "30", "40", "50", "60", "70", "80")  # hexadecimais, como o tc os interpreta
RE_CLASSE_ID = re.compile(r"[a-z][a-z0-9_-]{0,19}")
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
            "named-checkzone": "/usr/bin/named-checkzone", "named-checkconf": "/usr/bin/named-checkconf",
            "rndc": "/usr/sbin/rndc", "kea-dhcp4": "/usr/sbin/kea-dhcp4", "ip": "/usr/sbin/ip",
            "ss": "/usr/bin/ss", "tc": "/usr/sbin/tc",
        }
        self.dhcp_ip = os.environ.get("AGENTE_DHCP_IP", "192.168.100.10")  # a interface é achada por este endereço
        # O perfil AppArmor do kea-dhcp4 (Debian 13) nega dac_override/dac_read_search: como root ele não abre /etc/kea (dono _kea, 0750).
        # O teste de sintaxe (kea-dhcp4 -t) roda, portanto, como o usuário do serviço. Vazio = não trocar de usuário.
        self.dhcp_usuario_teste = os.environ.get("AGENTE_DHCP_USUARIO_TESTE", "_kea")
        self.dhcp_rede = ipaddress.ip_network(os.environ.get("AGENTE_DHCP_REDE", "192.168.100.0/24"))
        self.estado_dir = os.environ.get("AGENTE_ESTADO", "/var/lib/console-agente")
        self.dns_redes = [ipaddress.ip_network(r) for r in os.environ.get("AGENTE_DNS_REDES", ",".join(DNS_REDES)).split(",")]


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
        self._travas["qos"] = threading.Lock()
        self._timer_qos = None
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

    def _executar(self, comando, timeout=20, usuario=None):
        nome, args = comando
        binario = self.cfg.bins[nome]
        if not os.path.exists(binario):  # a distribuição pode instalar em /usr/bin ou /usr/sbin
            binario = shutil.which(os.path.basename(binario), path="/usr/sbin:/usr/bin:/sbin:/bin") or binario
        trocar = {}
        if usuario and os.geteuid() == 0:  # só root pode trocar; sem o usuário no sistema (ou nos testes), roda como está
            try:
                pw = pwd.getpwnam(usuario)
                trocar = {"user": pw.pw_uid, "group": pw.pw_gid, "extra_groups": []}
            except KeyError:
                pass
        return subprocess.run(
            [binario, *args], capture_output=True, text=True, timeout=timeout, check=False,
            env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}, **trocar,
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
            if not isinstance(id_, str) or not ID_VALIDO.fullmatch(id_):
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


    # --- DNS -----------------------------------------------------------------------------
    def _dns_arq(self, zona):
        return self.cfg.raiz + DNS_ZONAS[zona]["arquivo"]

    def _dns_validar(self, registros):
        """Valida a lista inteira. Retorna (por_zona, None) ou (None, mensagem). Nada vai a arquivo sem passar aqui."""
        if not isinstance(registros, list) or len(registros) > DNS_MAX_REGISTROS:
            return None, f"Lista de registros inválida (máximo {DNS_MAX_REGISTROS})."
        por_zona = {"direta": [], "reversa": []}
        vistos = set()
        for r in registros:
            if not isinstance(r, dict):
                return None, "Registro inválido."
            zona, tipo, nome, valor = r.get("zona"), r.get("tipo"), r.get("nome"), r.get("valor")
            if zona not in DNS_ZONAS or tipo not in DNS_ZONAS[zona]["tipos"]:
                return None, "Tipo de registro não permitido nesta zona."
            if not isinstance(nome, str) or not isinstance(valor, str):
                return None, "Nome e valor devem ser texto."
            if not (RE_NOME_REVERSA if zona == "reversa" else RE_NOME_DIRETA).fullmatch(nome) or len(nome) > 100:
                return None, f"Nome inválido: {nome[:40]!r}."
            ttl = r.get("ttl", DNS_TTL_PADRAO)
            if not isinstance(ttl, int) or isinstance(ttl, bool) or not DNS_TTL[0] <= ttl <= DNS_TTL[1]:
                return None, f"TTL fora da faixa {DNS_TTL[0]}–{DNS_TTL[1]}."
            prio = None
            if tipo == "A":
                try:
                    ip = ipaddress.IPv4Address(valor)
                except ValueError:
                    return None, f"Endereço IPv4 inválido: {valor[:40]!r}."
                if not any(ip in rede for rede in self.cfg.dns_redes):
                    return None, f"Endereço fora das redes autorizadas: {valor}."
            elif tipo in ("CNAME", "PTR", "MX"):
                if not RE_ALVO.fullmatch(valor) or len(valor) > 200:
                    return None, f"Destino inválido (use um nome da zona terminado em ponto): {valor[:60]!r}."
                if tipo == "MX":
                    prio = r.get("prio")
                    if not isinstance(prio, int) or isinstance(prio, bool) or not 0 <= prio <= 65535:
                        return None, "Prioridade MX inválida (0 a 65535)."
            elif not RE_TXT.fullmatch(valor):
                return None, "Texto TXT com caracteres não permitidos."
            chave = (zona, nome, tipo, valor, prio)
            if chave in vistos:
                return None, f"Registro duplicado: {nome} {tipo} {valor[:40]}."
            vistos.add(chave)
            por_zona[zona].append((nome, tipo, valor, ttl, prio))
        return por_zona, None

    @staticmethod
    def _dns_renderizar(zona, itens, serial):
        z = DNS_ZONAS[zona]
        linhas = [CABECALHO_ZONA.rstrip("\n"), f"; zona {z['nome']}", f"$TTL {DNS_TTL_PADRAO}",
                  f"@ IN SOA {DNS_SOA['mname']} {DNS_SOA['rname']} (",
                  f"        {serial} ; serial", f"        {DNS_SOA['refresh']} ; refresh", f"        {DNS_SOA['retry']} ; retry",
                  f"        {DNS_SOA['expire']} ; expire", f"        {DNS_SOA['negativo']} ) ; negative cache",
                  f"@ IN NS {DNS_SOA['mname']}"]
        for nome, tipo, valor, ttl, prio in sorted(itens, key=lambda i: (i[0], i[1], i[2])):
            if tipo == "MX":
                valor = f"{prio} {valor}"
            elif tipo == "TXT":
                valor = f'"{valor}"'
            linhas.append(f"{nome} {ttl} IN {tipo} {valor}")
        return "\n".join(linhas) + "\n"

    def _dns_ler_serial(self, zona):
        try:
            m = RE_SERIAL_ARQ.search(open(self._dns_arq(zona), encoding="utf-8").read())
        except OSError:
            return None
        return int(m.group(1)) if m else None

    def _dns_recarregar(self):
        """rndc reload de cada zona. Retorna None se tudo certo ou a mensagem de erro."""
        for zona in DNS_ZONAS:
            r = self._executar(("rndc", ["reload", DNS_ZONAS[zona]["nome"]]), self.cfg.timeout_acao)
            if r.returncode != 0:
                return (r.stderr.strip() or r.stdout.strip() or "rndc reload falhou")[:300]
        return None

    def _dns_restaurar_copia(self, pasta):
        for zona in DNS_ZONAS:
            copia = os.path.join(pasta, f"{zona}.bak")
            if os.path.exists(copia):
                destino = self._dns_arq(zona)
                with open(copia, encoding="utf-8") as f:
                    self._gravar_atomico(destino, f.read(), modelo=destino)

    def _dns_aplicar(self, pedido):
        id_, serial = pedido.get("id"), pedido.get("serial")
        if not isinstance(id_, str) or not ID_VALIDO.fullmatch(id_):
            return {"ok": False, "erro": "id_invalido", "mensagem": "Identificador de cópia inválido."}
        if not isinstance(serial, int) or isinstance(serial, bool) or not 1 <= serial <= 4294967295:
            return {"ok": False, "erro": "serial_invalido", "mensagem": "Serial inválido."}
        por_zona, erro = self._dns_validar(pedido.get("registros"))
        if erro:
            return {"ok": False, "erro": "entrada_invalida", "mensagem": erro}
        atual = {z: self._dns_ler_serial(z) for z in DNS_ZONAS}
        if any(v is not None and serial <= v for v in atual.values()):
            return {"ok": False, "erro": "serial_invalido",
                    "mensagem": f"O serial deve ser maior que o em vigor ({max(v for v in atual.values() if v)})."}
        trava = self._travas["dns"]
        if not trava.acquire(blocking=False):
            return {"ok": False, "erro": "ocupado", "mensagem": "Já há uma ação em andamento neste serviço."}
        temporarios = {}
        try:
            pasta = os.path.join(self.cfg.backups, "dns", id_)
            os.makedirs(pasta, mode=0o700, exist_ok=True)
            for zona in DNS_ZONAS:  # cópia da versão anterior de cada arquivo
                if os.path.exists(self._dns_arq(zona)):
                    shutil.copy2(self._dns_arq(zona), os.path.join(pasta, f"{zona}.bak"))
            # 1) gera e VALIDA em arquivo temporário: nada é trocado antes disso
            for zona in DNS_ZONAS:
                destino = self._dns_arq(zona)
                tmp = os.path.join(os.path.dirname(destino), f".{os.path.basename(destino)}.console-tmp")
                self._gravar_atomico(tmp, self._dns_renderizar(zona, por_zona[zona], serial), modelo=destino)
                temporarios[zona] = tmp
                r = self._executar(("named-checkzone", [DNS_ZONAS[zona]["nome"], tmp]))
                if r.returncode != 0:
                    msg = (r.stdout.strip() or r.stderr.strip() or "named-checkzone recusou a zona")
                    return {"ok": False, "erro": "validacao", "mensagem": f"Zona {DNS_ZONAS[zona]['nome']}: {msg}"[:300]}
            # 2) troca os arquivos e recarrega; falha = volta a cópia
            try:
                for zona, tmp in temporarios.items():
                    os.replace(tmp, self._dns_arq(zona))
                temporarios = {}
            except OSError as e:
                self._dns_restaurar_copia(pasta)
                return {"ok": False, "erro": "escrita", "mensagem": str(e)[:200]}
            falha = self._dns_recarregar()
            if falha:
                self._dns_restaurar_copia(pasta)
                self._dns_recarregar()
                return {"ok": False, "erro": "aplicacao", "mensagem": falha}
            return {"ok": True, "dados": {"serial": serial, "backup_id": id_, "hora": _agora(),
                                          "registros": len(pedido["registros"])}}
        except subprocess.TimeoutExpired:
            self._dns_restaurar_copia(os.path.join(self.cfg.backups, "dns", id_))
            return {"ok": False, "erro": "timeout", "mensagem": "O comando não concluiu no prazo."}
        except (OSError, ValueError, KeyError):
            log.exception("falha em dns_aplicar")
            return {"ok": False, "erro": "interno", "mensagem": "Falha ao tratar o DNS."}
        finally:
            for tmp in temporarios.values():
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            trava.release()

    def _dns_estado(self):
        try:
            r = self._executar(("named-checkconf", []))
            conf = {"ok": r.returncode == 0, "mensagem": (r.stderr.strip() or r.stdout.strip())[:200]}
        except (OSError, subprocess.TimeoutExpired):
            conf = {"ok": False, "mensagem": "named-checkconf indisponível"}
        return {"ok": True, "dados": {"serial_direta": self._dns_ler_serial("direta"),
                                      "serial_reversa": self._dns_ler_serial("reversa"),
                                      "checkconf": conf, "hora": _agora()}}

    # --- interface da rede interna -----------------------------------------------------------
    def _interface(self):
        """Nome da interface que tem o endereço do servidor na rede do laboratório (nunca a NAT)."""
        r = self._executar(("ip", ["-o", "-4", "addr", "show"]), 5)
        for linha in r.stdout.splitlines():
            m = re.match(r"^\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)/", linha)
            if m and m.group(2) == self.cfg.dhcp_ip:
                return m.group(1).split("@")[0]
        return None

    # --- DHCP ---------------------------------------------------------------------------------
    def _dhcp_arq(self):
        return self.cfg.raiz + DHCP_ARQUIVO

    def _dhcp_validar(self, c):
        """Valida a configuração recebida. Retorna (config_normalizada, None) ou (None, mensagem)."""
        try:
            if not isinstance(c, dict):
                return None, "Configuração inválida."
            rede = self.cfg.dhcp_rede
            if ipaddress.ip_network(c.get("subnet", ""), strict=True) != rede:
                return None, f"A sub-rede deve ser {rede}."
            ini, fim = ipaddress.IPv4Address(c["pool"][0]), ipaddress.IPv4Address(c["pool"][1])
            servidor = ipaddress.IPv4Address(self.cfg.dhcp_ip)
            if not (ini in rede and fim in rede) or ini > fim:
                return None, "A faixa dinâmica deve estar na sub-rede, com início menor ou igual ao fim."
            if ini <= servidor <= fim:
                return None, f"A faixa dinâmica não pode conter o endereço fixo do servidor ({servidor})."
            validade = c.get("validade_s")
            if not isinstance(validade, int) or isinstance(validade, bool) or not DHCP_VALIDADE[0] <= validade <= DHCP_VALIDADE[1]:
                return None, f"Duração da concessão fora da faixa {DHCP_VALIDADE[0]}–{DHCP_VALIDADE[1]} s."
            dns = [str(ipaddress.IPv4Address(x)) for x in c.get("dns", [])]
            if not 1 <= len(dns) <= 3 or len(set(dns)) != len(dns):
                return None, "Informe de 1 a 3 servidores DNS diferentes."
            dominio = c.get("dominio", "")
            if dominio and not RE_DOMINIO.fullmatch(dominio):
                return None, "Domínio inválido."
            reservas, macs, ips, nomes = [], set(), set(), set()
            if not isinstance(c.get("reservas", []), list) or len(c.get("reservas", [])) > DHCP_MAX_RESERVAS:
                return None, f"No máximo {DHCP_MAX_RESERVAS} reservas."
            for r in c.get("reservas", []):
                mac, ip, host = r.get("mac"), ipaddress.IPv4Address(r["ip"]), r.get("hostname", "")
                if not isinstance(mac, str) or not RE_MAC.fullmatch(mac):
                    return None, f"MAC inválido: {str(mac)[:20]!r}."
                if ip not in rede or ip in (rede.network_address, rede.broadcast_address) or ip == servidor:
                    return None, f"Endereço de reserva inválido: {ip}."
                if ini <= ip <= fim:
                    return None, f"A reserva {ip} está dentro da faixa dinâmica."
                if host and not RE_HOST.fullmatch(host):
                    return None, f"Nome de host inválido: {host[:30]!r}."
                if mac in macs or ip in ips or (host and host in nomes):
                    return None, f"Reserva duplicada ({mac} / {ip})."
                macs.add(mac), ips.add(ip), host and nomes.add(host)
                reservas.append({"mac": mac, "ip": str(ip), "hostname": host})
            return {"subnet": str(rede), "pool": [str(ini), str(fim)], "validade_s": validade, "dns": dns,
                    "dominio": dominio, "reservas": reservas}, None
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            return None, "Configuração DHCP malformada."

    def _dhcp_renderizar(self, c, interface):
        sub = {
            "id": 1, "subnet": c["subnet"], "pools": [{"pool": f"{c['pool'][0]} - {c['pool'][1]}"}],
            "reservations-out-of-pool": True, "reservations-in-subnet": True,
            "option-data": [{"name": "domain-name-servers", "data": ", ".join(c["dns"])}]
            + ([{"name": "domain-name", "data": c["dominio"]}] if c["dominio"] else []),
            "reservations": [{"hw-address": r["mac"], "ip-address": r["ip"],
                              **({"hostname": r["hostname"]} if r["hostname"] else {})} for r in c["reservas"]],
        }
        corpo = {"Dhcp4": {
            "interfaces-config": {"interfaces": [interface]},
            "lease-database": {"type": "memfile", "persist": True, "name": DHCP_CONCESSOES, "lfc-interval": 3600},
            "valid-lifetime": c["validade_s"], "renew-timer": c["validade_s"] // 2, "rebind-timer": c["validade_s"] * 7 // 8,
            "subnet4": [sub],
            "loggers": [{"name": "kea-dhcp4", "output_options": [{"output": "syslog"}], "severity": "INFO"}],
        }}
        return json.dumps(corpo, indent=2) + "\n"

    def _dhcp_ativo(self, prazo=6):
        fim = time.monotonic() + prazo
        while True:
            e = self._estado(DHCP_UNIDADE)
            if e and e["estado"] == "active":
                time.sleep(0.5)  # ainda ativo meio segundo depois: não caiu na leitura da configuração
                e = self._estado(DHCP_UNIDADE)
                if e and e["estado"] == "active":
                    return True
            if time.monotonic() >= fim:
                return False
            time.sleep(0.5)

    def _dhcp_resumo(self):
        """O que está de fato no arquivo em uso, na mesma forma da configuração que o console envia."""
        arq = self._dhcp_arq()
        dados = {"sha256": None, "reservas": None, "config": None}
        if os.path.exists(arq):
            bruto = open(arq, "rb").read()
            dados["sha256"] = hashlib.sha256(bruto).hexdigest()
            try:
                dhcp = json.loads(bruto)["Dhcp4"]
                sub = dhcp["subnet4"][0]
                opcoes = {o["name"]: o["data"] for o in sub.get("option-data", [])}
                ini, fim = sub["pools"][0]["pool"].split(" - ")
                dados["config"] = {
                    "subnet": sub["subnet"], "pool": [ini, fim], "validade_s": dhcp["valid-lifetime"],
                    "dns": [x.strip() for x in opcoes.get("domain-name-servers", "").split(",") if x.strip()],
                    "dominio": opcoes.get("domain-name", ""),
                    "reservas": [{"mac": r["hw-address"], "ip": r["ip-address"], "hostname": r.get("hostname", "")}
                                 for r in sub.get("reservations", [])]}
                dados["reservas"] = len(dados["config"]["reservas"])
            except (ValueError, KeyError, IndexError, TypeError):
                pass
        return dados

    def _dhcp_aplicar(self, pedido):
        id_ = pedido.get("id")
        if not isinstance(id_, str) or not ID_VALIDO.fullmatch(id_):
            return {"ok": False, "erro": "id_invalido", "mensagem": "Identificador de cópia inválido."}
        config, erro = self._dhcp_validar(pedido.get("config"))
        if erro:
            return {"ok": False, "erro": "entrada_invalida", "mensagem": erro}
        trava = self._travas["dhcp"]
        if not trava.acquire(blocking=False):
            return {"ok": False, "erro": "ocupado", "mensagem": "Já há uma ação em andamento neste serviço."}
        destino, tmp = self._dhcp_arq(), None
        try:
            interface = self._interface()
            if not interface:
                return {"ok": False, "erro": "interface", "mensagem": f"Nenhuma interface tem o endereço {self.cfg.dhcp_ip}."}
            pasta = os.path.join(self.cfg.backups, "dhcp", id_)
            os.makedirs(pasta, mode=0o700, exist_ok=True)
            if os.path.exists(destino):
                shutil.copy2(destino, os.path.join(pasta, "kea-dhcp4.conf.bak"))
            tmp = os.path.join(os.path.dirname(destino), f".{os.path.basename(destino)}.console-tmp")
            self._gravar_atomico(tmp, self._dhcp_renderizar(config, interface), modelo=destino)
            r = self._executar(("kea-dhcp4", ["-t", tmp]), usuario=self.cfg.dhcp_usuario_teste)
            if r.returncode != 0:
                return {"ok": False, "erro": "validacao",
                        "mensagem": (r.stderr.strip() or r.stdout.strip() or "kea-dhcp4 -t recusou a configuração")[:300]}
            os.replace(tmp, destino)
            tmp = None
            r = self._systemctl(["restart", DHCP_UNIDADE], self.cfg.timeout_acao)
            if r.returncode != 0 or not self._dhcp_ativo():
                self._dhcp_restaurar(pasta, destino)
                return {"ok": False, "erro": "aplicacao",
                        "mensagem": (r.stderr.strip() or "o Kea não ficou ativo com a nova configuração")[:300]}
            return {"ok": True, "dados": {"backup_id": id_, "hora": _agora(), "interface": interface, **self._dhcp_resumo()}}
        except subprocess.TimeoutExpired:
            return {"ok": False, "erro": "timeout", "mensagem": "O comando não concluiu no prazo."}
        except (OSError, ValueError, KeyError):
            log.exception("falha em dhcp_aplicar")
            return {"ok": False, "erro": "interno", "mensagem": "Falha ao tratar o DHCP."}
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
            trava.release()

    def _dhcp_restaurar(self, pasta, destino):
        copia = os.path.join(pasta, "kea-dhcp4.conf.bak")
        if os.path.exists(copia):
            with open(copia, encoding="utf-8") as f:
                self._gravar_atomico(destino, f.read(), modelo=destino)
            self._systemctl(["restart", DHCP_UNIDADE], self.cfg.timeout_acao)

    def _dhcp_estado(self):
        e = self._estado(DHCP_UNIDADE)
        try:
            ss = self._executar(("ss", ["-lun"]), 5).stdout
        except (OSError, subprocess.TimeoutExpired):
            ss = ""
        return {"ok": True, "dados": {
            "ativo": bool(e and e["estado"] == "active"), "estado": e["estado"] if e else "ausente",
            "escutando_udp67": bool(re.search(r":67\s", ss)), "interface": self._interface(),
            "servidor": self.cfg.dhcp_ip, **self._dhcp_resumo(), "hora": _agora()}}

    def _dhcp_concessoes(self):
        """Lê o arquivo de concessões do Kea (memfile): a última linha de cada endereço vale."""
        caminho, por_ip = self.cfg.raiz + DHCP_CONCESSOES, {}
        try:
            with open(caminho, encoding="utf-8") as f:
                linhas = f.read().splitlines()
        except OSError:
            return {"ok": True, "dados": {"concessoes": [], "agora": int(time.time()), "arquivo": False}}
        for linha in linhas[1:]:  # a primeira linha é o cabeçalho
            c = linha.split(",")
            if len(c) < 10 or not c[0].count(".") == 3:
                continue
            try:
                por_ip[c[0]] = {"ip": c[0], "mac": c[1].lower(), "validade_s": int(c[3]), "expira": int(c[4]),
                                "subnet_id": int(c[5]), "hostname": c[8], "estado": int(c[9])}
            except ValueError:
                continue
        itens = sorted(por_ip.values(), key=lambda i: tuple(int(x) for x in i["ip"].split(".")))[:500]
        return {"ok": True, "dados": {"concessoes": itens, "agora": int(time.time()), "arquivo": True}}

    # --- QoS ---------------------------------------------------------------------------------
    def _qos_arq(self):
        return os.path.join(self.cfg.estado_dir, "qos-estado.json")

    def _qos_ler_estado(self):
        try:
            with open(self._qos_arq(), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {"aplicada": None, "id": None, "pendente": None, "revertida": None}

    def _qos_gravar_estado(self, estado):
        os.makedirs(self.cfg.estado_dir, mode=0o700, exist_ok=True)
        self._gravar_atomico(self._qos_arq(), json.dumps(estado), modelo=None)

    def _qos_validar(self, c):
        """Retorna (config_normalizada | None, erro). None sem erro = remover a política."""
        if c is None:
            return None, None
        try:
            if not isinstance(c, dict) or c.get("modo") not in ("classes", "fila_unica"):
                return None, "Modo inválido (classes ou fila_unica)."
            link = c["link_kbit"]
            if not isinstance(link, int) or isinstance(link, bool) or not QOS_LINK_KBIT[0] <= link <= QOS_LINK_KBIT[1]:
                return None, f"Capacidade do enlace fora da faixa {QOS_LINK_KBIT[0]}–{QOS_LINK_KBIT[1]} kbit/s."
            classes = c.get("classes", [])
            if not isinstance(classes, list) or not 1 <= len(classes) <= QOS_MAX_CLASSES:
                return None, f"Informe de 1 a {QOS_MAX_CLASSES} classes."
            if c["modo"] == "fila_unica" and len(classes) != 1:
                return None, "Fila única tem exatamente uma classe."
            ids, padrao, saida, soma = set(), 0, [], 0
            for i, k in enumerate(classes):
                cid = k["id"]
                if not isinstance(cid, str) or not RE_CLASSE_ID.fullmatch(cid) or cid in ids:
                    return None, f"Identificador de classe inválido ou repetido: {str(cid)[:20]!r}."
                ids.add(cid)
                g, t, prio = k["garantido_kbit"], k["teto_kbit"], k["prio"]
                for v in (g, t, prio):
                    if not isinstance(v, int) or isinstance(v, bool):
                        return None, f"Valores da classe {cid} devem ser inteiros."
                if not 1 <= g <= t <= link or not 0 <= prio <= 7:
                    return None, f"Classe {cid}: use 1 ≤ garantido ≤ teto ≤ enlace e prioridade de 0 a 7."
                soma += g
                filtros = k.get("filtros", [])
                if not isinstance(filtros, list) or len(filtros) > QOS_MAX_FILTROS:
                    return None, f"Classe {cid}: no máximo {QOS_MAX_FILTROS} filtros."
                fs = []
                for f in filtros:
                    proto, lado, porta = f["proto"], f.get("lado", ""), f.get("porta")
                    if proto not in ("tcp", "udp", "icmp"):
                        return None, f"Protocolo de filtro inválido: {str(proto)[:10]!r}."
                    if proto == "icmp":
                        porta, lado = None, ""
                    elif lado not in ("origem", "destino") or not isinstance(porta, int) or isinstance(porta, bool) \
                            or not 1 <= porta <= 65535:
                        return None, f"Filtro {proto}: informe lado (origem/destino) e porta de 1 a 65535."
                    fs.append({"proto": proto, "lado": lado, "porta": porta})
                eh_padrao = bool(k.get("padrao"))
                padrao += eh_padrao
                saida.append({"id": cid, "minor": QOS_MINORS[i], "prio": prio, "garantido_kbit": g, "teto_kbit": t,
                              "padrao": eh_padrao, "filtros": fs})
            if padrao != 1:
                return None, "Exatamente uma classe deve ser a padrão (recebe o tráfego sem filtro)."
            if soma > link:
                return None, f"A soma dos garantidos ({soma}) excede a capacidade do enlace ({link})."
            return {"modo": c["modo"], "link_kbit": link, "classes": saida}, None
        except (KeyError, TypeError, ValueError):
            return None, "Política de QoS malformada."

    @staticmethod
    def _qos_comandos(iface, c):
        """Lista de argumentos do tc, todos montados a partir de inteiros e identificadores já validados."""
        padrao = next(k for k in c["classes"] if k["padrao"])
        cmds = [["qdisc", "add", "dev", iface, "root", "handle", "1:", "htb", "default", padrao["minor"]],
                ["class", "add", "dev", iface, "parent", "1:", "classid", "1:1", "htb",
                 "rate", f"{c['link_kbit']}kbit", "ceil", f"{c['link_kbit']}kbit"]]
        for k in c["classes"]:
            cid = f"1:{k['minor']}"
            cmds.append(["class", "add", "dev", iface, "parent", "1:1", "classid", cid, "htb", "rate", f"{k['garantido_kbit']}kbit",
                         "ceil", f"{k['teto_kbit']}kbit", "prio", str(k["prio"])])
            folha = ["pfifo", "limit", "1000"] if c["modo"] == "fila_unica" else ["fq_codel"]
            cmds.append(["qdisc", "add", "dev", iface, "parent", cid, "handle", f"{k['minor']}:", *folha])
        pri = 1
        for k in c["classes"]:
            for f in k["filtros"]:
                base = ["filter", "add", "dev", iface, "parent", "1:", "protocol", "ip", "prio", str(pri), "u32"]
                if f["proto"] == "icmp":
                    base += ["match", "ip", "protocol", "1", "0xff"]
                else:
                    base += ["match", "ip", "protocol", "6" if f["proto"] == "tcp" else "17", "0xff",
                             "match", "ip", "sport" if f["lado"] == "origem" else "dport", str(f["porta"]), "0xffff"]
                cmds.append(base + ["flowid", f"1:{k['minor']}"])
                pri += 1
        return cmds

    def _qos_instalar(self, iface, config):
        """Remove o que houver na raiz e instala a política. Levanta OSError se algum comando falhar."""
        self._executar(("tc", ["qdisc", "del", "dev", iface, "root"]), 10)  # falha sem política: ignorada
        if config is None:
            return
        for args in self._qos_comandos(iface, config):
            r = self._executar(("tc", args), 10)
            if r.returncode != 0:
                raise OSError(f"tc {' '.join(args[:2])}: {(r.stderr.strip() or r.stdout.strip())[:150]}")

    @staticmethod
    def _qos_kbit(texto):
        m = re.fullmatch(r"([\d.]+)([KMG]?)(?:bit)?", texto, re.I)
        if not m:
            return None
        return round(float(m.group(1)) * {"": 0.001, "k": 1, "m": 1000, "g": 1000000}[m.group(2).lower()])

    def _qos_ler_tc(self, iface):
        r = self._executar(("tc", ["-s", "class", "show", "dev", iface]), 10)
        classes, atual = [], None
        for linha in r.stdout.splitlines():
            m = re.match(r"^class htb (\d+):(\w+) (?:root |parent (\S+) )?(?:leaf (\S+) )?(?:prio (\d+) )?rate (\S+) ceil (\S+)", linha)
            if m:
                atual = {"classid": f"{m.group(1)}:{m.group(2)}", "pai": m.group(3), "prio": int(m.group(5)) if m.group(5) else None,
                         "rate_kbit": self._qos_kbit(m.group(6)), "ceil_kbit": self._qos_kbit(m.group(7)),
                         "bytes": 0, "pacotes": 0, "descartes": 0}
                classes.append(atual)
                continue
            m = re.search(r"Sent (\d+) bytes (\d+) pkt \(dropped (\d+)", linha)
            if m and atual:
                atual.update(bytes=int(m.group(1)), pacotes=int(m.group(2)), descartes=int(m.group(3)))
        q = self._executar(("tc", ["qdisc", "show", "dev", iface]), 10).stdout
        return {"classes": classes, "raiz_htb": bool(re.search(r"^qdisc htb 1: root", q, re.M))}

    def _qos_aplicar(self, pedido):
        id_, janela = pedido.get("id"), pedido.get("janela_s", 0)
        if not isinstance(id_, str) or not ID_VALIDO.fullmatch(id_):
            return {"ok": False, "erro": "id_invalido", "mensagem": "Identificador de cópia inválido."}
        if not isinstance(janela, int) or isinstance(janela, bool) or not 0 <= janela <= 600:
            return {"ok": False, "erro": "janela_invalida", "mensagem": "Janela de confirmação: 0 a 600 s."}
        config, erro = self._qos_validar(pedido.get("config"))
        if erro:
            return {"ok": False, "erro": "entrada_invalida", "mensagem": erro}
        trava = self._travas["qos"]
        if not trava.acquire(blocking=False):
            return {"ok": False, "erro": "ocupado", "mensagem": "Já há uma ação em andamento neste serviço."}
        try:
            iface = self._interface()
            if not iface:
                return {"ok": False, "erro": "interface", "mensagem": f"Nenhuma interface tem o endereço {self.cfg.dhcp_ip}."}
            estado = self._qos_ler_estado()
            if estado.get("pendente"):
                return {"ok": False, "erro": "pendente", "mensagem": "Há uma política aguardando confirmação: confirme ou aguarde a reversão."}
            previa = estado.get("aplicada")
            try:
                self._qos_instalar(iface, config)
            except OSError as e:  # volta ao que estava em vigor
                try:
                    self._qos_instalar(iface, previa)
                except OSError:
                    log.exception("falha ao restaurar a política anterior")
                return {"ok": False, "erro": "aplicacao", "mensagem": str(e)[:300]}
            novo = {"aplicada": config, "id": id_, "revertida": None, "pendente": None}
            if janela and config is not None:
                novo["pendente"] = {"id": id_, "previa": previa, "expira": time.time() + janela}
            elif janela and config is None:
                janela = 0  # remover a política não precisa de confirmação
            self._qos_gravar_estado(novo)
            if novo["pendente"]:
                self._qos_armar(id_, janela)
            return {"ok": True, "dados": {"backup_id": id_, "hora": _agora(), "janela_s": janela, "interface": iface}}
        except subprocess.TimeoutExpired:
            return {"ok": False, "erro": "timeout", "mensagem": "O comando não concluiu no prazo."}
        except (OSError, ValueError):
            log.exception("falha em qos_aplicar")
            return {"ok": False, "erro": "interno", "mensagem": "Falha ao tratar a política de QoS."}
        finally:
            trava.release()

    def _qos_armar(self, id_, janela):
        if self._timer_qos:
            self._timer_qos.cancel()
        self._timer_qos = threading.Timer(janela, self._qos_expirou, args=(id_,))
        self._timer_qos.daemon = True
        self._timer_qos.start()

    def _qos_expirou(self, id_):
        """Ninguém confirmou a tempo: volta à política que estava em vigor antes."""
        with self._travas["qos"]:
            estado = self._qos_ler_estado()
            pend = estado.get("pendente")
            if not pend or pend["id"] != id_:
                return
            try:
                iface = self._interface()
                if iface:
                    self._qos_instalar(iface, pend["previa"])
            except (OSError, subprocess.SubprocessError):
                log.exception("a reversão automática da QoS falhou")
            self._qos_gravar_estado({"aplicada": pend["previa"], "id": None, "pendente": None,
                                     "revertida": {"id": id_, "em": int(time.time()), "motivo": "sem confirmação no prazo"}})
            log.warning("QoS %s revertida: sem confirmação no prazo", id_)

    def qos_recuperar(self):
        """Ao iniciar o agente: uma política pendente perdeu o cronômetro; reverte por segurança."""
        pend = self._qos_ler_estado().get("pendente")
        if pend:
            self._qos_expirou(pend["id"])

    def _qos_confirmar(self, pedido):
        id_ = pedido.get("id")
        with self._travas["qos"]:
            estado = self._qos_ler_estado()
            pend = estado.get("pendente")
            if not pend or pend["id"] != id_:
                return {"ok": False, "erro": "nada_pendente", "mensagem": "Não há política aguardando esta confirmação (já confirmada ou revertida)."}
            if self._timer_qos:
                self._timer_qos.cancel()
            estado["pendente"] = None
            self._qos_gravar_estado(estado)
            return {"ok": True, "dados": {"id": id_, "hora": _agora()}}

    def _qos_estado(self):
        estado = self._qos_ler_estado()
        iface = self._interface()
        tc = {"classes": [], "raiz_htb": False}
        if iface:
            try:
                tc = self._qos_ler_tc(iface)
            except (OSError, subprocess.TimeoutExpired):
                pass
        pend = estado.get("pendente")
        return {"ok": True, "dados": {
            "interface": iface, "aplicada": estado.get("aplicada"), "id": estado.get("id"), "tc": tc,
            "pendente": {"id": pend["id"], "restam_s": max(0, int(pend["expira"] - time.time()))} if pend else None,
            "revertida": estado.get("revertida"), "hora": _agora()}}

    def processar(self, pedido):
        op, chave = pedido.get("op"), pedido.get("servico")
        if op == "ping":
            return {"ok": True, "dados": {"versao": VERSAO, "hora": _agora()}}
        if op in ("config_ler", "config_aplicar", "config_restaurar"):
            return self._config(op, pedido)
        if op == "dns_aplicar":
            return self._dns_aplicar(pedido)
        if op == "dns_estado":
            return self._dns_estado()
        if op == "dhcp_aplicar":
            return self._dhcp_aplicar(pedido)
        if op == "dhcp_estado":
            return self._dhcp_estado()
        if op == "dhcp_concessoes":
            return self._dhcp_concessoes()
        if op == "qos_aplicar":
            return self._qos_aplicar(pedido)
        if op == "qos_confirmar":
            return self._qos_confirmar(pedido)
        if op == "qos_estado":
            return self._qos_estado()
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
    servidor.qos_recuperar()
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
