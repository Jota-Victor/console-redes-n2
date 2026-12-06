"""QoS (serviço exclusivo) do console: agente real + tc de mentira (painel/tests/ambiente_rede.py)."""

import time
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from painel import qos_gestao
from painel.integracao.erros import ErroConsole
from painel.models import EventoAuditoria, QosVersao
from painel.tests.ambiente_rede import AmbienteRede

SENHA = "Senha-Forte-123"


class PoliticasTestes(SimpleTestCase):
    """Regras da política, sem rede nem banco."""

    def test_preset_classes_divide_o_enlace_e_protege_ssh_e_console(self):
        c = qos_gestao._com_protecao(qos_gestao.preset("classes", 20000))
        qos_gestao.validar_config(c)
        por_id = {k["id"]: k for k in c["classes"]}
        self.assertEqual((por_id["prioritaria"]["garantido_kbit"], por_id["padrao"]["garantido_kbit"], por_id["volume"]["garantido_kbit"]),
                         (4000, 10000, 6000))
        self.assertEqual(sum(k["garantido_kbit"] for k in c["classes"]), 20000)
        self.assertEqual(por_id["volume"]["teto_kbit"], 12000)
        protegidos = {(f["proto"], f["porta"]) for f in por_id["prioritaria"]["filtros"] if f.get("protegido")}
        self.assertEqual(protegidos, {("tcp", 22), ("tcp", 8443)})
        self.assertFalse(any(f.get("protegido") for k in c["classes"] if k["id"] != "prioritaria" for f in k["filtros"]))

    def test_protecao_nao_duplica_e_vale_para_qualquer_politica_propria(self):
        c = qos_gestao._com_protecao(qos_gestao._com_protecao(qos_gestao.preset("classes", 20000)))
        topo = next(k for k in c["classes"] if k["prio"] == 0)
        self.assertEqual(sum(1 for f in topo["filtros"] if f.get("porta") in (22, 8443)), 2)
        propria = qos_gestao.preset("classes", 20000)
        propria["classes"][0]["prio"], propria["classes"][2]["prio"] = 3, 0  # outra classe passa a ser a mais favorecida
        c = qos_gestao._com_protecao(propria)
        self.assertTrue(any(f.get("protegido") for f in next(k for k in c["classes"] if k["id"] == "volume")["filtros"]))

    def test_fila_unica_nao_tem_prioridade_nem_filtros(self):
        c = qos_gestao._com_protecao(qos_gestao.preset("fila_unica", 20000))
        qos_gestao.validar_config(c)
        self.assertEqual((len(c["classes"]), c["classes"][0]["filtros"]), (1, []))

    def test_configuracoes_invalidas_sao_recusadas(self):
        base = qos_gestao.preset("classes", 20000)

        def com(**mudancas):
            c = {**base, "classes": [dict(k) for k in base["classes"]]}
            c.update({k: v for k, v in mudancas.items() if k in ("modo", "link_kbit")})
            for i, campos in mudancas.get("classes", {}).items():
                c["classes"][i].update(campos)
            return c
        ruins = [com(link_kbit=100), com(link_kbit="20000"), com(modo="outro"),
                 com(classes={0: {"garantido_kbit": 15000}}),  # soma > enlace
                 com(classes={1: {"garantido_kbit": 30000, "teto_kbit": 30000}}),  # teto acima do enlace
                 com(classes={0: {"garantido_kbit": 5000, "teto_kbit": 100}}),  # garantido > teto
                 com(classes={0: {"prio": 9}}), com(classes={1: {"padrao": False}}), com(classes={0: {"padrao": True}}),
                 com(classes={0: {"id": "padrao"}}), com(classes={0: {"garantido_kbit": True}})]
        for c in ruins:
            with self.assertRaises(ErroConsole, msg=str(c)):
                qos_gestao.validar_config(c)
        with self.assertRaises(ErroConsole):
            qos_gestao.preset("classes", 1999999)
        with self.assertRaises(ErroConsole):
            qos_gestao.preset("inexistente")

    def test_montar_config_aceita_parametros_numericos_somente(self):
        c = qos_gestao.montar_config({"preset": "classes", "link_kbit": "10000", "prioritaria_kbit": "2000", "volume_teto_kbit": "5000"})
        self.assertEqual((c["link_kbit"], c["classes"][0]["garantido_kbit"], c["classes"][2]["teto_kbit"]), (10000, 2000, 5000))
        for ruim in ({"preset": "classes", "link_kbit": "10; rm -rf"}, {"preset": "classes", "prioritaria_kbit": "-5"}, {}):
            with self.assertRaises(ErroConsole):
                qos_gestao.montar_config(ruim)
        self.assertIsNone(qos_gestao.montar_config({"preset": "nenhuma"}))


@override_settings(TAREFAS_EM_SEGUNDO_PLANO=False)
class QosDoConsoleTestes(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = AmbienteRede()

    @classmethod
    def tearDownClass(cls):
        cls.a.parar()
        super().tearDownClass()

    def setUp(self):
        a = self.a
        a.zerar()
        for cfg in (override_settings(AGENTE={"socket": a.sock, "timeout": 3, "timeout_acao": 20}),
                    override_settings(QOS={**settings.QOS, "janela_padrao_s": 2, "prazo_verificacao": 1})):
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

    def pedir(self, acao, entrada=None, **kw):
        t, _ = qos_gestao.solicitar(self.adm, "administrador", acao, entrada, **kw)
        return t

    def entrar(self, usuario):
        c = self.client_class()
        self.assertTrue(c.login(username=usuario, password=SENHA))
        return c

    # --- base, aplicação e confirmação ---------------------------------------------------------------------------
    def test_versao_1_e_o_estado_original_sem_politica(self):
        v = qos_gestao.atual()
        self.assertEqual((v.versao, v.estado, v.config, v.origem), (1, "atual", None, "original"))

    def test_aplicar_com_janela_fica_pendente_e_o_tc_reflete_a_politica(self):
        t = self.pedir("aplicar", {"preset": "classes", "link_kbit": "20000"})
        self.assertEqual(t.estado, "concluida", t.detalhe)
        self.assertEqual(QosVersao.objects.get(versao=2).estado, "pendente")
        self.assertEqual(qos_gestao.atual().versao, 1)  # ainda não vale como confirmada
        tc = self.a.tc()
        self.assertEqual({c["classid"]: c["rate"] for c in tc["classes"]},
                         {"1:1": 20000, "1:10": 4000, "1:20": 10000, "1:30": 6000})
        filtros = [" ".join(f) for f in tc["filtros"]]
        self.assertTrue(any("sport 22" in f and "flowid 1:10" in f for f in filtros))  # SSH protegido
        self.assertTrue(any("sport 8443" in f and "flowid 1:10" in f for f in filtros))  # console protegido
        self.assertTrue(any("sport 5301" in f and "flowid 1:30" in f for f in filtros))  # volume na classe de baixa prioridade
        r = qos_gestao.resumo()
        self.assertEqual(r["pendente"]["versao"], 2)
        self.assertGreater(r["agente"]["pendente"]["restam_s"], 0)
        self.assertTrue(r["agente"]["confere"])

    def test_confirmar_torna_a_versao_atual_e_guarda_a_anterior(self):
        self.pedir("aplicar", {"preset": "classes", "link_kbit": "20000"})
        v = qos_gestao.confirmar(self.adm, "administrador")
        self.assertEqual((v.versao, v.estado), (2, "atual"))
        self.assertEqual(QosVersao.objects.get(versao=1).estado, "anterior")
        time.sleep(2.6)  # passou da janela: confirmada não reverte
        qos_gestao.sincronizar()
        self.assertEqual(self.a.tc()["classes"][1]["rate"], 4000)
        with self.assertRaises(ErroConsole) as cm:
            qos_gestao.confirmar(self.adm, "administrador")
        self.assertEqual(cm.exception.codigo, "nada_pendente")

    def test_sem_confirmacao_o_agente_reverte_sozinho(self):
        self.pedir("aplicar", {"preset": "classes", "link_kbit": "20000"})
        self.assertTrue(self.a.tc()["root"])
        time.sleep(3.2)  # janela de 2 s + folga: o timer do AGENTE reverte, sem o console fazer nada
        self.assertIsNone(self.a.tc()["root"])  # voltou ao estado original: sem política
        r = qos_gestao.resumo()
        self.assertEqual(QosVersao.objects.get(versao=2).estado, "revertida")
        self.assertIn("restaurou a política anterior", QosVersao.objects.get(versao=2).validacao)
        self.assertEqual((r["versao_atual"], r["pendente"]), (1, None))
        self.assertTrue(EventoAuditoria.objects.filter(recurso="qos", acao="reverter", usuario="sistema").exists())

    def test_so_uma_politica_pendente_por_vez(self):
        self.pedir("aplicar", {"preset": "classes", "link_kbit": "20000"})
        with self.assertRaises(ErroConsole) as cm:
            self.pedir("aplicar", {"preset": "fila_unica", "link_kbit": "20000"})
        self.assertEqual(cm.exception.codigo, "pendente")

    def test_aplicar_sem_janela_vale_na_hora_e_repetir_nao_muda_nada(self):
        t = self.pedir("aplicar", {"preset": "fila_unica", "link_kbit": "20000", "sem_janela": "1"})
        self.assertEqual(t.estado, "concluida", t.detalhe)
        self.assertEqual(qos_gestao.atual().versao, 2)
        self.assertEqual(self.a.tc()["classes"][1]["classid"], "1:10")
        with self.assertRaises(ErroConsole) as cm:
            self.pedir("aplicar", {"preset": "fila_unica", "link_kbit": "20000", "sem_janela": "1"})
        self.assertEqual(cm.exception.codigo, "sem_mudanca")

    def test_remover_e_restaurar(self):
        self.pedir("aplicar", {"preset": "classes", "link_kbit": "20000", "sem_janela": "1"})
        with self.assertRaises(ErroConsole):
            self.pedir("restaurar", versao=2)  # já é a atual
        t = self.pedir("remover")
        self.assertEqual(t.estado, "concluida", t.detalhe)
        self.assertIsNone(self.a.tc()["root"])
        t = self.pedir("restaurar", versao=2)  # volta a política de classes (com a janela de confirmação)
        self.assertEqual(t.estado, "concluida", t.detalhe)
        self.assertEqual(qos_gestao.pendente().restaura_versao, 2)
        qos_gestao.confirmar(self.adm, "administrador")
        self.assertEqual((qos_gestao.atual().versao, qos_gestao.atual().origem), (4, "restauracao"))
        self.assertEqual(self.a.tc()["classes"][1]["rate"], 4000)
        with self.assertRaises(ErroConsole) as cm:
            self.pedir("restaurar", versao=99)
        self.assertEqual(cm.exception.codigo, "versao_invalida")

    # --- falhas ----------------------------------------------------------------------------------------------------------
    def test_tc_recusa_a_regra_e_o_que_estava_em_vigor_volta(self):
        self.pedir("aplicar", {"preset": "fila_unica", "link_kbit": "20000", "sem_janela": "1"})
        self.a.marcar("falha-tc")
        t = self.pedir("aplicar", {"preset": "classes", "link_kbit": "20000", "sem_janela": "1"})
        self.a.desmarcar("falha-tc")
        self.assertEqual(t.estado, "falha")
        self.assertEqual(QosVersao.objects.get(versao=3).estado, "recusada")
        self.assertEqual(qos_gestao.atual().versao, 2)
        self.assertEqual([c["classid"] for c in self.a.tc()["classes"]], ["1:1", "1:10"])  # a fila única continua instalada

    def test_verificacao_que_falha_reinstala_a_politica_anterior(self):
        with mock.patch.object(qos_gestao, "_verificar_tc", return_value="a classe prioritaria no tc difere da política"):
            t = self.pedir("aplicar", {"preset": "classes", "link_kbit": "20000", "sem_janela": "1"})
        self.assertEqual(t.estado, "falha")
        v = QosVersao.objects.get(versao=2)
        self.assertEqual(v.estado, "revertida")
        self.assertIn("reinstalada automaticamente", v.validacao)
        self.assertIsNone(self.a.tc()["root"])
        self.assertEqual(qos_gestao.atual().versao, 1)

    def test_politica_invalida_nao_chega_ao_agente(self):
        for entrada in ({"preset": "classes", "link_kbit": "50"}, {"preset": "x"}, {"preset": "classes", "prioritaria_kbit": "19000"}):
            with self.assertRaises(ErroConsole):
                self.pedir("aplicar", entrada)
        self.assertEqual(QosVersao.objects.count(), 1)
        self.assertIsNone(self.a.tc())

    def test_idempotencia(self):
        e = {"preset": "classes", "link_kbit": "20000"}
        t1, c1 = qos_gestao.solicitar(self.adm, "administrador", "aplicar", e, idem="qos-idem-01")
        t2, c2 = qos_gestao.solicitar(self.adm, "administrador", "aplicar", e, idem="qos-idem-01")
        self.assertEqual((c1, c2, t1.id), (True, False, t2.id))
        self.assertEqual(QosVersao.objects.count(), 2)

    def test_resumo_detecta_tc_alterado_por_fora(self):
        self.pedir("aplicar", {"preset": "fila_unica", "link_kbit": "20000", "sem_janela": "1"})
        self.assertTrue(qos_gestao.resumo()["agente"]["confere"])
        self.a.pedir(op="qos_aplicar", id="porfora1", config=None, janela_s=0)  # alguém removeu a política sem o console
        self.assertFalse(qos_gestao.resumo()["agente"]["confere"])

    # --- API ---------------------------------------------------------------------------------------------------------------------
    def test_api_somente_administrador_altera(self):
        self.assertEqual(self.client.get("/api/qos/").status_code, 401)
        for u in ("lei1", "op1"):
            c = self.entrar(u)
            self.assertEqual(c.get("/api/qos/").status_code, 200)
            for caminho in ("/api/qos/aplicar/", "/api/qos/remover/", "/api/qos/restaurar/", "/api/qos/confirmar/"):
                self.assertEqual(c.post(caminho, {"preset": "classes", "versao": "1"}).status_code, 403, (u, caminho))
        self.assertEqual(QosVersao.objects.filter(versao__gt=1).count(), 0)
        self.assertTrue(EventoAuditoria.objects.filter(usuario="op1", recurso="qos", resultado="negado").exists())

    def test_administrador_aplica_confirma_e_ve_na_auditoria(self):
        c = self.entrar("adm")
        r = c.post("/api/qos/aplicar/", {"preset": "classes", "link_kbit": "20000", "idem": "api-qos-01"})
        self.assertEqual(r.status_code, 202, r.content)
        self.assertEqual(c.get(f"/api/tarefas/{r.json()['id']}/").json()["estado"], "concluida")
        r = c.post("/api/qos/confirmar/", {})
        self.assertEqual((r.status_code, r.json()["estado"]), (200, "atual"))
        r = c.post("/api/qos/confirmar/", {})
        self.assertEqual((r.status_code, r.json()["erro"]), (409, "nada_pendente"))
        r = c.post("/api/qos/aplicar/", {"preset": "classes", "link_kbit": "5"})
        self.assertEqual(r.status_code, 400)
        e = EventoAuditoria.objects.filter(recurso="qos", resultado="sucesso", acao="aplicar", diferenca__isnull=False).first()
        self.assertIsNotNone(e)
        self.assertIn("classes", str(e.diferenca))
