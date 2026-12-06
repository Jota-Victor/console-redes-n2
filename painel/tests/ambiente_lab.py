"""Laboratório virtual de mentira: VBoxManage falso (estado em JSON) + agente do host REAL + servidor RDP falso.

O que é de verdade: lab-host/lab_agent.py (HTTP assinado, validação, travas, proteção da base), o cliente do console,
o Kea falso do AmbienteRede (arquivo de concessões) e o handshake RDP. O que é de mentira: o hipervisor.
"""

import json
import os
import shutil
import socket
import socketserver
import stat
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "lab-host"))
import lab_agent  # noqa: E402

SEGREDO = "segredo-de-teste-com-mais-de-32-caracteres-ok"

VBOX = r'''#!/usr/bin/python3
"""VBoxManage de mentira: só os subcomandos que o agente usa."""
import json, os, sys, time, uuid
D = os.environ["FAKE_VBOX_DIR"]
F = os.path.join(D, "vms.json")
a = sys.argv[1:]
def flag(n): return os.path.exists(os.path.join(D, n))
def load(): return json.load(open(F)) if os.path.exists(F) else {}
def save(s): json.dump(s, open(F, "w"))
def erro(m, c=1): print(m, file=sys.stderr); sys.exit(c)
st = load()
if a[:1] == ["--version"]:
    print("7.2.8r173730")
elif a[:2] == ["list", "vms"]:
    for n, v in st.items(): print('"%s" {%s}' % (n, v["uuid"]))
elif a[:1] == ["showvminfo"]:
    n = a[1]
    if n not in st: erro("VBoxManage: error: Could not find a registered machine named '%s'" % n)
    v = st[n]
    print('name="%s"' % n); print('UUID="%s"' % v["uuid"]); print('VMState="%s"' % v["estado"]); print("cpus=%d" % v["cpus"])
    print("memory=%d" % v["memoria"]); print('macaddress1="%s"' % v["mac"]); print('nic1="intnet"'); print('intnet1="%s"' % v.get("rede", ""))
    if "disco" in v: print('"SATA-0-0"="%s"' % v["disco"])
elif a[:1] == ["getextradata"]:
    n, k = a[1], a[2]
    if n not in st: erro("not found")
    v = st[n]["extra"].get(k)
    print("Value: " + v if v is not None else "No value set!")
elif a[:1] == ["setextradata"]:
    n, k = a[1], a[2]
    if n not in st: erro("not found")
    if len(a) > 3: st[n]["extra"][k] = a[3]
    else: st[n]["extra"].pop(k, None)
    save(st)
elif a[:1] == ["clonevm"]:
    base, n = a[1], a[a.index("--name") + 1]
    if flag("falha-clone"): erro("VBoxManage: error: Clone failed: disco cheio", 1)
    if base not in st: erro("VBoxManage: error: Could not find a registered machine named '%s'" % base)
    if flag("lento-clone"): time.sleep(float(open(os.path.join(D, "lento-clone")).read() or 3))
    b = st[base]
    st[n] = {"uuid": str(uuid.uuid4()), "estado": "poweroff", "cpus": b["cpus"], "memoria": b["memoria"], "mac": b["mac"],
             "rede": "", "extra": {}}
    save(st)
elif a[:1] == ["modifyvm"]:
    n = a[1]
    if n not in st: erro("not found")
    if st[n]["estado"] != "poweroff": erro("VBoxManage: error: The machine is not mutable (state is Running)")
    i = 2
    novas, antigas = ("--mac-address1", "--cable-connected1"), ("--macaddress1", "--cableconnected1")
    prop = {}
    while i < len(a):
        if a[i] in (novas if not flag("so-legado") else ()) + (antigas if not flag("so-novo") else ()) + ("--cpus", "--memory", "--nic1", "--intnet1"):
            prop[a[i]] = a[i + 1]
        else:
            erro("VBoxManage: error: Invalid parameter '%s'" % a[i])  # como o VirtualBox real, a análise falha antes de aplicar qualquer coisa
        i += 2
    if "--cpus" in prop: st[n]["cpus"] = int(prop["--cpus"])
    if "--memory" in prop: st[n]["memoria"] = int(prop["--memory"])
    for k in ("--mac-address1", "--macaddress1"):
        if k in prop: st[n]["mac"] = prop[k].upper()
    if "--intnet1" in prop: st[n]["rede"] = prop["--intnet1"]
    save(st)
elif a[:1] == ["createvm"]:
    n = a[a.index("--name") + 1]
    if n in st: erro("VBoxManage: error: Machine settings file already exists")
    st[n] = {"uuid": str(uuid.uuid4()), "estado": "poweroff", "cpus": 1, "memoria": 128, "mac": "080027AAAA01", "rede": "", "extra": {}}
    save(st)
elif a[:1] == ["startvm"]:
    n = a[1]
    if n not in st: erro("not found")
    if flag("falha-start"): erro("VBoxManage: error: Failed to start VM")
    st[n]["estado"] = "running"; save(st)
    if not flag("sem-dhcp"):  # o convidado "sobe" e o Kea fake registra a concessão para o MAC
        cont = len([v for v in st.values() if v["estado"] == "running"])
        mac = ":".join(st[n]["mac"][i:i + 2] for i in range(0, 12, 2)).lower()
        with open(os.environ["FAKE_LEASES"], "a") as f:
            f.write("192.168.100.%d,%s,,3600,%d,1,0,0,%s,0,,0\n" % (100 + cont, mac, int(time.time()) + 3600, "lab-fake"))
elif a[:1] == ["controlvm"]:
    n, acao = a[1], a[2]
    if n not in st: erro("not found")
    if acao == "poweroff": st[n]["estado"] = "poweroff"
    elif acao == "acpipowerbutton":
        if not flag("acpi-ignora"): st[n]["estado"] = "poweroff"
    else: erro("subcomando não suportado")
    save(st)
elif a[:1] == ["unregistervm"]:
    n = a[1]
    if n not in st: erro("not found")
    if flag("falha-exclusao"): erro("VBoxManage: error: cannot delete")
    del st[n]; save(st)
elif a[:2] == ["metrics", "setup"]:
    pass
elif a[:2] == ["metrics", "query"]:
    n = a[2]
    print("Object     Metric               Values")
    print("---------- -------------------- --------------------------------------------")
    if n in st and st[n]["estado"] == "running":
        print("%-10s %-20s %s" % (n, "CPU/Load/User", "12.50%"))
        print("%-10s %-20s %s" % (n, "CPU/Load/Kernel", "3.00%"))
        print("%-10s %-20s %s" % (n, "RAM/Usage/Used", "409600 kB"))
else:
    erro("subcomando desconhecido: %s" % " ".join(a))
'''

RDP_CC = bytes([0x03, 0x00, 0x00, 0x0B, 0x06, 0xD0, 0x00, 0x00, 0x12, 0x34, 0x00])  # TPKT + X.224 Connection Confirm


class RdpFalso:
    """Responde ao Connection Request como um servidor RDP; `ativo` liga/desliga o serviço sem fechar a porta."""

    def __init__(self):
        self.ativo = True
        self.lixo = False
        dono = self

        class M(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.settimeout(2)
                try:
                    pedido = self.request.recv(64)
                except OSError:
                    return
                if dono.ativo and pedido[:2] == b"\x03\x00":
                    self.request.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n" if dono.lixo else RDP_CC)

        self.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), M)
        self.srv.daemon_threads = True
        self.porta = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def parar(self):
        self.srv.shutdown()
        self.srv.server_close()


class AmbienteLab:
    def __init__(self, leases_csv):
        self.d = tempfile.mkdtemp(prefix="lab-")
        self.estado = os.path.join(self.d, "vbox")
        os.makedirs(self.estado)
        self.vbox = os.path.join(self.d, "VBoxManage")
        with open(self.vbox, "w") as f:
            f.write(VBOX)
        os.chmod(self.vbox, os.stat(self.vbox).st_mode | stat.S_IEXEC)
        os.environ["FAKE_VBOX_DIR"], os.environ["FAKE_LEASES"] = self.estado, leases_csv
        self.cfg = {**lab_agent.PADRAO, "bind": "127.0.0.1", "porta": 0, "origens": ["127.0.0.1"], "vboxmanage": self.vbox,
                    "bases": ["BASE-LINUX-v1"], "redes": ["lab"], "max_cpus": 2, "max_memoria_mib": 4096, "dir_vms": self.d,
                    "timeout_curto_s": 10, "timeout_clonar_s": 30, "log": os.path.join(self.d, "agente.log")}
        self.rdp = RdpFalso()
        self.reiniciar_agente()
        self.zerar()

    def reiniciar_agente(self, **mudancas):
        self.parar_agente()
        self.cfg.update(mudancas)
        self.srv = lab_agent.Servidor(self.cfg, SEGREDO.encode())
        self.porta = self.srv.server_address[1]
        self.url = f"http://127.0.0.1:{self.porta}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def parar_agente(self):
        if getattr(self, "srv", None):
            self.srv.shutdown()
            self.srv.server_close()
            self.srv = None

    def zerar(self):
        for n in os.listdir(self.estado):
            os.unlink(os.path.join(self.estado, n))
        self.rdp.ativo, self.rdp.lixo = True, False
        self.salvar({"BASE-LINUX-v1": {"uuid": "11111111-2222-3333-4444-555555555555", "estado": "poweroff", "cpus": 2, "memoria": 2048,
                                       "mac": "080027000001", "rede": "", "extra": {}, "disco": os.path.join(self.d, "base.vdi")},
                     "Ubuntu-Cliente": {"uuid": "99999999-2222-3333-4444-555555555555", "estado": "running", "cpus": 2, "memoria": 4096,
                                        "mac": "080027000002", "rede": "lab", "extra": {}},
                     "OUTRA-VM": {"uuid": "88888888-2222-3333-4444-555555555555", "estado": "poweroff", "cpus": 1, "memoria": 512,
                                  "mac": "080027000003", "rede": "", "extra": {}}})
        with open(os.path.join(self.d, "base.vdi"), "wb") as f:
            f.write(b"disco-da-base" * 100)

    def vms(self):
        return json.load(open(os.path.join(self.estado, "vms.json")))

    def salvar(self, vms):
        json.dump(vms, open(os.path.join(self.estado, "vms.json"), "w"))

    def marcar(self, nome, conteudo=""):
        with open(os.path.join(self.estado, nome), "w") as f:
            f.write(str(conteudo))

    def desmarcar(self, nome):
        try:
            os.unlink(os.path.join(self.estado, nome))
        except FileNotFoundError:
            pass

    def parar(self):
        self.parar_agente()
        self.rdp.parar()
        shutil.rmtree(self.d, ignore_errors=True)
