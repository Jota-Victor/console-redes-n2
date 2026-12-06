"""DHCP do console: agente real + Kea/systemctl/ip/ss de mentira (painel/tests/ambiente_rede.py)."""

import json
import pwd
import time
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings

from agente import console_agente as ag
from painel import dhcp_gestao, operacao_servicos
from painel.integracao import agente, servicos
from painel.integracao.erros import ErroConsole
from painel.models import DhcpVersao, EventoAuditoria, Tarefa
from painel.tests.ambiente_rede import AmbienteRede

SENHA = "Senha-Forte-123"
MAC_UBUNTU = "08:00:27:aa:bb:cc"


@override_settings(TAREFAS_EM_SEGUNDO_PLANO=False)
class DhcpDoConsoleTestes(TestCase):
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
                    override_settings(DHCP={**settings.DHCP, "prazo_verificacao": 1})):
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
        call_command("dhcp_inicializar", "--ubuntu-mac", MAC_UBUNTU, verbosity=0)

    def pedir(self, acao, entrada=None, **kw):
        t, _ = dhcp_gestao.solicitar(self.adm, "administrador", acao, entrada, **kw)
        return t

    def reserva(self, mac):
        return next((r for r in dhcp_gestao.atual().config["reservas"] if r["mac"] == mac), None)

    def kea(self):
        return json.loads(self.a.ler("etc/kea/kea-dhcp4.conf"))

    def entrar(self, usuario):
        c = self.client_class()
        self.assertTrue(c.login(username=usuario, password=SENHA))
        return c

    # --- inicialização e arquivo gerado ------------------------------------------------------------------
    def test_inicializar_gera_v1_com_a_reserva_do_ubuntu_e_o_kea_a_usa(self):
        v = dhcp_gestao.atual()
        self.assertEqual((v.versao, v.estado, v.origem), (1, "atual", "original"))
        self.assertEqual(v.config["reservas"][0]["ip"], "192.168.100.20")
        k = self.kea()["Dhcp4"]
        self.assertEqual(k["interfaces-config"]["interfaces"], ["enp0s8"])  # só a interface da rede interna, nunca a NAT
        sub = k["subnet4"][0]
        self.assertEqual(sub["pools"][0]["pool"], "192.168.100.100 - 192.168.100.150")
        self.assertEqual(sub["reservations"][0]["hw-address"], MAC_UBUNTU)
        opcoes = {o["name"]: o["data"] for o in sub["option-data"]}
        self.assertNotIn("routers", opcoes)  # o Debian não é anunciado como gateway
        self.assertEqual(opcoes["domain-name-servers"], "192.168.100.10")
        self.assertEqual(EventoAuditoria.objects.get(recurso="dhcp", acao="inicializar").resultado, "sucesso")
        self.assertIsNone(dhcp_gestao.inicializar())  # repetir não cria outra versão

    def test_primeira_aplicacao_recusada_nao_impede_nova_tentativa(self):
        DhcpVersao.objects.update(estado="recusada")  # como se o kea-dhcp4 -t tivesse recusado a configuração inicial
        self.assertFalse(dhcp_gestao.inicializado())
        nova = dhcp_gestao.inicializar(mac_cliente=MAC_UBUNTU)
        self.assertEqual((nova.versao, nova.estado), (2, "atual"))
        self.assertEqual(DhcpVersao.objects.get(versao=1).estado, "recusada")
        self.assertIsNone(dhcp_gestao.inicializar())

    def test_teste_de_sintaxe_do_kea_roda_como_o_usuario_do_servico_se_o_agente_e_root(self):
        """Debian 13: o AppArmor do kea-dhcp4 nega dac_override, então root não abre /etc/kea (dono _kea, 0750)."""
        srv = self.a.servidor
        pw = pwd.struct_passwd(("_kea", "x", 1234, 1235, "", "/nonexistent", "/usr/sbin/nologin"))
        with mock.patch.object(ag.os, "geteuid", return_value=0), mock.patch.object(ag.pwd, "getpwnam", return_value=pw), \
                mock.patch.object(ag.subprocess, "run") as run:
            srv._executar(("kea-dhcp4", ["-t", "/etc/kea/x.conf"]), usuario="_kea")
        kw = run.call_args.kwargs
        self.assertEqual((kw["user"], kw["group"], kw["extra_groups"]), (1234, 1235, []))
        with mock.patch.object(ag.os, "geteuid", return_value=1000), mock.patch.object(ag.subprocess, "run") as run:
            srv._executar(("kea-dhcp4", ["-t", "/etc/kea/x.conf"]), usuario="_kea")  # sem ser root não há como trocar
        self.assertNotIn("user", run.call_args.kwargs)

    def test_original_do_kea_e_preservado_para_reversao(self):
        import os
        copia = os.path.join(self.a.servidor.cfg.backups, "dhcp", "v1", "kea-dhcp4.conf.bak")
        self.assertEqual(open(copia).read(), '{"Dhcp4": {"original": true}}\n')  # o arquivo de antes do projeto não se perde

    # --- reservas ----------------------------------------------------------------------------------------------
    def test_criar_alterar_remover_reserva_gera_versoes_e_atualiza_o_servidor(self):
        t = self.pedir("criar_reserva", {"mac": "08-00-27-AA-BB-01", "ip": "192.168.100.60", "hostname": "Cliente2"})
        self.assertEqual(t.estado, "concluida", t.detalhe)
        r = self.reserva("08:00:27:aa:bb:01")
        self.assertEqual((r["ip"], r["hostname"]), ("192.168.100.60", "cliente2"))
        self.assertEqual(dhcp_gestao.atual().versao, 2)
        self.assertEqual(len(self.kea()["Dhcp4"]["subnet4"][0]["reservations"]), 2)
        t = self.pedir("alterar_reserva", {"mac": "08:00:27:aa:bb:01", "ip": "192.168.100.61", "hostname": "cliente2"}, id_=r["id"])
        self.assertEqual(t.estado, "concluida")
        self.assertEqual(self.reserva("08:00:27:aa:bb:01")["ip"], "192.168.100.61")
        t = self.pedir("remover_reserva", id_=r["id"])
        self.assertEqual(t.estado, "concluida")
        self.assertIsNone(self.reserva("08:00:27:aa:bb:01"))
        self.assertEqual([v.versao for v in DhcpVersao.objects.filter(estado="atual")], [4])
        e = EventoAuditoria.objects.filter(recurso="dhcp", resultado="sucesso").exclude(acao="inicializar").first()
        self.assertTrue(e.diferenca)

    def test_entradas_invalidas_sao_recusadas_antes_de_tocar_no_servidor(self):
        antes = self.a.ler("etc/kea/kea-dhcp4.conf")
        casos = [({"mac": "zz", "ip": "192.168.100.60"}, "entrada_invalida"),
                 ({"mac": "01:00:5e:00:00:01", "ip": "192.168.100.60"}, "entrada_invalida"),  # MAC multicast
                 ({"mac": "08:00:27:aa:bb:02", "ip": "999.1.1.1"}, "entrada_invalida"),
                 ({"mac": "08:00:27:aa:bb:02", "ip": "10.0.0.5"}, "entrada_invalida"),  # fora da sub-rede
                 ({"mac": "08:00:27:aa:bb:02", "ip": "192.168.100.20"}, "duplicado"),  # IP já reservado
                 ({"mac": MAC_UBUNTU, "ip": "192.168.100.62"}, "duplicado"),  # MAC já reservado
                 ({"mac": "08:00:27:aa:bb:02", "ip": "192.168.100.120"}, "conflito"),  # dentro da faixa dinâmica
                 ({"mac": "08:00:27:aa:bb:02", "ip": "192.168.100.10"}, "conflito"),  # IP fixo do servidor
                 ({"mac": "08:00:27:aa:bb:02", "ip": "192.168.100.63", "hostname": "x y"}, "entrada_invalida")]
        for entrada, codigo in casos:
            with self.assertRaises(ErroConsole, msg=str(entrada)) as cm:
                self.pedir("criar_reserva", entrada)
            self.assertEqual(cm.exception.codigo, codigo, entrada)
        self.assertEqual(DhcpVersao.objects.count(), 1)
        self.assertEqual(self.a.ler("etc/kea/kea-dhcp4.conf"), antes)

    def test_limite_de_reservas(self):
        with override_settings(DHCP={**settings.DHCP, "max_reservas": 1, "prazo_verificacao": 1}):
            with self.assertRaises(ErroConsole) as cm:
                self.pedir("criar_reserva", {"mac": "08:00:27:aa:bb:03", "ip": "192.168.100.64"})
            self.assertEqual(cm.exception.codigo, "limite")

    # --- concessões ----------------------------------------------------------------------------------------------
    def test_ip_emprestado_a_outro_mac_nao_pode_ser_reservado(self):
        self.a.concessao("192.168.100.64", "08:00:27:11:22:33", "outro")
        with self.assertRaises(ErroConsole) as cm:
            self.pedir("criar_reserva", {"mac": "08:00:27:aa:bb:04", "ip": "192.168.100.64"})
        self.assertEqual(cm.exception.codigo, "conflito_concessao")
        # concessão vencida não bloqueia
        self.a.concessao("192.168.100.65", "08:00:27:11:22:34", "velho", expira=int(time.time()) - 10)
        self.assertEqual(self.pedir("criar_reserva", {"mac": "08:00:27:aa:bb:05", "ip": "192.168.100.65"}).estado, "concluida")

    def test_concessoes_sao_rotuladas_e_remover_reserva_nao_revoga_a_concessao(self):
        self.a.concessao("192.168.100.20", MAC_UBUNTU, "cliente")
        self.a.concessao("192.168.100.101", "08:00:27:99:99:99", "visita")
        self.a.concessao("192.168.100.102", "08:00:27:98:98:98", "antigo", expira=int(time.time()) - 5)
        itens = {i["ip"]: i for i in dhcp_gestao.listar_concessoes(dhcp_gestao.atual().config)["itens"]}
        self.assertEqual(itens["192.168.100.20"]["tipo"], "reserva")
        self.assertEqual(itens["192.168.100.101"]["tipo"], "dinâmica")
        self.assertTrue(itens["192.168.100.101"]["ativa"] and not itens["192.168.100.102"]["ativa"])
        self.assertGreater(itens["192.168.100.101"]["restam_s"], 3000)
        r = self.reserva(MAC_UBUNTU)
        self.assertEqual(self.pedir("remover_reserva", id_=r["id"]).estado, "concluida")
        depois = {i["ip"]: i for i in dhcp_gestao.listar_concessoes(dhcp_gestao.atual().config)["itens"]}
        self.assertTrue(depois["192.168.100.20"]["ativa"])  # o cliente segue com o endereço até vencer
        self.assertEqual(depois["192.168.100.20"]["tipo"], "dinâmica")
        self.assertEqual(dhcp_gestao.ip_por_mac(MAC_UBUNTU), "192.168.100.20")
        self.assertIsNone(dhcp_gestao.ip_por_mac("08:00:27:98:98:98"))

    def test_ultima_linha_de_cada_endereco_vale_na_renovacao(self):
        self.a.concessao("192.168.100.103", "08:00:27:77:77:77", "x", validade=100)
        antes = dhcp_gestao.listar_concessoes()["itens"][0]
        self.a.concessao("192.168.100.103", "08:00:27:77:77:77", "x", validade=3600)  # renovação: nova linha
        itens = [i for i in dhcp_gestao.listar_concessoes()["itens"] if i["ip"] == "192.168.100.103"]
        self.assertEqual(len(itens), 1)
        self.assertGreater(itens[0]["expira"], antes["expira"])

    # --- parâmetros ----------------------------------------------------------------------------------------------------
    def test_parametros_da_faixa(self):
        t = self.pedir("parametros", {"pool_inicio": "192.168.100.110", "pool_fim": "192.168.100.140", "validade_s": "7200",
                                      "dns": "192.168.100.10", "dominio": "empresa.test"})
        self.assertEqual(t.estado, "concluida", t.detalhe)
        sub = self.kea()["Dhcp4"]["subnet4"][0]
        self.assertEqual(sub["pools"][0]["pool"], "192.168.100.110 - 192.168.100.140")
        self.assertEqual(self.kea()["Dhcp4"]["valid-lifetime"], 7200)
        for entrada in ({"pool_inicio": "192.168.100.140", "pool_fim": "192.168.100.110"},  # invertida
                        {"pool_inicio": "192.168.100.5", "pool_fim": "192.168.100.30"},  # contém o .10 e o .20 reservado
                        {"pool_inicio": "192.168.101.5", "pool_fim": "192.168.101.30"}):  # fora da rede
            base = {"validade_s": "3600", "dns": "192.168.100.10", "dominio": "empresa.test"}
            with self.assertRaises(ErroConsole):
                self.pedir("parametros", {**base, **entrada})

    # --- falhas e reversão ------------------------------------------------------------------------------------------------
    def test_kea_recusa_o_arquivo_e_a_versao_em_vigor_continua(self):
        self.a.marcar("invalido-kea")
        t = self.pedir("criar_reserva", {"mac": "08:00:27:aa:bb:06", "ip": "192.168.100.66"})
        self.a.desmarcar("invalido-kea")
        self.assertEqual(t.estado, "falha")
        self.assertIn("pool inválido", t.detalhe)
        self.assertEqual(DhcpVersao.objects.get(versao=2).estado, "recusada")
        self.assertEqual(dhcp_gestao.atual().versao, 1)
        self.assertEqual(len(self.kea()["Dhcp4"]["subnet4"][0]["reservations"]), 1)
        self.assertTrue(EventoAuditoria.objects.filter(recurso="dhcp", resultado="falha").exists())

    def test_servico_que_nao_sobe_recusa_a_versao_e_o_agente_restaura_o_arquivo_anterior(self):
        self.a.marcar("falha-restart")
        t = self.pedir("criar_reserva", {"mac": "08:00:27:aa:bb:07", "ip": "192.168.100.67"})
        self.a.desmarcar("falha-restart")
        self.assertEqual(t.estado, "falha")
        self.assertEqual(DhcpVersao.objects.get(versao=2).estado, "recusada")
        self.assertEqual(len(self.kea()["Dhcp4"]["subnet4"][0]["reservations"]), 1)  # arquivo de volta à v1
        self.assertEqual(dhcp_gestao.atual().versao, 1)

    def test_verificacao_que_falha_depois_do_agente_reaplica_a_versao_anterior(self):
        from unittest import mock
        with mock.patch.object(dhcp_gestao, "_verificar", side_effect=["o serviço está 'inactive'"]):
            t = self.pedir("criar_reserva", {"mac": "08:00:27:aa:bb:07", "ip": "192.168.100.67"})
        self.assertEqual(t.estado, "falha")
        v = DhcpVersao.objects.get(versao=2)
        self.assertEqual(v.estado, "revertida")
        self.assertIn("reaplicada automaticamente", v.validacao)
        self.assertEqual(len(self.kea()["Dhcp4"]["subnet4"][0]["reservations"]), 1)
        self.assertEqual(dhcp_gestao.atual().versao, 1)

    def test_restaurar_cria_nova_versao_e_recusa_a_versao_em_vigor(self):
        self.pedir("criar_reserva", {"mac": "08:00:27:aa:bb:08", "ip": "192.168.100.68"})
        with self.assertRaises(ErroConsole) as cm:
            self.pedir("restaurar", versao=2)
        self.assertEqual(cm.exception.codigo, "sem_mudanca")
        t = self.pedir("restaurar", versao=1)
        self.assertEqual(t.estado, "concluida", t.detalhe)
        atual = dhcp_gestao.atual()
        self.assertEqual((atual.versao, atual.origem, atual.restaura_versao), (3, "restauracao", 1))
        self.assertIsNone(self.reserva("08:00:27:aa:bb:08"))
        with self.assertRaises(ErroConsole) as cm:
            self.pedir("restaurar", versao=99)
        self.assertEqual(cm.exception.codigo, "versao_invalida")

    def test_idempotencia_nao_duplica_a_alteracao(self):
        e = {"mac": "08:00:27:aa:bb:09", "ip": "192.168.100.69"}
        t1, c1 = dhcp_gestao.solicitar(self.adm, "administrador", "criar_reserva", e, idem="idem-0001")
        t2, c2 = dhcp_gestao.solicitar(self.adm, "administrador", "criar_reserva", e, idem="idem-0001")
        self.assertEqual((c1, c2, t1.id), (True, False, t2.id))
        self.assertEqual(DhcpVersao.objects.count(), 2)

    # --- resumo e verificação de estado -------------------------------------------------------------------------------
    def test_resumo_mostra_que_o_arquivo_confere_e_detecta_divergencia(self):
        r = dhcp_gestao.resumo()
        self.assertTrue(r["agente"]["confere"] and r["agente"]["ativo"] and r["agente"]["escutando_udp67"])
        self.assertEqual(r["agente"]["interface"], "enp0s8")
        self.a.escrever("etc/kea/kea-dhcp4.conf", '{"Dhcp4": {"editado": "na mao"}}')
        self.assertFalse(dhcp_gestao.resumo()["agente"]["confere"])

    def test_teste_de_protocolo_dhcp(self):
        self.assertTrue(servicos.teste_protocolo("x", 67, "dhcp")["ok"])
        self.a.marcar("sem-escuta")
        r = servicos.teste_protocolo("x", 67, "dhcp")
        self.a.desmarcar("sem-escuta")
        self.assertFalse(r["ok"])
        self.assertIn("sem socket", r["banner"])

    def test_agente_fora_do_ar_nao_derruba_o_resumo(self):
        with override_settings(AGENTE={"socket": "/tmp/nao-existe.sock", "timeout": 1, "timeout_acao": 1}):
            r = dhcp_gestao.resumo()
            self.assertEqual(r["agente"]["erro"], "agente_indisponivel")
            self.assertEqual(r["concessoes"]["itens"], [])

    def test_reconciliar_tarefa_de_resultado_desconhecido(self):
        from painel import tarefas
        t, _ = tarefas.criar("adm", "dhcp.alterar", "servico:dhcp", "x", {"acao": "criar_reserva", "perfil": "administrador"}, exclusivo=True)
        tarefas.iniciar(t)
        tarefas.encerrar(t, "resultado_desconhecido", "perda de contato")
        v = DhcpVersao.objects.create(versao=2, config={**dhcp_gestao.atual().config}, estado="incerta", autor="adm", tarefa_id=t.id,
                                      backup_id="v2-t1")
        r = operacao_servicos.reconciliar(Tarefa.objects.get(pk=t.pk))
        self.assertEqual(r.estado, "concluida")  # o arquivo em uso é igual ao pretendido
        v.refresh_from_db()
        self.assertEqual(v.estado, "atual")

    # --- API e autorização -----------------------------------------------------------------------------------------------------
    def test_api_exige_login_e_leitor_nao_altera(self):
        self.assertEqual(self.client.get("/api/dhcp/").status_code, 401)
        c = self.entrar("lei1")
        self.assertEqual(c.get("/api/dhcp/").status_code, 200)
        rid = self.reserva(MAC_UBUNTU)["id"]
        for caminho in ("/api/dhcp/reservas/", f"/api/dhcp/reservas/{rid}/", f"/api/dhcp/reservas/{rid}/remover/",
                        "/api/dhcp/parametros/", "/api/dhcp/restaurar/"):
            self.assertEqual(c.post(caminho, {"mac": "08:00:27:aa:bb:0a", "ip": "192.168.100.70", "versao": "1"}).status_code, 403, caminho)
        self.assertEqual(DhcpVersao.objects.count(), 1)
        self.assertTrue(EventoAuditoria.objects.filter(usuario="lei1", recurso="dhcp", resultado="negado").exists())

    def test_operador_cria_reserva_pela_api_e_recebe_409_no_conflito(self):
        c = self.entrar("op1")
        r = c.post("/api/dhcp/reservas/", {"mac": "08:00:27:aa:bb:0b", "ip": "192.168.100.71", "idem": "api-0001"})
        self.assertEqual(r.status_code, 202, r.content)
        self.assertEqual(c.get(f"/api/tarefas/{r.json()['id']}/").json()["estado"], "concluida")
        r = c.post("/api/dhcp/reservas/", {"mac": "08:00:27:aa:bb:0c", "ip": "192.168.100.71"})
        self.assertEqual((r.status_code, r.json()["erro"]), (409, "duplicado"))
        self.a.concessao("192.168.100.72", "08:00:27:11:22:44")
        r = c.post("/api/dhcp/reservas/", {"mac": "08:00:27:aa:bb:0d", "ip": "192.168.100.72"})
        self.assertEqual((r.status_code, r.json()["erro"]), (409, "conflito_concessao"))
        r = c.post("/api/dhcp/reservas/", {"mac": "xx", "ip": "192.168.100.73"})
        self.assertEqual(r.status_code, 400)

    def test_paginas_html_renderizam(self):
        c = self.entrar("op1")
        for caminho in ("/dhcp/", "/qos/", "/laboratorio/", "/dns/"):
            r = c.get(caminho)
            self.assertEqual(r.status_code, 200, caminho)
            self.assertContains(r, "Menu principal")
