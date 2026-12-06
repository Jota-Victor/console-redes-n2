"""Testes do agente de controle e da operação de serviços (com systemctl de mentira)."""

import json
import os
import socket
import stat
import tempfile
import threading
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings

from agente import console_agente as ag
from painel import operacao_servicos, tarefas
from painel.auditoria import EventoAuditoria
from painel.integracao import agente
from painel.integracao.erros import ErroConsole, ResultadoDesconhecido
from painel.models import Tarefa

SENHA = "Senha-Forte-123"
ESPERA_REAL = time.sleep  # os testes trocam time.sleep nos módulos; este guarda o original
FAKE = """#!/bin/bash
# systemctl de mentira: o estado de cada unidade fica em $FAKE_DIR/<unidade>
d="@@DIR@@"
case "$1" in
  show) u="$2"; [ -e "$d/ausente-$u" ] && { echo "LoadState=not-found"; exit 0; }
        e=$(cat "$d/$u" 2>/dev/null || echo active)
        echo "LoadState=loaded"; echo "ActiveState=$e"; echo "SubState=$e" ;;
  start|restart) [ -e "$d/lento" ] && sleep 3
        [ -e "$d/falha" ] && { echo "Job failed" >&2; exit 1; }
        [ -e "$d/ignora" ] || echo active > "$d/$2" ;;
  stop) [ -e "$d/lento" ] && sleep 3
        [ -e "$d/ignora" ] || echo inactive > "$d/$2" ;;
esac
"""


class AgenteFalso:
    """Sobe o agente de verdade num socket temporário, com um systemctl de mentira."""

    def __init__(self, timeout_acao=5):
        self.dir = tempfile.mkdtemp(prefix="agente-")
        self.sock = os.path.join(self.dir, "agente.sock")
        fake = os.path.join(self.dir, "systemctl")
        with open(fake, "w") as f:
            f.write(FAKE.replace("@@DIR@@", self.dir))  # o agente roda o systemctl com ambiente limpo
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        cfg = ag.Configuracao()
        cfg.socket, cfg.systemctl, cfg.timeout_acao = self.sock, fake, timeout_acao
        self.servidor = ag.ServidorAgente(cfg, {os.getuid()})
        self.thread = threading.Thread(target=self.servidor.serve_forever, daemon=True)
        self.thread.start()

    def marcar(self, nome):
        open(os.path.join(self.dir, nome), "w").close()

    def desmarcar(self, nome):
        try:
            os.unlink(os.path.join(self.dir, nome))
        except FileNotFoundError:
            pass

    def estado(self, unidade):
        try:
            return open(os.path.join(self.dir, unidade)).read().strip()
        except FileNotFoundError:
            return "active"

    def parar(self):
        self.servidor.shutdown()
        self.servidor.server_close()


def bruto(sock, texto):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(sock)
    try:
        s.sendall(texto)
    except (BrokenPipeError, ConnectionResetError):
        pass  # o agente recusou a origem e fechou sem ler o pedido; a resposta já está na fila de leitura
    try:
        dados = s.recv(65536)
    except ConnectionResetError:
        dados = b""
    s.close()
    return json.loads(dados) if dados else None


class ProtocoloDoAgenteTestes(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = AgenteFalso()

    @classmethod
    def tearDownClass(cls):
        cls.a.parar()
        super().tearDownClass()

    def setUp(self):
        for n in ("lento", "falha", "ignora"):
            self.a.desmarcar(n)

    def test_ping_e_status(self):
        self.assertTrue(bruto(self.a.sock, b'{"op":"ping"}\n')["ok"])
        r = bruto(self.a.sock, b'{"op":"status","servico":"apache"}\n')
        self.assertEqual((r["ok"], r["dados"]["unidade"], r["dados"]["estado"]), (True, "apache2.service", "active"))

    def test_acoes_mudam_o_estado(self):
        bruto(self.a.sock, b'{"op":"stop","servico":"vsftpd"}\n')
        self.assertEqual(self.a.estado("vsftpd.service"), "inactive")
        bruto(self.a.sock, b'{"op":"start","servico":"vsftpd"}\n')
        self.assertEqual(self.a.estado("vsftpd.service"), "active")

    def test_so_aceita_operacoes_e_servicos_da_lista(self):
        for pedido in (b'{"op":"disable","servico":"apache"}\n', b'{"op":"stop","servico":"console"}\n',
                       b'{"op":"stop","servico":"apache2.service"}\n', b'{"op":"stop","servico":"x; rm -rf /"}\n',
                       b'{"op":"stop","servico":["apache"]}\n', b'{"op":"stop"}\n'):
            r = bruto(self.a.sock, pedido)
            self.assertFalse(r["ok"], pedido)
            self.assertIn(r["erro"], ("operacao_invalida", "servico_invalido"))
        self.assertEqual(self.a.estado("apache2.service"), "active")  # nada foi parado

    def test_pedido_invalido_ou_grande(self):
        self.assertEqual(bruto(self.a.sock, b"isto nao e json\n")["erro"], "pedido_invalido")
        self.assertEqual(bruto(self.a.sock, b"[1,2]\n")["erro"], "pedido_invalido")
        self.assertEqual(bruto(self.a.sock, b"x" * 70000 + b"\n")["erro"], "pedido_grande")

    def test_unidade_ausente_e_falha_do_systemctl(self):
        self.a.marcar("ausente-dovecot.service")
        self.assertEqual(bruto(self.a.sock, b'{"op":"status","servico":"dovecot"}\n')["erro"], "unidade_ausente")
        self.a.marcar("falha")
        self.assertEqual(bruto(self.a.sock, b'{"op":"start","servico":"apache"}\n')["erro"], "falhou")

    def test_origem_nao_autorizada_e_recusada(self):
        outro = AgenteFalso()
        outro.servidor.uids_permitidos = {os.getuid() + 1}  # ninguém, inclusive este processo
        try:
            self.assertEqual(bruto(outro.sock, b'{"op":"ping"}\n')["erro"], "nao_autorizado")
        finally:
            outro.parar()

    def test_timeout_do_systemd(self):
        lento = AgenteFalso(timeout_acao=1)
        lento.marcar("lento")
        try:
            self.assertEqual(bruto(lento.sock, b'{"op":"restart","servico":"apache"}\n')["erro"], "timeout")
        finally:
            lento.parar()


@override_settings(TAREFAS_EM_SEGUNDO_PLANO=False)
class OperacaoDeServicosTestes(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = AgenteFalso()

    @classmethod
    def tearDownClass(cls):
        cls.a.parar()
        super().tearDownClass()

    def setUp(self):
        for n in ("lento", "falha", "ignora"):
            self.a.desmarcar(n)
        for u in ("apache2.service", "vsftpd.service", "ssh.service"):
            self.a.desmarcar(u)
        self.cfg = override_settings(AGENTE={"socket": self.a.sock, "timeout": 2, "timeout_acao": 4})
        self.cfg.enable()
        self.addCleanup(self.cfg.disable)
        for patch in (mock.patch("painel.operacao_servicos.PRAZO_ESTADO_S", 1),
                      mock.patch("painel.operacao_servicos.PRAZO_PORTA_S", 0),
                      mock.patch("painel.operacao_servicos.time.sleep")):
            patch.start()
            self.addCleanup(patch.stop)
        call_command("criar_perfis")  # grupos com as permissões reais (operar_servico etc.)
        User = get_user_model()
        self.adm = User.objects.create_superuser("adm", password=SENHA)
        self.adm.groups.add(Group.objects.get_or_create(name="administrador")[0])
        self.op = User.objects.create_user("op1", password=SENHA)
        self.op.groups.add(Group.objects.get_or_create(name="operador")[0])
        self.lei = User.objects.create_user("lei1", password=SENHA)
        self.lei.groups.add(Group.objects.get_or_create(name="leitor")[0])

    def porta(self, ok):
        return mock.patch("painel.operacao_servicos.servicos.teste_protocolo",
                          return_value={"ok": ok, "ms": 2, "banner": "x"})

    # --- fluxo feliz, com verificação -----------------------------------------------------
    def test_parar_e_iniciar_verificam_estado_e_porta(self):
        with self.porta(False):
            t, _ = operacao_servicos.solicitar(self.adm, "administrador", "vsftpd", "parar")
        self.assertEqual(t.estado, "concluida", t.detalhe)
        self.assertEqual((t.resultado["antes"], t.resultado["depois"], t.resultado["porta"]), ("active", "inactive", False))
        with self.porta(True):
            t, _ = operacao_servicos.solicitar(self.adm, "administrador", "vsftpd", "iniciar")
        self.assertEqual((t.estado, t.resultado["depois"]), ("concluida", "active"))

    def test_estado_real_diferente_do_esperado_e_falha(self):
        self.a.marcar("ignora")  # o agente "executa", mas o serviço não muda
        with self.porta(True):
            t, _ = operacao_servicos.solicitar(self.adm, "administrador", "apache", "parar")
        self.assertEqual(t.estado, "falha")
        self.assertIn("esperado 'inactive'", t.detalhe)

    def test_ativo_mas_porta_muda_e_falha_de_saude(self):
        with self.porta(False):
            t, _ = operacao_servicos.solicitar(self.adm, "administrador", "apache", "reiniciar")
        self.assertEqual(t.estado, "falha")
        self.assertIn("não respondeu", t.detalhe)

    def test_falha_do_systemctl_vira_falha_da_tarefa(self):
        self.a.marcar("falha")
        t, _ = operacao_servicos.solicitar(self.adm, "administrador", "apache", "iniciar")
        self.assertEqual(t.estado, "falha")

    # --- agente fora do ar e resultado desconhecido ----------------------------------------
    def test_agente_indisponivel_nada_foi_executado(self):
        with override_settings(AGENTE={"socket": "/tmp/nao-existe.sock", "timeout": 1, "timeout_acao": 1}):
            t, _ = operacao_servicos.solicitar(self.adm, "administrador", "apache", "reiniciar")
            self.assertEqual(t.estado, "falha")
            self.assertIn("nada foi executado", t.detalhe)
            self.assertFalse(agente.ping()["disponivel"])

    def test_timeout_da_acao_vira_resultado_desconhecido_e_reconcilia(self):
        self.a.marcar("lento")  # o systemctl demora mais do que o timeout do cliente (4 s > 3 s de espera)
        with override_settings(AGENTE={"socket": self.a.sock, "timeout": 2, "timeout_acao": 1}):
            t, _ = operacao_servicos.solicitar(self.adm, "administrador", "vsftpd", "parar")
        self.assertEqual(t.estado, "resultado_desconhecido", t.detalhe)
        self.a.desmarcar("lento")
        ESPERA_REAL(3.2)  # a ação, já aceita pelo systemd, termina sozinha: o serviço de fato parou
        operacao_servicos.reconciliar(t)
        t.refresh_from_db()
        self.assertEqual(t.estado, "concluida")
        self.assertIn("reconciliado", t.detalhe)

    def test_reconciliar_com_estado_diferente_vira_falha(self):
        t, _ = tarefas.criar("adm", "servico.parar", "servico:apache", "x",
                             {"servico": "apache", "acao": "parar", "esperado": "inactive", "perfil": "administrador"})
        tarefas.iniciar(t)
        tarefas.encerrar(t, "resultado_desconhecido", "timeout")
        operacao_servicos.reconciliar(t)  # o serviço fake segue 'active'
        self.assertEqual(t.estado, "falha")
        self.assertIn("pode repetir", t.detalhe)

    def test_so_reconcilia_resultado_desconhecido(self):
        t, _ = tarefas.criar("adm", "servico.parar", "servico:apache", "x", {"servico": "apache", "esperado": "inactive"})
        with self.assertRaises(ErroConsole):
            operacao_servicos.reconciliar(t)

    # --- auditoria e concorrência -----------------------------------------------------------
    def test_registra_antes_e_depois_na_auditoria(self):
        with self.porta(False):
            t, _ = operacao_servicos.solicitar(self.adm, "administrador", "vsftpd", "parar")
        e = EventoAuditoria.objects.get(recurso="servico", acao="parar")
        self.assertEqual((e.usuario, e.perfil, e.resultado), ("adm", "administrador", "sucesso"))
        self.assertEqual(e.diferenca, {"estado": {"de": "active", "para": "inactive"}})
        self.assertEqual(e.correlacao, t.correlacao or e.correlacao)

    def test_recurso_ocupado_recusa_segunda_acao(self):
        Tarefa.objects.create(usuario="outro", tipo="servico.reiniciar", recurso="servico:apache",
                              exclusivo=True, estado="em_execucao")
        with self.assertRaises(ErroConsole) as cm:
            operacao_servicos.solicitar(self.adm, "administrador", "apache", "parar")
        self.assertEqual(cm.exception.codigo, "ocupado")

    def test_servico_e_acao_invalidos(self):
        for chave, acao in (("console", "parar"), ("apache", "desligar")):
            with self.assertRaises(ErroConsole):
                operacao_servicos.solicitar(self.adm, "administrador", chave, acao)

    # --- API e permissões ----------------------------------------------------------------------
    def test_api_permissoes_por_perfil(self):
        self.client.login(username="lei1", password=SENHA)
        self.assertEqual(self.client.post("/api/servicos/apache/reiniciar/").status_code, 403)
        self.assertTrue(EventoAuditoria.objects.filter(usuario="lei1", recurso="servico", resultado="negado").exists())
        self.client.logout()
        self.client.login(username="op1", password=SENHA)
        # operador pode operar os serviços comuns, mas não parar nem reiniciar o canal SSH
        self.assertEqual(self.client.post("/api/servicos/ssh/parar/").status_code, 403)
        self.assertEqual(self.client.post("/api/servicos/ssh/reiniciar/").status_code, 403)
        self.assertEqual(self.a.estado("ssh.service"), "active")
        with self.porta(True):
            r = self.client.post("/api/servicos/apache/reiniciar/")
        self.assertEqual(r.status_code, 202, r.content)
        self.assertEqual(r.json()["estado"], "concluida")

    def test_api_administrador_controla_o_ssh(self):
        self.client.login(username="adm", password=SENHA)
        with self.porta(False):
            r = self.client.post("/api/servicos/ssh/parar/")
        self.assertEqual((r.status_code, r.json()["estado"]), (202, "concluida"))
        self.assertEqual(self.a.estado("ssh.service"), "inactive")
        with self.porta(True):
            self.assertEqual(self.client.post("/api/servicos/ssh/iniciar/").json()["estado"], "concluida")

    def test_api_idempotencia_nao_repete_a_acao(self):
        self.client.login(username="adm", password=SENHA)
        with self.porta(True):
            r1 = self.client.post("/api/servicos/apache/reiniciar/", {"idem": "abcdefgh12345678"})
            r2 = self.client.post("/api/servicos/apache/reiniciar/", {"idem": "abcdefgh12345678"})
        self.assertEqual((r1.status_code, r2.status_code), (202, 200))
        self.assertEqual(r1.json()["id"], r2.json()["id"])
        self.assertEqual(Tarefa.objects.filter(tipo="servico.reiniciar").count(), 1)

    def test_api_erros_e_metodo(self):
        self.client.login(username="adm", password=SENHA)
        self.assertEqual(self.client.get("/api/servicos/apache/parar/").status_code, 405)
        self.assertEqual(self.client.post("/api/servicos/console/parar/").status_code, 404)
        self.assertEqual(self.client.post("/api/servicos/apache/desligar/").status_code, 400)
        with override_settings(AGENTE={"socket": "/tmp/nao-existe.sock", "timeout": 1, "timeout_acao": 1}):
            self.assertEqual(self.client.get("/api/agente/").json()["disponivel"], False)
        self.assertTrue(self.client.get("/api/agente/").json()["disponivel"])

    def test_api_reconciliar(self):
        t, _ = tarefas.criar("adm", "servico.iniciar", "servico:apache", "x",
                             {"servico": "apache", "acao": "iniciar", "esperado": "active", "perfil": "administrador"})
        tarefas.iniciar(t)
        tarefas.encerrar(t, "resultado_desconhecido", "timeout")
        self.client.login(username="adm", password=SENHA)
        r = self.client.post(f"/api/tarefas/{t.id}/reconciliar/")
        self.assertEqual((r.status_code, r.json()["estado"]), (200, "concluida"))
        self.assertEqual(self.client.post(f"/api/tarefas/{t.id}/reconciliar/").status_code, 400)  # já final
