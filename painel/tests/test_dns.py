"""DNS: agente real (arquivos e comandos de mentira) + servidor DNS de mentira que serve o que foi "carregado".

O servidor falso lê os arquivos de zona gerados pelo agente só depois do "rndc reload" falso, em UDP e TCP:
assim o teste cobre a geração da zona, a validação, o recarregamento e a verificação por consulta.
"""

import ipaddress
import json
import os
import re
import shutil
import socket
import socketserver
import stat
import struct
import subprocess
import tempfile
import threading
import types
from unittest import mock, skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings

from agente import console_agente as ag
from painel import dns_gestao, operacao_servicos, tarefas
from painel.integracao import agente, dns
from painel.integracao.erros import ErroConsole, ResultadoDesconhecido
from painel.models import DnsVersao, EventoAuditoria, Tarefa

SENHA = "Senha-Forte-123"
ZONA, REVERSA = "empresa.test", "100.168.192.in-addr.arpa"
SOA_ARQ = "$TTL 300\n@ IN SOA ns1.empresa.test. admin.empresa.test. (\n        1 ; serial\n        3600 ; refresh\n" \
          "        600 ; retry\n        86400 ; expire\n        300 ) ; negative cache\n@ IN NS ns1.empresa.test.\n"
PLACEHOLDER_DIRETA = SOA_ARQ + "ns1 300 IN A 192.168.100.10\n"

SYSTEMCTL = """#!/bin/bash
d="@D@"
case "$1" in
  show) echo "LoadState=loaded"; echo "ActiveState=active"; echo "SubState=running" ;;
esac
"""
CHECKZONE = """#!/bin/bash
d="@D@"
[ -e "$d/invalido-zona" ] && { echo "zone $1/IN: erro de sintaxe na linha 7" >&2; exit 1; }
grep -q "; serial" "$2" || exit 1
echo "zone $1/IN: loaded serial"
"""
CHECKCONF = """#!/bin/bash
exit 0
"""
RNDC = """#!/bin/bash
d="@D@"; r="@R@"
case "$1" in reload)
  [ -e "$d/falha-reload" ] && { echo "rndc: connect failed" >&2; exit 1; }
  [ -e "$d/nao-carrega" ] && exit 0
  mkdir -p "$d/carregado"
  case "$2" in
    empresa.test) cp "$r/etc/bind/db.empresa.test" "$d/carregado/direta" ;;
    100.168.192.in-addr.arpa) cp "$r/etc/bind/db.192.168.100" "$d/carregado/reversa" ;;
  esac ;;
esac
"""


class ServidorDnsFalso:
    """Serve, por UDP e TCP, os registros dos arquivos que o 'rndc reload' falso copiou para 'carregado'."""

    def __init__(self, pasta_carregado, pasta_estado):
        self.carregado, self.estado = pasta_carregado, pasta_estado
        for _ in range(20):
            self.udp = socketserver.ThreadingUDPServer(("127.0.0.1", 0), self._manipulador_udp())
            try:
                self.tcp = socketserver.ThreadingTCPServer(("127.0.0.1", self.udp.server_address[1]), self._manipulador_tcp())
                break
            except OSError:
                self.udp.server_close()
        self.porta = self.udp.server_address[1]
        self.tcp.daemon_threads = self.udp.daemon_threads = True
        for s in (self.udp, self.tcp):
            threading.Thread(target=s.serve_forever, daemon=True).start()

    def parar(self):
        for s in (self.udp, self.tcp):
            s.shutdown()
            s.server_close()

    # --- leitura das zonas carregadas ------------------------------------------------------------------
    def _zonas(self):
        registros, seriais = {}, {}
        for arq, zona in (("direta", ZONA), ("reversa", REVERSA)):
            caminho = os.path.join(self.carregado, arq)
            if not os.path.exists(caminho):
                continue
            texto = open(caminho).read()
            seriais[zona] = int(re.search(r"(\d+) ; serial", texto).group(1))
            for linha in texto.splitlines():
                m = re.match(r"^(\S+) (\d+) IN (A|CNAME|MX|TXT|PTR) (.+)$", linha)
                if m:
                    nome = zona if m.group(1) == "@" else f"{m.group(1)}.{zona}"
                    valor = m.group(4).strip('"') if m.group(3) == "TXT" else m.group(4)
                    registros.setdefault(nome, []).append((m.group(3), int(m.group(2)), valor))
                m = re.match(r"^@ IN NS (\S+)$", linha)
                if m:
                    registros.setdefault(zona, []).append(("NS", 300, m.group(1)))
            registros.setdefault(zona, []).append(("SOA", 300, f"ns1.{ZONA}. admin.{ZONA}. {seriais[zona]} 3600 600 86400 300"))
        ocultar = os.path.join(self.estado, "ocultar")
        if os.path.exists(ocultar):
            escondido = open(ocultar).read().strip()
            registros.pop(escondido, None)
        return registros

    def _resposta(self, pergunta):
        id_, _flags, qd = struct.unpack("!HHH", pergunta[:6])
        nome, pos = dns._ler_nome(pergunta, 12)
        tipo = struct.unpack("!H", pergunta[pos:pos + 2])[0]
        nome = nome.rstrip(".").lower()
        base = pergunta[12:pos + 4]
        registros = self._zonas()
        if not any(nome == z or nome.endswith("." + z) for z in (ZONA, REVERSA) if registros):
            return struct.pack("!HHHHHH", id_, 0x8405, 1, 0, 0, 0) + base  # REFUSED
        itens = [r for r in registros.get(nome, []) if dns.TIPOS[r[0]] == tipo]
        if not itens and nome not in registros:
            return struct.pack("!HHHHHH", id_, 0x8403, 1, 0, 0, 0) + base  # NXDOMAIN
        corpo = b""
        for t, ttl, valor in itens:
            if t == "A":
                rdata = socket.inet_aton(valor)
            elif t in ("CNAME", "PTR", "NS"):
                rdata = dns._codificar_nome(valor)
            elif t == "MX":
                pref, alvo = valor.split()
                rdata = struct.pack("!H", int(pref)) + dns._codificar_nome(alvo)
            elif t == "TXT":
                rdata = bytes([len(valor)]) + valor.encode()
            else:  # SOA
                m, r, *num = valor.split()
                rdata = dns._codificar_nome(m) + dns._codificar_nome(r) + struct.pack("!IIIII", *map(int, num))
            corpo += b"\xc0\x0c" + struct.pack("!HHIH", dns.TIPOS[t], 1, ttl, len(rdata)) + rdata
        return struct.pack("!HHHHHH", id_, 0x8400, 1, len(itens), 0, 0) + base + corpo

    def _manipulador_udp(self):
        pai = self

        class M(socketserver.BaseRequestHandler):
            def handle(self):
                dados, sock = self.request
                sock.sendto(pai._resposta(dados), self.client_address)

        return M

    def _manipulador_tcp(self):
        pai = self

        class M(socketserver.BaseRequestHandler):
            def handle(self):
                tam = struct.unpack("!H", self.request.recv(2))[0]
                pergunta = b""
                while len(pergunta) < tam:
                    pergunta += self.request.recv(tam - len(pergunta))
                r = pai._resposta(pergunta)
                self.request.sendall(struct.pack("!H", len(r)) + r)

        return M


class Ambiente:
    def __init__(self):
        self.d = tempfile.mkdtemp(prefix="dns-")
        self.raiz, self.estado = os.path.join(self.d, "raiz"), os.path.join(self.d, "estado")
        os.makedirs(os.path.join(self.raiz, "etc/bind"))
        os.makedirs(os.path.join(self.d, "bin"))
        os.makedirs(self.estado)
        cfg = ag.Configuracao()
        cfg.socket, cfg.raiz, cfg.backups = os.path.join(self.d, "agente.sock"), self.raiz, os.path.join(self.d, "backups")
        cfg.timeout_acao = 5
        for nome, modelo in (("systemctl", SYSTEMCTL), ("named-checkzone", CHECKZONE), ("named-checkconf", CHECKCONF),
                             ("rndc", RNDC)):
            caminho = os.path.join(self.d, "bin", nome)
            with open(caminho, "w") as f:
                f.write(modelo.replace("@D@", self.estado).replace("@R@", self.raiz))
            os.chmod(caminho, os.stat(caminho).st_mode | stat.S_IEXEC)
            cfg.bins[nome] = caminho
            if nome == "systemctl":
                cfg.systemctl = caminho
        self.sock = cfg.socket
        self.servidor = ag.ServidorAgente(cfg, {os.getuid()})
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.dns = ServidorDnsFalso(os.path.join(self.estado, "carregado"), self.estado)
        self.zerar()

    def zerar(self):
        """Volta ao estado de 'recém-instalado': zonas mínimas já carregadas, sem marcas de falha."""
        for n in os.listdir(self.estado):
            caminho = os.path.join(self.estado, n)
            shutil.rmtree(caminho) if os.path.isdir(caminho) else os.unlink(caminho)
        shutil.rmtree(self.servidor.cfg.backups, ignore_errors=True)
        self.escrever("etc/bind/db.empresa.test", PLACEHOLDER_DIRETA)
        self.escrever("etc/bind/db.192.168.100", SOA_ARQ)
        os.makedirs(os.path.join(self.estado, "carregado"))
        shutil.copy(os.path.join(self.raiz, "etc/bind/db.empresa.test"), os.path.join(self.estado, "carregado/direta"))
        shutil.copy(os.path.join(self.raiz, "etc/bind/db.192.168.100"), os.path.join(self.estado, "carregado/reversa"))

    def escrever(self, rel, texto):
        with open(os.path.join(self.raiz, rel), "w") as f:
            f.write(texto)

    def ler(self, rel):
        return open(os.path.join(self.raiz, rel)).read()

    def marcar(self, nome, conteudo=""):
        with open(os.path.join(self.estado, nome), "w") as f:
            f.write(conteudo)

    def desmarcar(self, nome):
        try:
            os.unlink(os.path.join(self.estado, nome))
        except FileNotFoundError:
            pass

    def parar(self):
        self.servidor.shutdown()
        self.servidor.server_close()
        self.dns.parar()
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


def reg(zona, nome, tipo, valor, **kw):
    return {"zona": zona, "nome": nome, "tipo": tipo, "valor": valor, **kw}


BASE = [reg("direta", "ns1", "A", "192.168.100.10"), reg("direta", "site", "A", "192.168.100.10"),
        reg("direta", "@", "MX", "correio.empresa.test.", prio=10), reg("direta", "correio", "A", "192.168.100.10"),
        reg("reversa", "10", "PTR", "site.empresa.test.")]


class AgenteDnsTestes(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = Ambiente()
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        cls.a.parar()
        super().tearDownClass()

    def setUp(self):
        self.a.zerar()

    def aplicar(self, registros=None, serial=None, **extra):
        AgenteDnsTestes.n += 1
        return self.a.pedir(op="dns_aplicar", id=f"t{AgenteDnsTestes.n}", serial=serial or 2026120401,
                            registros=BASE if registros is None else registros, **extra)

    def test_aplicar_gera_as_duas_zonas_com_serial_e_registros(self):
        r = self.aplicar()
        self.assertTrue(r["ok"], r)
        direta, reversa = self.a.ler("etc/bind/db.empresa.test"), self.a.ler("etc/bind/db.192.168.100")
        self.assertIn("2026120401 ; serial", direta)
        self.assertIn("site 300 IN A 192.168.100.10", direta)
        self.assertIn("@ 300 IN MX 10 correio.empresa.test.", direta)
        self.assertIn("10 300 IN PTR site.empresa.test.", reversa)
        self.assertIn("@ IN NS ns1.empresa.test.", reversa)
        self.assertEqual(self.a.pedir(op="dns_estado")["dados"]["serial_direta"], 2026120401)

    def test_guarda_copia_da_versao_anterior(self):
        r = self.aplicar()
        pasta = os.path.join(self.a.servidor.cfg.backups, "dns", r["dados"]["backup_id"])
        self.assertEqual(open(os.path.join(pasta, "direta.bak")).read(), PLACEHOLDER_DIRETA)

    def test_zona_recarregada_e_servida(self):
        self.aplicar()
        self.assertEqual(dns.serial_soa(ZONA, "127.0.0.1", self.a.dns.porta), 2026120401)

    def test_entradas_perigosas_sao_recusadas_sem_tocar_nos_arquivos(self):
        antes = self.a.ler("etc/bind/db.empresa.test")
        ruins = [
            reg("direta", "x\n@ IN A 1.1.1.1", "A", "192.168.100.5"),
            reg("direta", "x", "A", "192.168.100.5\n"),
            reg("direta", "x", "A", "8.8.8.8"),
            reg("direta", "x", "A", "192.168.100.300"),
            reg("direta", "x", "TXT", 'a"; b'),
            reg("direta", "x", "TXT", "a\n"),
            reg("direta", "x", "CNAME", "fora.example.com."),
            reg("direta", "x", "CNAME", "site.empresa.test"),
            reg("direta", "x", "MX", "correio.empresa.test.", prio=70000),
            reg("direta", "x", "MX", "correio.empresa.test.", prio=True),
            reg("direta", "x", "PTR", "site.empresa.test."),
            reg("reversa", "x", "A", "192.168.100.5"),
            reg("reversa", "300", "PTR", "site.empresa.test."),
            reg("direta", "Maiusculo", "A", "192.168.100.5"),
            reg("direta", "x", "A", "192.168.100.5", ttl=5),
            reg("zona-falsa", "x", "A", "192.168.100.5"),
            reg("direta", "x", "NS", "ns1.empresa.test."),
            reg("direta", "x", "SOA", "ns1.empresa.test."),
            "texto solto",
        ]
        for ruim in ruins:
            r = self.aplicar([*BASE, ruim])
            self.assertEqual((r["ok"], r["erro"]), (False, "entrada_invalida"), ruim)
        self.assertEqual(self.a.ler("etc/bind/db.empresa.test"), antes)

    def test_duplicado_e_lista_invalida(self):
        self.assertEqual(self.aplicar([*BASE, BASE[1]])["erro"], "entrada_invalida")
        self.assertEqual(self.aplicar("nada")["erro"], "entrada_invalida")
        self.assertEqual(self.aplicar([BASE[0]] * 1 + [reg("direta", f"h{i}", "A", "192.168.100.9") for i in range(201)])["erro"],
                         "entrada_invalida")

    def test_serial_precisa_crescer_e_id_ser_valido(self):
        self.assertTrue(self.aplicar(serial=2026120402)["ok"])
        self.assertEqual(self.aplicar(serial=2026120402)["erro"], "serial_invalido")
        self.assertEqual(self.aplicar(serial=2026120401)["erro"], "serial_invalido")
        for ruim in (0, -1, "5", True, 2 ** 32):
            self.assertEqual(self.aplicar(serial=ruim)["erro"], "serial_invalido", ruim)
        r = self.a.pedir(op="dns_aplicar", id="../fuga", serial=2026120499, registros=BASE)
        self.assertEqual(r["erro"], "id_invalido")
        r = self.a.pedir(op="dns_aplicar", id="ok\n", serial=2026120499, registros=BASE)
        self.assertEqual(r["erro"], "id_invalido")

    def test_named_checkzone_recusa_e_nada_muda(self):
        antes = self.a.ler("etc/bind/db.empresa.test")
        self.a.marcar("invalido-zona")
        r = self.aplicar()
        self.assertEqual((r["ok"], r["erro"]), (False, "validacao"))
        self.assertIn("sintaxe", r["mensagem"])
        self.assertEqual(self.a.ler("etc/bind/db.empresa.test"), antes)
        self.assertEqual([n for n in os.listdir(os.path.join(self.a.raiz, "etc/bind")) if n.endswith("tmp")], [])
        self.assertEqual(dns.serial_soa(ZONA, "127.0.0.1", self.a.dns.porta), 1)

    def test_falha_do_rndc_restaura_os_arquivos(self):
        antes = self.a.ler("etc/bind/db.empresa.test")
        self.a.marcar("falha-reload")
        r = self.aplicar()
        self.assertEqual((r["ok"], r["erro"]), (False, "aplicacao"))
        self.assertEqual(self.a.ler("etc/bind/db.empresa.test"), antes)
        self.assertEqual(self.a.pedir(op="dns_estado")["dados"]["serial_direta"], 1)

    def test_estado_informa_seriais_e_checkconf(self):
        d = self.a.pedir(op="dns_estado")["dados"]
        self.assertEqual((d["serial_direta"], d["serial_reversa"], d["checkconf"]["ok"]), (1, 1, True))

    def test_dns_e_um_servico_controlavel(self):
        r = self.a.pedir(op="status", servico="dns")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["dados"]["unidade"], "named.service")


CLIENTE_CFG = {"servico": "x"}


@override_settings(TAREFAS_EM_SEGUNDO_PLANO=False)
class DnsDoConsoleTestes(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = Ambiente()

    @classmethod
    def tearDownClass(cls):
        cls.a.parar()
        super().tearDownClass()

    def setUp(self):
        a = self.a
        a.zerar()
        for cfg in (override_settings(AGENTE={"socket": a.sock, "timeout": 3, "timeout_acao": 5}),
                    override_settings(DNS={**settings.DNS, "servidor": "127.0.0.1", "porta": a.dns.porta,
                                           "prazo_verificacao": 1, "timeout": 1})):
            cfg.enable()
            self.addCleanup(cfg.disable)
        call_command("criar_perfis", verbosity=0)
        User = get_user_model()
        self.adm = User.objects.create_superuser("adm", password=SENHA)
        self.adm.groups.add(Group.objects.get(name="administrador"))
        self.op = User.objects.create_user("op1", password=SENHA)
        self.op.groups.add(Group.objects.get(name="operador"))
        self.lei = User.objects.create_user("lei1", password=SENHA)
        self.lei.groups.add(Group.objects.get(name="leitor"))
        call_command("dns_inicializar", verbosity=0)

    # utilidades
    def pedir(self, acao, entrada=None, **kw):
        t, _ = dns_gestao.solicitar(self.adm, "administrador", acao, entrada, **kw)
        return t

    def reg(self, nome, tipo="A"):
        return next((r for r in dns_gestao.atual().registros if r["nome"] == nome and r["tipo"] == tipo), None)

    def consulta(self, nome, tipo="A", proto="udp"):
        return dns.consultar(nome, tipo, "127.0.0.1", self.a.dns.porta, proto, 1)

    def valores(self, nome, tipo="A", proto="udp"):
        return [i["valor"] for i in self.consulta(nome, tipo, proto)["respostas"]]

    # --- inicialização -------------------------------------------------------------------------
    def test_inicializar_cria_versao_1_original_e_o_servidor_responde(self):
        v = dns_gestao.atual()
        self.assertEqual((v.versao, v.estado, v.origem), (1, "atual", "original"))
        self.assertGreater(v.serial, 2020010100)
        self.assertEqual(self.valores("site.empresa.test"), ["192.168.100.10"])
        self.assertEqual(self.valores("empresa.test", "MX"), ["10 correio.empresa.test."])
        self.assertEqual(self.valores("10.100.168.192.in-addr.arpa", "PTR"), ["site.empresa.test."])
        self.assertEqual(self.valores("www.empresa.test", "CNAME", "tcp"), ["site.empresa.test."])
        self.assertEqual(dns.serial_soa(ZONA, "127.0.0.1", self.a.dns.porta, "tcp"), v.serial)
        e = EventoAuditoria.objects.get(recurso="dns", acao="inicializar")
        self.assertEqual(e.resultado, "sucesso")

    def test_inicializar_duas_vezes_nao_cria_outra_versao(self):
        self.assertIsNone(dns_gestao.inicializar())
        self.assertEqual(DnsVersao.objects.count(), 1)

    def test_primeira_aplicacao_recusada_nao_impede_nova_tentativa(self):
        DnsVersao.objects.update(estado="recusada")  # como se a zona inicial tivesse sido recusada pelo named-checkzone
        self.assertFalse(dns_gestao.inicializado())
        nova = dns_gestao.inicializar()
        self.assertEqual((nova.versao, nova.estado), (2, "atual"))
        self.assertEqual(DnsVersao.objects.get(versao=1).estado, "recusada")  # o histórico continua mostrando a tentativa falha
        self.assertIsNone(dns_gestao.inicializar())  # e agora, sim, repetir não cria outra

    def test_antes_de_inicializar_alterar_e_recusado(self):
        DnsVersao.objects.all().delete()
        with self.assertRaises(ErroConsole) as cm:
            self.pedir("criar", {"nome": "x", "tipo": "A", "valor": "192.168.100.5"})
        self.assertEqual(cm.exception.codigo, "dns_nao_inicializado")

    # --- T-DNS-01: criar e alterar ----------------------------------------------------------------
    def test_criar_registro_vira_versao_atual_e_o_servidor_responde(self):
        v1 = dns_gestao.atual()
        t = self.pedir("criar", {"nome": "teste", "tipo": "a", "valor": "192.168.100.50", "ttl": "120"})
        self.assertEqual(t.estado, "concluida", t.detalhe)
        v2 = dns_gestao.atual()
        self.assertEqual((v2.versao, v2.estado, v2.origem, v2.autor), (2, "atual", "alteracao", "adm"))
        self.assertGreater(v2.serial, v1.serial)
        self.assertEqual(DnsVersao.objects.get(versao=1).estado, "anterior")
        self.assertEqual(self.valores("teste.empresa.test"), ["192.168.100.50"])
        self.assertEqual(self.valores("teste.empresa.test", "A", "tcp"), ["192.168.100.50"])
        self.assertEqual(self.consulta("teste.empresa.test")["respostas"][0]["ttl"], 120)
        e = EventoAuditoria.objects.filter(recurso="dns", acao="criar").latest("instante")
        self.assertEqual((e.resultado, e.usuario), ("sucesso", "adm"))
        self.assertEqual(e.diferenca, {"teste.empresa.test A": {"de": None, "para": "192.168.100.50"}})

    def test_alterar_registro_troca_o_valor_e_o_antigo_deixa_de_responder(self):
        self.pedir("criar", {"nome": "teste", "tipo": "A", "valor": "192.168.100.50"})
        r = self.reg("teste")
        t = self.pedir("alterar", {"nome": "teste", "tipo": "A", "valor": "192.168.100.51"}, id_=r["id"])
        self.assertEqual(t.estado, "concluida", t.detalhe)
        self.assertEqual(self.valores("teste.empresa.test"), ["192.168.100.51"])
        e = EventoAuditoria.objects.filter(recurso="dns", acao="alterar").latest("instante")
        self.assertEqual(e.diferenca, {"teste.empresa.test A": {"de": "192.168.100.50", "para": "192.168.100.51"}})
        self.assertEqual(DnsVersao.objects.filter(estado="atual").count(), 1)

    def test_remover_registro_gera_nxdomain(self):
        self.pedir("criar", {"nome": "teste", "tipo": "A", "valor": "192.168.100.50"})
        self.pedir("remover", id_=self.reg("teste")["id"])
        r = self.consulta("teste.empresa.test")
        self.assertEqual((r["rcode"], r["respostas"]), ("NXDOMAIN", []))

    def test_nomes_sao_normalizados(self):
        self.pedir("criar", {"nome": "Novo.EMPRESA.test", "tipo": "A", "valor": "192.168.100.60"})
        self.pedir("criar", {"nome": "alias", "tipo": "CNAME", "valor": "novo"})
        self.pedir("criar", {"nome": "192.168.100.60", "tipo": "PTR", "valor": "novo.empresa.test"})
        self.assertEqual(self.valores("alias.empresa.test", "CNAME"), ["novo.empresa.test."])
        self.assertEqual(self.valores("60.100.168.192.in-addr.arpa", "PTR"), ["novo.empresa.test."])

    # --- T-DNS-02: nome inexistente, entrada inválida, restauração ---------------------------------
    def test_nome_inexistente_responde_nxdomain(self):
        r = self.consulta("inexistente.empresa.test")
        self.assertEqual((r["rcode"], r["respostas"]), ("NXDOMAIN", []))

    def test_entradas_invalidas_sao_recusadas_antes_de_criar_tarefa(self):
        antes = Tarefa.objects.count()
        casos = [
            ({"nome": "x", "tipo": "A", "valor": "999.1.1.1"}, "entrada_invalida"),
            ({"nome": "x", "tipo": "A", "valor": "8.8.8.8"}, "entrada_invalida"),
            ({"nome": "Nome Com Espaco", "tipo": "A", "valor": "192.168.100.5"}, "entrada_invalida"),
            ({"nome": "x;y", "tipo": "A", "valor": "192.168.100.5"}, "entrada_invalida"),
            ({"nome": "x", "tipo": "SOA", "valor": "x"}, "entrada_invalida"),
            ({"nome": "x", "tipo": "NS", "valor": "ns1"}, "entrada_invalida"),
            ({"nome": "x", "tipo": "TXT", "valor": 'a"b'}, "entrada_invalida"),
            ({"nome": "x", "tipo": "A", "valor": "192.168.100.5", "ttl": "5"}, "entrada_invalida"),
            ({"nome": "x", "tipo": "A", "valor": "192.168.100.5", "ttl": "abc"}, "entrada_invalida"),
            ({"nome": "x", "tipo": "MX", "valor": "correio", "prio": "-1"}, "entrada_invalida"),
            ({"nome": "x", "tipo": "CNAME", "valor": "exemplo.com"}, "entrada_invalida"),
            ({"nome": "site", "tipo": "A", "valor": "192.168.100.77"}, "duplicado"),  # um A por nome
            ({"nome": "site", "tipo": "CNAME", "valor": "correio"}, "conflito"),
            ({"nome": "www", "tipo": "A", "valor": "192.168.100.5"}, "conflito"),  # www é CNAME
            ({"nome": "@", "tipo": "CNAME", "valor": "site"}, "conflito"),
            ({"nome": "novo", "tipo": "CNAME", "valor": "naoexiste"}, "em_uso"),
            ({"nome": "@", "tipo": "MX", "valor": "naoexiste", "prio": "20"}, "em_uso"),
            ({"nome": "99", "tipo": "PTR", "valor": "site"}, "em_uso"),  # 192.168.100.99 não é o A de site
            ({"nome": "10", "tipo": "PTR", "valor": "correio"}, "duplicado"),
        ]
        for entrada, codigo in casos:
            with self.assertRaises(ErroConsole, msg=entrada) as cm:
                self.pedir("criar", entrada)
            self.assertEqual(cm.exception.codigo, codigo, entrada)
        self.assertEqual(Tarefa.objects.count(), antes)
        self.assertEqual(DnsVersao.objects.count(), 1)

    def test_nao_remove_destino_em_uso_nem_o_registro_essencial(self):
        for nome, codigo in (("ns1", "protegido"), ("site", "em_uso"), ("correio", "em_uso")):
            with self.assertRaises(ErroConsole, msg=nome) as cm:
                self.pedir("remover", id_=self.reg(nome)["id"])
            self.assertEqual(cm.exception.codigo, codigo, nome)
        with self.assertRaises(ErroConsole) as cm:  # só o valor de um registro essencial pode mudar
            self.pedir("alterar", {"nome": "ns2", "tipo": "A", "valor": "192.168.100.10"}, id_=self.reg("ns1")["id"])
        self.assertEqual(cm.exception.codigo, "protegido")
        with self.assertRaises(ErroConsole) as cm:
            self.pedir("remover", id_="inexistente")
        self.assertEqual(cm.exception.codigo, "nao_encontrado_registro")

    def test_remover_na_ordem_certa_funciona(self):
        self.pedir("remover", id_=self.reg("www", "CNAME")["id"])
        self.pedir("remover", id_=self.reg("20", "PTR")["id"] if False else next(
            r for r in dns_gestao.atual().registros if r["tipo"] == "PTR" and r["nome"] == "20")["id"])
        self.pedir("remover", id_=self.reg("cliente")["id"])
        self.assertEqual(self.consulta("cliente.empresa.test")["rcode"], "NXDOMAIN")

    def test_sem_mudanca_e_recusada(self):
        r = self.reg("site")
        with self.assertRaises(ErroConsole) as cm:
            self.pedir("alterar", {"nome": "site", "tipo": "A", "valor": "192.168.100.10"}, id_=r["id"])
        self.assertEqual(cm.exception.codigo, "sem_mudanca")

    def test_restaurar_versao_anterior_devolve_o_registro_com_novo_serial(self):
        self.pedir("criar", {"nome": "teste", "tipo": "A", "valor": "192.168.100.50"})  # v2
        self.pedir("alterar", {"nome": "teste", "tipo": "A", "valor": "192.168.100.51"}, id_=self.reg("teste")["id"])  # v3
        serial3 = dns_gestao.atual().serial
        t = self.pedir("restaurar", versao=2)
        self.assertEqual(t.estado, "concluida", t.detalhe)
        v4 = dns_gestao.atual()
        self.assertEqual((v4.versao, v4.origem, v4.restaura_versao), (4, "restauracao", 2))
        self.assertGreater(v4.serial, serial3)  # o serial nunca volta
        self.assertEqual(self.valores("teste.empresa.test"), ["192.168.100.50"])
        self.pedir("restaurar", versao=1)
        self.assertEqual(self.consulta("teste.empresa.test")["rcode"], "NXDOMAIN")
        e = EventoAuditoria.objects.filter(recurso="dns", acao="restaurar").latest("instante")
        self.assertEqual(e.resultado, "sucesso")

    def test_restaurar_versao_invalida_ou_em_vigor_e_recusado(self):
        for versao, codigo in ((1, "sem_mudanca"), (9, "versao_invalida")):
            with self.assertRaises(ErroConsole, msg=versao) as cm:
                self.pedir("restaurar", versao=versao)
            self.assertEqual(cm.exception.codigo, codigo)

    # --- falhas -------------------------------------------------------------------------------------
    def test_recusa_do_named_checkzone_nao_substitui_a_versao_em_vigor(self):
        antes = self.a.ler("etc/bind/db.empresa.test")
        self.a.marcar("invalido-zona")
        t = self.pedir("criar", {"nome": "teste", "tipo": "A", "valor": "192.168.100.50"})
        self.assertEqual(t.estado, "falha")
        self.assertIn("recusada", t.detalhe.lower())
        self.assertEqual(dns_gestao.atual().versao, 1)
        v2 = DnsVersao.objects.get(versao=2)
        self.assertEqual(v2.estado, "recusada")
        self.assertIn("sintaxe", v2.validacao)
        self.assertEqual(self.a.ler("etc/bind/db.empresa.test"), antes)
        self.assertEqual(self.consulta("teste.empresa.test")["rcode"], "NXDOMAIN")
        e = EventoAuditoria.objects.filter(recurso="dns", acao="criar").latest("instante")
        self.assertEqual(e.resultado, "falha")

    def test_verificacao_por_consulta_falha_e_a_versao_anterior_volta_com_serial_maior(self):
        self.a.marcar("ocultar", "teste.empresa.test")  # o servidor "esquece" o registro novo
        t = self.pedir("criar", {"nome": "teste", "tipo": "A", "valor": "192.168.100.50"})
        self.assertEqual(t.estado, "falha")
        self.assertIn("verifica", t.detalhe.lower())
        v2 = DnsVersao.objects.get(versao=2)
        self.assertEqual(v2.estado, "revertida")
        self.assertIn("reaplicada", v2.validacao)
        self.assertEqual(dns_gestao.atual().versao, 1)
        serial_arquivo = self.a.pedir(op="dns_estado")["dados"]["serial_direta"]
        self.assertGreater(serial_arquivo, v2.serial)  # a reversão usa um serial ainda maior
        self.assertNotIn("teste", self.a.ler("etc/bind/db.empresa.test"))

    def test_serial_servido_diferente_reverte(self):
        self.a.marcar("nao-carrega")  # rndc "funciona", mas o servidor continua com a zona antiga
        t = self.pedir("criar", {"nome": "teste", "tipo": "A", "valor": "192.168.100.50"})
        self.assertEqual(t.estado, "falha")
        self.assertEqual(DnsVersao.objects.get(versao=2).estado, "revertida")
        self.assertEqual(dns_gestao.atual().versao, 1)

    def test_resultado_desconhecido_e_reconciliado_pelo_serial_servido(self):
        real = agente.chamar

        def perde_resposta(op, *a, **k):
            r = real(op, *a, **k)
            if op == "dns_aplicar":
                raise ResultadoDesconhecido("resposta perdida")
            return r

        with mock.patch("painel.dns_gestao.agente.chamar", side_effect=perde_resposta):
            t = self.pedir("criar", {"nome": "teste", "tipo": "A", "valor": "192.168.100.50"})
        self.assertEqual(t.estado, "resultado_desconhecido")
        self.assertEqual(DnsVersao.objects.get(versao=2).estado, "incerta")
        self.assertEqual(dns_gestao.atual().versao, 1)
        operacao_servicos.reconciliar(t)
        t.refresh_from_db()
        self.assertEqual(t.estado, "concluida")
        self.assertEqual(dns_gestao.atual().versao, 2)
        self.assertEqual(self.valores("teste.empresa.test"), ["192.168.100.50"])

    def test_reconciliacao_quando_nada_foi_aplicado_libera_nova_tentativa(self):
        def perde(op, *a, **k):
            if op == "dns_aplicar":
                raise ResultadoDesconhecido("o agente não respondeu")
            return agente.chamar.__wrapped__(op, *a, **k) if hasattr(agente.chamar, "__wrapped__") else {}

        real = agente.chamar

        def sem_aplicar(op, *a, **k):
            if op == "dns_aplicar":
                raise ResultadoDesconhecido("o agente não respondeu")
            return real(op, *a, **k)

        with mock.patch("painel.dns_gestao.agente.chamar", side_effect=sem_aplicar):
            t = self.pedir("criar", {"nome": "teste", "tipo": "A", "valor": "192.168.100.50"})
        operacao_servicos.reconciliar(t)
        t.refresh_from_db()
        self.assertEqual(t.estado, "falha")
        self.assertIn("pode repetir", t.detalhe)
        self.assertEqual(DnsVersao.objects.get(versao=2).estado, "recusada")

    def test_agente_indisponivel_nao_altera_nada(self):
        with override_settings(AGENTE={"socket": "/tmp/nao-existe.sock", "timeout": 1, "timeout_acao": 1}):
            t = self.pedir("criar", {"nome": "teste", "tipo": "A", "valor": "192.168.100.50"})
        self.assertEqual(t.estado, "falha")
        self.assertEqual(dns_gestao.atual().versao, 1)
        self.assertEqual(DnsVersao.objects.get(versao=2).estado, "recusada")

    def test_banco_garante_uma_unica_versao_atual(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            DnsVersao.objects.create(versao=50, serial=1, registros=[], estado="atual", autor="x")

    def test_idempotencia_ignora_a_repeticao(self):
        t1, c1 = dns_gestao.solicitar(self.adm, "administrador", "criar",
                                      {"nome": "teste", "tipo": "A", "valor": "192.168.100.50"}, idem="abc12345")
        t2, c2 = dns_gestao.solicitar(self.adm, "administrador", "criar",
                                      {"nome": "teste", "tipo": "A", "valor": "192.168.100.50"}, idem="abc12345")
        self.assertEqual((c1, t1.id), (True, t2.id))
        self.assertFalse(c2)

    # --- API e autorização --------------------------------------------------------------------------
    def entrar(self, usuario):
        c = self.client_class()
        self.assertTrue(c.login(username=usuario, password=SENHA))
        return c

    def test_api_exige_login(self):
        self.assertEqual(self.client.get("/api/dns/").status_code, 401)
        self.assertEqual(self.client.post("/api/dns/registros/", {"nome": "x"}).status_code, 401)

    def test_leitor_consulta_mas_nao_altera(self):
        c = self.entrar("lei1")
        r = c.get("/api/dns/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["versao_atual"], 1)
        self.assertTrue(any(i["fqdn"] == "site.empresa.test" for i in r.json()["registros"]))
        for caminho in ("/api/dns/registros/", f"/api/dns/registros/{self.reg('site')['id']}/",
                        f"/api/dns/registros/{self.reg('site')['id']}/remover/", "/api/dns/restaurar/"):
            self.assertEqual(c.post(caminho, {"nome": "x", "tipo": "A", "valor": "192.168.100.5", "versao": "1"}).status_code,
                             403, caminho)
        self.assertEqual(DnsVersao.objects.count(), 1)
        self.assertTrue(EventoAuditoria.objects.filter(usuario="lei1", recurso="dns", resultado="negado").exists())

    def test_operador_cria_e_acompanha_pela_tarefa(self):
        c = self.entrar("op1")
        r = c.post("/api/dns/registros/", {"nome": "api", "tipo": "A", "valor": "192.168.100.70", "idem": "k1"})
        self.assertEqual(r.status_code, 202, r.content)
        tarefa = c.get(f"/api/tarefas/{r.json()['id']}/").json()
        self.assertEqual(tarefa["estado"], "concluida")
        self.assertEqual(self.valores("api.empresa.test"), ["192.168.100.70"])

    def test_api_devolve_codigos_de_erro_adequados(self):
        c = self.entrar("op1")
        r = c.post("/api/dns/registros/", {"nome": "x", "tipo": "A", "valor": "8.8.8.8"})
        self.assertEqual((r.status_code, r.json()["erro"]), (400, "entrada_invalida"))
        r = c.post("/api/dns/registros/", {"nome": "site", "tipo": "A", "valor": "192.168.100.80"})
        self.assertEqual((r.status_code, r.json()["erro"]), (409, "duplicado"))
        r = c.post(f"/api/dns/registros/{self.reg('ns1')['id']}/remover/")
        self.assertEqual((r.status_code, r.json()["erro"]), (403, "protegido"))
        r = c.post("/api/dns/registros/zzzz/remover/")
        self.assertEqual((r.status_code, r.json()["erro"]), (404, "nao_encontrado_registro"))
        r = c.post("/api/dns/restaurar/", {"versao": "abc"})
        self.assertEqual(r.status_code, 400)

    def test_api_consultar_mostra_a_resposta_do_servidor(self):
        c = self.entrar("lei1")
        r = c.post("/api/dns/consultar/", {"nome": "site.empresa.test", "tipo": "A", "proto": "tcp"}).json()
        self.assertEqual((r["rcode"], r["proto"], r["respostas"][0]["valor"]), ("NOERROR", "tcp", "192.168.100.10"))
        r = c.post("/api/dns/consultar/", {"nome": "nao-existe.empresa.test", "tipo": "A"}).json()
        self.assertEqual((r["rcode"], r["respostas"]), ("NXDOMAIN", []))
        for ruim in ({"nome": "a b", "tipo": "A"}, {"nome": "x" * 300, "tipo": "A"}, {"nome": "x", "tipo": "XYZ"},
                     {"nome": "x", "tipo": "A", "proto": "icmp"}, {"nome": "", "tipo": "A"}):
            self.assertEqual(c.post("/api/dns/consultar/", ruim).status_code, 400, ruim)

    def test_pagina_dns_exige_login_e_abre(self):
        self.assertEqual(self.client.get("/dns/").status_code, 302)
        self.assertEqual(self.entrar("lei1").get("/dns/").status_code, 200)

    def test_autoteste_executa_o_ciclo_completo(self):
        from io import StringIO
        saida = StringIO()
        call_command("autoteste_dns", "--alterar", stdout=saida)
        texto = saida.getvalue()
        self.assertNotIn("FALHA", texto)
        self.assertIn("nome inexistente → NXDOMAIN", texto)
        self.assertIn("restaurar v2", texto)
        self.assertEqual(dns_gestao.atual().versao, 5)  # criar, alterar, restaurar e remover depois da v1
        self.assertEqual(self.consulta("autoteste.empresa.test")["rcode"], "NXDOMAIN")

    def test_autoteste_somente_leitura_nao_cria_versao(self):
        call_command("autoteste_dns", stdout=__import__("io").StringIO())
        self.assertEqual(DnsVersao.objects.count(), 1)

    def test_teste_de_protocolo_dns_usa_consulta_soa(self):
        from painel.integracao import servicos
        r = servicos.teste_protocolo("127.0.0.1", self.a.dns.porta, "dns")
        self.assertTrue(r["ok"], r)
        self.assertIn("NOERROR", r["banner"])
        self.assertFalse(servicos.teste_protocolo("127.0.0.1", 1, "dns", timeout=1)["ok"])


class ClienteDnsTestes(TestCase):
    def test_nomes_de_consulta_invalidos(self):
        for ruim in ("", " ", "a b", "x" * 254, "a..b", "-a.test", "a;b", "a\nb"):
            with self.assertRaises(ErroConsole, msg=ruim):
                dns.normalizar_nome_consulta(ruim)
        self.assertEqual(dns.normalizar_nome_consulta("Site.Empresa.Test."), "site.empresa.test")

    def test_interpreta_nome_comprimido_e_rejeita_laco(self):
        msg = struct.pack("!HHHHHH", 7, 0x8400, 1, 1, 0, 0) + dns._codificar_nome("a.empresa.test") + struct.pack("!HH", 5, 1)
        msg += b"\xc0\x0c" + struct.pack("!HHIH", 5, 1, 60, 2) + b"\xc0\x0c"  # CNAME apontando para o próprio nome
        r = dns.interpretar(msg, 7)
        self.assertEqual(r["respostas"][0]["valor"], "a.empresa.test.")
        laco = struct.pack("!HHHHHH", 7, 0x8400, 1, 0, 0, 0) + b"\xc0\x0c"
        with self.assertRaises(ValueError):
            dns.interpretar(laco, 7)
        with self.assertRaises(ValueError):
            dns.interpretar(msg, 8)  # identificador diferente
        with self.assertRaises(ValueError):
            dns.interpretar(b"\x00\x01", 1)

    def test_servidor_inexistente_vira_erro_do_console(self):
        with self.assertRaises(ErroConsole) as cm:
            dns.consultar("site.empresa.test", "A", "127.0.0.1", 1, "tcp", 1)
        self.assertEqual(cm.exception.codigo, "dns_indisponivel")


class ZonaGeradaTestes(SimpleTestCase):
    """O arquivo de zona que o agente escreve tem de ser aceito pelo BIND de verdade, não só pelo simulador dos outros testes."""

    @staticmethod
    def _zonas():
        falso = types.SimpleNamespace(cfg=types.SimpleNamespace(dns_redes=[ipaddress.ip_network("192.168.100.0/24")]))
        por_zona, erro = ag.ServidorAgente._dns_validar(falso, settings.DNS["semente"])
        assert not erro, erro
        return {z: ag.ServidorAgente._dns_renderizar(z, itens, 2026120501) for z, itens in por_zona.items()}

    def test_zona_gerada_so_usa_comentarios_de_zona(self):
        for zona, texto in self._zonas().items():
            self.assertEqual([l for l in texto.splitlines() if l.lstrip().startswith("#")], [], zona)  # '#' vira registro no BIND
            self.assertTrue(texto.startswith(";"), zona)

    @skipUnless(shutil.which("named-checkzone"), "named-checkzone (bind9-utils) não instalado nesta máquina")
    def test_zona_gerada_passa_no_named_checkzone_real(self):
        for zona, texto in self._zonas().items():
            with tempfile.NamedTemporaryFile("w", suffix=".zona") as f:
                f.write(texto)
                f.flush()
                r = subprocess.run(["named-checkzone", ag.DNS_ZONAS[zona]["nome"], f.name], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
