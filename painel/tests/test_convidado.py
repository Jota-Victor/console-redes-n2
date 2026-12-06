"""Script de primeiro boot do clone (lab-host/convidado/lab-firstboot.sh), executado de verdade em bash com comandos falsos."""

import os
import shutil
import stat
import subprocess
import tempfile

from django.test import SimpleTestCase

RAIZ = os.path.join(os.path.dirname(__file__), "..", "..", "lab-host", "convidado")
SCRIPT = os.path.join(RAIZ, "lab-firstboot.sh")

FALSOS = {
    "hostname": 'echo "hostname $*" >> "$FAKE_LOG"',
    "useradd": 'echo "useradd $*" >> "$FAKE_LOG"; echo "$@" | grep -o "[a-z0-9_-]*$" >> "$FAKE_USERS"',
    "chpasswd": 'echo "chpasswd-args: $*" >> "$FAKE_LOG"; cat > "$FAKE_STDIN"',
    "id": 'grep -qx "${@: -1}" "$FAKE_USERS"',
    "ssh-keygen": 'echo "ssh-keygen $*" >> "$FAKE_LOG"',
}


class PrimeiroBootTestes(SimpleTestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        for sub in ("bin", "dmi", "etc", "estado"):
            os.mkdir(os.path.join(self.d, sub))
        for nome, corpo in FALSOS.items():
            caminho = os.path.join(self.d, "bin", nome)
            with open(caminho, "w") as f:
                f.write("#!/bin/bash\n" + corpo + "\n")
            os.chmod(caminho, os.stat(caminho).st_mode | stat.S_IXUSR)
        self.log = os.path.join(self.d, "fake.log")
        self.users = os.path.join(self.d, "users")
        self.stdin = os.path.join(self.d, "stdin")
        open(self.users, "w").write("root\nvboxuser\n")
        open(os.path.join(self.d, "etc", "hosts"), "w").write("127.0.0.1 localhost\n")
        self.escrever_dmi("LAB-N2", "lab1;lab-aaaa0001;op1;abcdefghijklmn")

    def escrever_dmi(self, produto, serial):
        open(os.path.join(self.d, "dmi", "product_name"), "w").write(produto + "\n")
        open(os.path.join(self.d, "dmi", "product_serial"), "w").write(serial + "\n")

    def rodar(self):
        env = {"PATH": os.path.join(self.d, "bin") + ":/usr/bin:/bin", "FAKE_LOG": self.log, "FAKE_USERS": self.users,
               "FAKE_STDIN": self.stdin, "LAB_FIRSTBOOT_DIR": os.path.join(self.d, "estado"), "LAB_FIRSTBOOT_LOG": os.path.join(self.d, "fb.log"),
               "LAB_DMI_DIR": os.path.join(self.d, "dmi"), "LAB_ETC_DIR": os.path.join(self.d, "etc")}
        r = subprocess.run(["bash", SCRIPT], env=env, capture_output=True, text=True, timeout=20)
        chamadas = open(self.log).read() if os.path.exists(self.log) else ""
        return r.returncode, chamadas

    def marca(self):
        return os.path.exists(os.path.join(self.d, "estado", "feito"))

    def logtxt(self):
        return open(os.path.join(self.d, "fb.log")).read()

    def test_identidade_valida_cria_usuario_define_hostname_e_nao_vaza_a_senha(self):
        rc, chamadas = self.rodar()
        self.assertEqual(rc, 0, self.logtxt())
        self.assertIn("hostname lab-aaaa0001", chamadas)
        self.assertIn("useradd --create-home --shell /bin/bash --comment Usuário do laboratório op1", chamadas)
        self.assertEqual(open(self.stdin).read(), "op1:abcdefghijklmn\n")  # a senha chega ao chpasswd só pela entrada padrão
        self.assertNotIn("abcdefghijklmn", chamadas)  # nem na linha de comando de nenhum processo
        self.assertNotIn("abcdefghijklmn", self.logtxt())  # nem no log
        self.assertEqual(open(os.path.join(self.d, "etc", "hostname")).read(), "lab-aaaa0001\n")
        self.assertIn("127.0.1.1 lab-aaaa0001 # lab-firstboot", open(os.path.join(self.d, "etc", "hosts")).read())
        self.assertTrue(self.marca())

    def test_so_executa_uma_vez(self):
        self.assertEqual(self.rodar()[0], 0)
        open(self.log, "w").close()
        rc, chamadas = self.rodar()
        self.assertEqual((rc, chamadas), (0, ""))
        self.assertIn("já executado", self.logtxt())

    def test_vm_sem_a_marca_do_laboratorio_nao_e_alterada(self):
        self.escrever_dmi("VirtualBox", "lab1;lab-aaaa0001;op1;abcdefghijklmn")
        rc, chamadas = self.rodar()
        self.assertEqual((rc, chamadas, self.marca()), (0, "", False))

    def test_identidades_invalidas_sao_recusadas_sem_tocar_no_sistema(self):
        ruins = ["lab2;lab-aaaa0001;op1;abcdefghijklmn", "lab1;LAB-AAAA0001;op1;abcdefghijklmn", "lab1;lab-aaaa0001;Op1;abcdefghijklmn",
                 "lab1;lab-aaaa0001;op1;curta", "lab1;lab-aaaa0001;op1;abcdefghijklm1", "lab1;lab-aaaa0001;op1;abcdefghijklmn;extra",
                 "lab1;lab-aaaa0001;op1$(id);abcdefghijklmn", "lab1;lab-aaaa0001;op1;abcdefghijklmn x", "lab1;;op1;abcdefghijklmn", "", "lab1"]
        for serial in ruins:
            self.escrever_dmi("LAB-N2", serial)
            rc, chamadas = self.rodar()
            self.assertEqual(rc, 1, serial)
            self.assertEqual(chamadas, "", serial)
            self.assertFalse(self.marca(), serial)

    def test_recusa_usuario_que_ja_existe_na_imagem(self):
        for existente in ("root", "vboxuser"):
            self.escrever_dmi("LAB-N2", f"lab1;lab-aaaa0001;{existente};abcdefghijklmn")
            rc, chamadas = self.rodar()
            self.assertEqual(rc, 1, existente)
            self.assertNotIn("chpasswd", chamadas)
            self.assertNotIn("useradd", chamadas)
            self.assertIn("já existe", self.logtxt())


class ScriptsDaBaseTestes(SimpleTestCase):
    def test_sintaxe_dos_scripts_do_convidado_e_da_instalacao(self):
        raiz = os.path.join(RAIZ, "..", "..")
        for rel in ("lab-host/convidado/preparar-base.sh", "lab-host/convidado/lab-firstboot.sh", "deploy/instalar-dhcp.sh",
                    "deploy/instalar-dns.sh", "deploy/instalar-agente.sh", "deploy/ubuntu-rede.sh", "deploy/pacote-ubuntu.sh"):
            r = subprocess.run(["bash", "-n", os.path.join(raiz, rel)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{rel}: {r.stderr}")

    def test_unidade_systemd_roda_antes_da_rede_e_do_xrdp(self):
        u = open(os.path.join(RAIZ, "lab-firstboot.service")).read()
        for alvo in ("NetworkManager.service", "xrdp.service", "network-pre.target"):
            self.assertIn(alvo, u.split("Before=")[1].splitlines()[0])
        self.assertIn("ConditionPathExists=!/var/lib/lab-firstboot/feito", u)


class ConfigurarLabTestes(SimpleTestCase):
    """deploy/configurar-lab.sh: grava o segredo no env do console sem imprimi-lo e apaga o temporário."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.env = os.path.join(self.d, "console.env")
        self.tmp = os.path.join(self.d, "seg.txt")
        open(self.env, "w").write("CONSOLE_SECRET_KEY=abc\nCONSOLE_LAB_SEGREDO=antigo\nOUTRA=1\n")
        os.chmod(self.env, 0o640)
        self.script = os.path.join(RAIZ, "..", "..", "deploy", "configurar-lab.sh")

    def rodar(self, conteudo, *args):
        open(self.tmp, "w", newline="").write(conteudo)
        env = {"PATH": "/usr/bin:/bin", "CONSOLE_ENV_FILE": self.env, "LAB_SEGREDO_TMP": self.tmp}
        return subprocess.run(["bash", self.script, *args], env=env, capture_output=True, text=True, timeout=20)

    def test_grava_substitui_sem_duplicar_preserva_permissao_e_apaga_o_temporario(self):
        segredo = "a1b2c3d4" * 8
        r = self.rodar("﻿" + segredo + "\r\n")  # como o PowerShell pode gravar (BOM + CRLF)
        self.assertEqual(r.returncode, 0, r.stderr)
        txt = open(self.env).read()
        self.assertEqual(txt.count("CONSOLE_LAB_SEGREDO="), 1)
        self.assertIn(f"CONSOLE_LAB_SEGREDO={segredo}\n", txt)
        self.assertIn("CONSOLE_LAB_AGENTE_URL=http://192.168.56.1:8765\n", txt)
        self.assertIn("CONSOLE_SECRET_KEY=abc\n", txt)
        self.assertEqual(oct(os.stat(self.env).st_mode & 0o777), "0o640")
        self.assertNotIn(segredo, r.stdout + r.stderr)  # o segredo não aparece na tela
        self.assertFalse(os.path.exists(self.tmp))

    def test_segredo_invalido_nao_altera_nada(self):
        antes = open(self.env).read()
        for ruim in ("curto", "a" * 31, "a b " * 20, "abc;rm -rf /" + "a" * 30, "a" * 129, ""):
            r = self.rodar(ruim)
            self.assertNotEqual(r.returncode, 0, ruim)
            self.assertEqual(open(self.env).read(), antes, ruim)

    def test_url_do_agente_fora_do_padrao_e_recusada(self):
        antes = open(self.env).read()
        for url in ("http://exemplo.com:8765", "https://192.168.56.1:8765", "http://192.168.56.1", "http://192.168.56.1:8765/x;id"):
            r = self.rodar("a" * 40, url)
            self.assertNotEqual(r.returncode, 0, url)
            self.assertEqual(open(self.env).read(), antes, url)


class RedeHostOnlyTestes(SimpleTestCase):
    """deploy/rede-hostonly.sh com `ip`, `ifup` e `nmcli` falsos: nunca mexe na placa NAT nem na da rede interna."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "bin"))
        os.makedirs(os.path.join(self.d, "etc", "network"))
        open(os.path.join(self.d, "etc", "network", "interfaces"), "w").write("auto lo\niface lo inet loopback\nauto enp0s8\niface enp0s8 inet static\n")
        self.log = os.path.join(self.d, "log")
        self.script = os.path.join(RAIZ, "..", "..", "deploy", "rede-hostonly.sh")
        fake = {
            "ip": 'echo "ip $*" >> "$FAKE_LOG"\n'
                  'case "$*" in\n'
                  '  "link show enp0s9"|"link show enp0s3"|"link show enp0s8") exit 0;;\n'
                  '  "-4 route show default") echo "default via 10.0.2.2 dev enp0s3";;\n'
                  '  "-4 addr show dev enp0s8") echo "    inet 192.168.100.10/24 brd 192.168.100.255 scope global enp0s8";;\n'
                  '  "-4 addr show dev enp0s9") [ -f "$FAKE_UP" ] && echo "    inet 192.168.56.10/24 scope global enp0s9";;\n'
                  '  "link show"*) exit 1;;\n'
                  'esac\nexit 0',
            "ifup": 'echo "ifup $*" >> "$FAKE_LOG"; touch "$FAKE_UP"',
            "ping": "exit 1",
        }
        for n, c in fake.items():
            p = os.path.join(self.d, "bin", n)
            open(p, "w").write("#!/bin/bash\n" + c + "\n")
            os.chmod(p, 0o755)

    def rodar(self, *args):
        env = {"PATH": os.path.join(self.d, "bin") + ":/usr/bin:/bin", "LAB_ETC_DIR": os.path.join(self.d, "etc"), "FAKE_LOG": self.log,
               "FAKE_UP": os.path.join(self.d, "up")}
        return subprocess.run(["bash", self.script, *args], env=env, capture_output=True, text=True, timeout=20)

    def test_configura_a_placa_nova_sem_gateway(self):
        r = self.rodar("enp0s9")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        conf = open(os.path.join(self.d, "etc", "network", "interfaces.d", "hostonly-lab")).read()
        self.assertIn("iface enp0s9 inet static", conf)
        self.assertIn("address 192.168.56.10/24", conf)
        self.assertNotRegex(conf, r"(?m)^\s*gateway")
        self.assertIn("source /etc/network/interfaces.d/*", open(os.path.join(self.d, "etc", "network", "interfaces")).read())
        self.assertIn("ifup enp0s9", open(self.log).read())

    def test_recusa_a_placa_nat_e_a_da_rede_interna(self):
        for iface, motivo in (("enp0s3", "rota padrão"), ("enp0s8", "rede interna")):
            r = self.rodar(iface)
            self.assertEqual(r.returncode, 1, iface)
            self.assertIn("RECUSADO", r.stderr, iface)
        self.assertFalse(os.path.exists(os.path.join(self.d, "etc", "network", "interfaces.d", "hostonly-lab")))

    def test_nome_de_interface_invalido_ou_inexistente(self):
        for ruim in ("", "enp0s9;id", "ENP0S9", "../x", "enp0s77"):
            self.assertNotEqual(self.rodar(*([ruim] if ruim else [])).returncode, 0, ruim)

    def test_desfazer_remove_o_arquivo(self):
        self.assertEqual(self.rodar("enp0s9").returncode, 0)
        r = self.rodar("--desfazer", "enp0s9")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.d, "etc", "network", "interfaces.d", "hostonly-lab")))


class UbuntuRedeTestes(SimpleTestCase):
    """deploy/ubuntu-rede.sh com `nmcli` e `ip` falsos e com ESTADO: troca para DHCP, volta sozinho se o Kea não responder."""

    NMCLI = r'''
S="$FAKE_STATE"
echo "nmcli $*" >> "$FAKE_LOG"
if [ "$1" = "-t" ] && [ "$2" = "-f" ]; then
  case "$3" in
    NAME,TYPE) echo "Wired connection 1:802-3-ethernet"; [ -f "$S/duas" ] && echo "Outra:802-3-ethernet"; echo "lo:loopback";;
    NAME,DEVICE) echo "Wired connection 1:enp0s3";;
  esac
  exit 0
fi
if [ "$1" = "-g" ]; then
  f="$S/$2"; [ -f "$f" ] && cat "$f"; echo; exit 0
fi
if [ "$1" = "connection" ] && [ "$2" = "modify" ]; then
  shift 3
  while [ $# -gt 1 ]; do printf '%s' "$2" > "$S/$1"; shift 2; done
  exit 0
fi
if [ "$1" = "connection" ] && [ "$2" = "up" ]; then exit 0; fi
if [ "$1" = "-f" ]; then echo "DHCP4.OPTION[1]: dhcp_server_identifier = 192.168.100.10"; exit 0; fi
exit 0
'''
    IP = r'''
S="$FAKE_STATE"
if [ "$1 $2 $3 $4 $5" = "-4 -o addr show dev" ]; then
  m="$(cat "$S/ipv4.method")"
  if [ "$m" = "manual" ] || [ -f "$S/dhcp_ok" ]; then
    a="$(cat "$S/ipv4.addresses")"; [ "$m" = "manual" ] || a="192.168.100.20/24"
    echo "2: enp0s3    inet $a brd 192.168.100.255 scope global enp0s3"
  fi
fi
exit 0
'''

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.estado = os.path.join(self.d, "estado")
        self.bak = os.path.join(self.d, "bak")
        for n in ("bin", "estado"):
            os.makedirs(os.path.join(self.d, n))
        self.log = os.path.join(self.d, "log")
        open(self.log, "w").close()
        self.script = os.path.join(RAIZ, "..", "..", "deploy", "ubuntu-rede.sh")
        for n, c in {"nmcli": self.NMCLI, "ip": self.IP, "id": "echo 0", "sleep": "exit 0"}.items():
            p = os.path.join(self.d, "bin", n)
            open(p, "w").write("#!/bin/bash\n" + c + "\n")
            os.chmod(p, 0o755)
        self.grava("ipv4.method", "manual")
        self.grava("ipv4.addresses", "192.168.100.20/24")
        self.grava("ipv4.gateway", "")
        self.grava("ipv4.dns", "192.168.100.10")

    def grava(self, chave, valor):
        open(os.path.join(self.estado, chave), "w").write(valor)

    def le(self, chave):
        return open(os.path.join(self.estado, chave)).read()

    def rodar(self, *args):
        env = {"PATH": os.path.join(self.d, "bin") + ":/usr/bin:/bin", "FAKE_STATE": self.estado, "FAKE_LOG": self.log,
               "N2_ESTADO_DIR": self.bak, "N2_ESPERA": "2"}
        return subprocess.run(["bash", self.script, *args], env=env, capture_output=True, text=True, timeout=20)

    def test_estado_nao_altera_nada(self):
        r = self.rodar("estado")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("método:   manual", r.stdout)
        self.assertNotIn("modify", open(self.log).read())

    def test_dhcp_guarda_a_configuracao_fixa_e_troca_o_metodo(self):
        self.grava("dhcp_ok", "1")
        r = self.rodar("dhcp")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.le("ipv4.method"), "auto")
        self.assertEqual(self.le("ipv4.addresses"), "")
        copia = open(os.path.join(self.bak, "Wired_connection_1.bak")).read()
        self.assertIn("addresses=192.168.100.20/24", copia)
        self.assertIn("dns=192.168.100.10", copia)
        self.assertEqual(oct(os.stat(os.path.join(self.bak, "Wired_connection_1.bak")).st_mode & 0o777), "0o600")
        self.assertIn("dhcp_server_identifier = 192.168.100.10", r.stdout)

    def test_sem_resposta_do_dhcp_volta_sozinho_ao_ip_fixo(self):
        r = self.rodar("dhcp")  # sem dhcp_ok: o Kea "não respondeu"
        self.assertEqual(r.returncode, 1)
        self.assertIn("Voltando ao IP fixo", r.stderr)
        self.assertEqual(self.le("ipv4.method"), "manual")
        self.assertEqual(self.le("ipv4.addresses"), "192.168.100.20/24")

    def test_estatico_restaura_o_original_e_a_primeira_copia_nunca_e_sobrescrita(self):
        self.grava("ipv4.addresses", "192.168.100.20/24")
        self.grava("ipv4.gateway", "192.168.100.1")
        self.grava("dhcp_ok", "1")
        self.assertEqual(self.rodar("dhcp").returncode, 0)
        self.assertEqual(self.rodar("dhcp").returncode, 0)  # segunda vez: método já é auto, a cópia continua a original
        copia = open(os.path.join(self.bak, "Wired_connection_1.bak")).read()
        self.assertIn("gateway=192.168.100.1", copia)
        r = self.rodar("estatico")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.le("ipv4.method"), "manual")
        self.assertEqual(self.le("ipv4.addresses"), "192.168.100.20/24")
        self.assertEqual(self.le("ipv4.gateway"), "192.168.100.1")

    def test_copia_adulterada_e_ignorada_e_usa_o_padrao(self):
        os.makedirs(self.bak)
        open(os.path.join(self.bak, "Wired_connection_1.bak"), "w").write("addresses=1.2.3.4/24;rm -rf /\ngateway=\ndns=8.8.8.8\n")
        self.grava("ipv4.method", "auto")
        self.grava("ipv4.addresses", "")
        r = self.rodar("estatico")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.le("ipv4.addresses"), "192.168.100.20/24")
        self.assertEqual(self.le("ipv4.dns"), "192.168.100.10")

    def test_recusa_duas_conexoes_ativas_e_modo_invalido(self):
        self.grava("duas", "1")
        r = self.rodar("dhcp")
        self.assertEqual(r.returncode, 1)
        self.assertIn("achei 2", r.stderr)
        self.assertNotIn("modify", open(self.log).read())
        self.assertEqual(self.rodar("apagar").returncode, 2)


class PacoteUbuntuTestes(SimpleTestCase):
    def test_reune_so_scripts_e_ferramentas_sem_segredos(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        raiz = os.path.abspath(os.path.join(RAIZ, "..", ".."))
        dest = os.path.join(d, "para-ubuntu")
        r = subprocess.run(["bash", os.path.join(raiz, "deploy", "pacote-ubuntu.sh")], env={"PATH": "/usr/bin:/bin", "N2_APP": raiz, "N2_DEST": dest},
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        achados = sorted(os.path.relpath(os.path.join(a, f), dest) for a, _, fs in os.walk(dest) for f in fs)
        self.assertEqual(achados, ["convidado/lab-firstboot.service", "convidado/lab-firstboot.sh", "convidado/preparar-base.sh", "evidencia.sh",
                                   "inventario.sh", "qos_medidor.py", "ubuntu-rede.sh", "verificar_console.py", "verificar_lab.py"])
        for caminho in achados:
            txt = open(os.path.join(dest, caminho), encoding="utf-8").read()
            self.assertNotIn("SECRET_KEY=", txt)

    def test_falha_clara_quando_o_pacote_nao_esta_no_lugar(self):
        r = subprocess.run(["bash", os.path.join(RAIZ, "..", "..", "deploy", "pacote-ubuntu.sh")], env={"PATH": "/usr/bin:/bin", "N2_APP": "/nao/existe",
                           "N2_DEST": "/tmp/n2-nao-criar"}, capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Falta /nao/existe/", r.stderr)
