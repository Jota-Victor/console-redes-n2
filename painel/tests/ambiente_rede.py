"""Agente real sobre arquivos e comandos de mentira para DHCP (Kea) e QoS (tc)."""

import json
import os
import shutil
import socket
import stat
import tempfile
import threading

from agente import console_agente as ag

SYSTEMCTL = """#!/bin/bash
d="@D@"
case "$1" in
  show) u="$2"; e=$(cat "$d/estado-$u" 2>/dev/null || echo active)
        echo "LoadState=loaded"; echo "ActiveState=$e"; echo "SubState=$e" ;;
  restart|start) [ -e "$d/falha-restart" ] && { echo "Job for $2 failed" >&2; echo failed > "$d/estado-$2"; exit 0; }
                 echo active > "$d/estado-$2"; cp "@R@/etc/kea/kea-dhcp4.conf" "$d/kea-em-uso.conf" 2>/dev/null; true ;;
  stop) echo inactive > "$d/estado-$2" ;;
esac
"""
KEA = """#!/bin/bash
d="@D@"
[ "$1" = "-t" ] || exit 2
[ -e "$d/invalido-kea" ] && { echo "kea-dhcp4: erro de configuração: pool inválido" >&2; exit 1; }
python3 -c "import json,sys; json.load(open(sys.argv[1]))" "$2" || exit 1
echo "Syntax check succeeded"
"""
IP = """#!/bin/bash
echo "1: lo    inet 127.0.0.1/8 scope host lo"
echo "2: enp0s3    inet 10.0.2.15/24 brd 10.0.2.255 scope global dynamic enp0s3"
echo "3: enp0s8    inet 192.168.100.10/24 brd 192.168.100.255 scope global enp0s8"
"""
SS = """#!/bin/bash
echo "State  Recv-Q Send-Q Local Address:Port Peer Address:Port"
[ -e "@D@/sem-escuta" ] || echo "UNCONN 0      0      192.168.100.10%enp0s8:67  0.0.0.0:*"
"""
TC = r'''#!/usr/bin/python3
"""tc de mentira: guarda a árvore em um arquivo JSON e imprime no formato do tc real."""
import json, os, sys
D = "@D@"
F = os.path.join(D, "tc-estado.json")
a = sys.argv[1:]
if os.path.exists(os.path.join(D, "falha-tc")) and "filter" in a:
    print("RTNETLINK answers: Invalid argument", file=sys.stderr); sys.exit(2)
st = json.load(open(F)) if os.path.exists(F) else {"root": None, "classes": [], "filtros": [], "folhas": []}
def kbit(t): return int(t.replace("kbit", ""))
def fmt(k): return f"{k // 1000}Mbit" if k % 1000 == 0 else f"{k}Kbit"
def save(): json.dump(st, open(F, "w"))
stats = a[0] == "-s"
if stats: a = a[1:]
if a[:2] == ["qdisc", "del"]:
    if st["root"] is None: print("Error: Cannot delete qdisc with handle of zero.", file=sys.stderr); sys.exit(2)
    st.update(root=None, classes=[], filtros=[], folhas=[]); save()
elif a[:2] == ["qdisc", "add"]:
    if "root" in a: st["root"] = {"default": a[a.index("default") + 1]}
    else: st["folhas"].append(a[a.index("parent") + 1])
    save()
elif a[:2] == ["class", "add"]:
    st["classes"].append({"classid": a[a.index("classid") + 1], "parent": a[a.index("parent") + 1], "rate": kbit(a[a.index("rate") + 1]),
                          "ceil": kbit(a[a.index("ceil") + 1]), "prio": a[a.index("prio") + 1] if "prio" in a else None}); save()
elif a[:2] == ["filter", "add"]:
    st["filtros"].append(a); save()
elif a[:2] == ["qdisc", "show"]:
    if st["root"]: print(f"qdisc htb 1: root refcnt 2 r2q 10 default 0x{st['root']['default']} direct_packets_stat 0 direct_qlen 1000")
    else: print("qdisc noqueue 0: root refcnt 2")
elif a[:2] == ["class", "show"]:
    for c in st["classes"]:
        pai = "root" if c["classid"] == "1:1" else f"parent {c['parent']} leaf {c['classid'].split(':')[1]}:"
        prio = f" prio {c['prio']}" if c["prio"] is not None else ""
        print(f"class htb {c['classid']} {pai}{prio} rate {fmt(c['rate'])} ceil {fmt(c['ceil'])} burst 1600b cburst 1600b")
        if stats:
            print(f" Sent {c['rate'] * 1000} bytes {c['rate']} pkt (dropped 0, overlimits 0 requeues 0)")
            print(" rate 0bit 0pps backlog 0b 0p requeues 0")
else:
    sys.exit(1)
'''


def _escrever_exec(caminho, texto):
    with open(caminho, "w") as f:
        f.write(texto)
    os.chmod(caminho, os.stat(caminho).st_mode | stat.S_IEXEC)


class AmbienteRede:
    def __init__(self):
        self.d = tempfile.mkdtemp(prefix="rede-")
        self.raiz, self.estado = os.path.join(self.d, "raiz"), os.path.join(self.d, "estado")
        for pasta in ("etc/kea", "var/lib/kea"):
            os.makedirs(os.path.join(self.raiz, pasta))
        os.makedirs(os.path.join(self.d, "bin"))
        os.makedirs(self.estado)
        cfg = ag.Configuracao()
        cfg.socket, cfg.raiz, cfg.backups = os.path.join(self.d, "agente.sock"), self.raiz, os.path.join(self.d, "backups")
        cfg.estado_dir, cfg.timeout_acao = os.path.join(self.d, "estado-agente"), 5
        cfg.dhcp_usuario_teste = ""  # os binários falsos ficam em /tmp do usuário do teste: não trocar de usuário
        modelos = {"systemctl": SYSTEMCTL, "kea-dhcp4": KEA, "ip": IP, "ss": SS, "tc": TC}
        for nome, modelo in modelos.items():
            caminho = os.path.join(self.d, "bin", nome)
            _escrever_exec(caminho, modelo.replace("@D@", self.estado).replace("@R@", self.raiz))
            cfg.bins[nome] = caminho
        cfg.systemctl = cfg.bins["systemctl"]
        self.sock = cfg.socket
        self.servidor = ag.ServidorAgente(cfg, {os.getuid()})
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.zerar()

    def zerar(self):
        for n in os.listdir(self.estado):
            caminho = os.path.join(self.estado, n)
            shutil.rmtree(caminho) if os.path.isdir(caminho) else os.unlink(caminho)
        shutil.rmtree(self.servidor.cfg.backups, ignore_errors=True)
        shutil.rmtree(self.servidor.cfg.estado_dir, ignore_errors=True)
        if self.servidor._timer_qos:
            self.servidor._timer_qos.cancel()
        self.escrever("etc/kea/kea-dhcp4.conf", '{"Dhcp4": {"original": true}}\n')
        self.escrever("var/lib/kea/kea-leases4.csv",
                      "address,hwaddr,client_id,valid_lifetime,expire,subnet_id,fqdn_fwd,fqdn_rev,hostname,state,user_context,pool_id\n")

    def escrever(self, rel, texto):
        with open(os.path.join(self.raiz, rel), "w") as f:
            f.write(texto)

    def ler(self, rel):
        return open(os.path.join(self.raiz, rel)).read()

    def marcar(self, nome):
        open(os.path.join(self.estado, nome), "w").close()

    def desmarcar(self, nome):
        try:
            os.unlink(os.path.join(self.estado, nome))
        except FileNotFoundError:
            pass

    def tc(self):
        caminho = os.path.join(self.estado, "tc-estado.json")
        return json.load(open(caminho)) if os.path.exists(caminho) else None

    def parar(self):
        if self.servidor._timer_qos:
            self.servidor._timer_qos.cancel()
        self.servidor.shutdown()
        self.servidor.server_close()
        shutil.rmtree(self.d, ignore_errors=True)

    def pedir(self, **pedido):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.sock)
        s.sendall(json.dumps(pedido).encode() + b"\n")
        bruto = b""
        while not bruto.endswith(b"\n"):
            bruto += s.recv(65536)
        s.close()
        return json.loads(bruto)

    def concessao(self, ip, mac, hostname="", validade=3600, expira=None, estado=0):
        import time
        expira = expira if expira is not None else int(time.time()) + validade
        with open(os.path.join(self.raiz, "var/lib/kea/kea-leases4.csv"), "a") as f:
            f.write(f"{ip},{mac},,{validade},{expira},1,0,0,{hostname},{estado},,0\n")
