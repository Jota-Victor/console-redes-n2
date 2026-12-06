"""Agente: DHCP (Kea) e QoS (tc), com arquivos e comandos de mentira."""

import json
import os
import time

import itertools

from django.test import TestCase

from painel.tests.ambiente_rede import AmbienteRede
CONTADOR = itertools.count(1)
CFG_DHCP = {"subnet": "192.168.100.0/24", "pool": ["192.168.100.100", "192.168.100.150"], "validade_s": 3600,
            "dns": ["192.168.100.10"], "dominio": "empresa.test",
            "reservas": [{"mac": "08:00:27:aa:bb:cc", "ip": "192.168.100.20", "hostname": "cliente"}]}


def qos(modo="classes", **kw):
    if modo == "fila_unica":
        classes = [{"id": "unica", "prio": 0, "garantido_kbit": 20000, "teto_kbit": 20000, "padrao": True, "filtros": []}]
    else:
        classes = [
            {"id": "prio", "prio": 0, "garantido_kbit": 4000, "teto_kbit": 20000, "padrao": False,
             "filtros": [{"proto": "udp", "lado": "origem", "porta": 5303}, {"proto": "icmp"}]},
            {"id": "padrao", "prio": 1, "garantido_kbit": 10000, "teto_kbit": 20000, "padrao": True, "filtros": []},
            {"id": "volume", "prio": 2, "garantido_kbit": 6000, "teto_kbit": 12000, "padrao": False,
             "filtros": [{"proto": "tcp", "lado": "origem", "porta": 5301}]}]
    return {"modo": modo, "link_kbit": 20000, "classes": classes, **kw}


class AgenteRedeBase(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = AmbienteRede()

    @classmethod
    def tearDownClass(cls):
        cls.a.parar()
        super().tearDownClass()

    def setUp(self):
        self.a.zerar()

    def novo_id(self, nome="x"):
        return f"{nome}-{next(CONTADOR)}"


class DhcpAgenteTestes(AgenteRedeBase):
    def aplicar(self, config=None, **kw):
        return self.a.pedir(op="dhcp_aplicar", id=self.novo_id("d"), config=CFG_DHCP if config is None else config, **kw)

    def test_aplica_gera_json_do_kea_com_interface_interna_e_sem_gateway(self):
        r = self.aplicar()
        self.assertTrue(r["ok"], r)
        conf = json.loads(self.a.ler("etc/kea/kea-dhcp4.conf"))["Dhcp4"]
        self.assertEqual(conf["interfaces-config"]["interfaces"], ["enp0s8"])  # achada pelo IP; nunca a NAT
        sub = conf["subnet4"][0]
        self.assertEqual(sub["pools"], [{"pool": "192.168.100.100 - 192.168.100.150"}])
        self.assertEqual(sub["reservations"], [{"hw-address": "08:00:27:aa:bb:cc", "ip-address": "192.168.100.20", "hostname": "cliente"}])
        nomes = {o["name"]: o["data"] for o in sub["option-data"]}
        self.assertEqual(nomes["domain-name-servers"], "192.168.100.10")
        self.assertNotIn("routers", nomes)  # o Debian não roteia: não é anunciado como gateway
        self.assertEqual((conf["valid-lifetime"], conf["renew-timer"]), (3600, 1800))
        self.assertEqual(r["dados"]["interface"], "enp0s8")
        self.assertEqual(r["dados"]["reservas"], 1)
        self.assertEqual(len(r["dados"]["sha256"]), 64)

    def test_guarda_copia_do_arquivo_anterior(self):
        r = self.aplicar()
        copia = os.path.join(self.a.servidor.cfg.backups, "dhcp", r["dados"]["backup_id"], "kea-dhcp4.conf.bak")
        self.assertIn("original", open(copia).read())

    def test_validacao_do_kea_recusa_e_nada_muda(self):
        antes = self.a.ler("etc/kea/kea-dhcp4.conf")
        self.a.marcar("invalido-kea")
        r = self.aplicar()
        self.assertEqual((r["ok"], r["erro"]), (False, "validacao"))
        self.assertIn("pool", r["mensagem"])
        self.assertEqual(self.a.ler("etc/kea/kea-dhcp4.conf"), antes)
        self.assertEqual([n for n in os.listdir(os.path.join(self.a.raiz, "etc/kea")) if n.endswith("tmp")], [])

    def test_falha_ao_reiniciar_restaura_a_configuracao_anterior(self):
        antes = self.a.ler("etc/kea/kea-dhcp4.conf")
        self.a.marcar("falha-restart")
        r = self.aplicar()
        self.assertEqual((r["ok"], r["erro"]), (False, "aplicacao"))
        self.assertEqual(self.a.ler("etc/kea/kea-dhcp4.conf"), antes)

    def test_entradas_invalidas_nao_tocam_no_arquivo(self):
        antes = self.a.ler("etc/kea/kea-dhcp4.conf")
        def c(**kw): return {**CFG_DHCP, **kw}
        ruins = [
            c(subnet="10.0.0.0/24"), c(subnet="192.168.100.0/25"), c(subnet="lixo"),
            c(pool=["192.168.100.150", "192.168.100.100"]), c(pool=["192.168.100.5", "192.168.100.15"]),  # contém o servidor (.10)
            c(pool=["192.168.100.100", "192.168.101.5"]), c(pool=["192.168.100.100"]),
            c(validade_s=5), c(validade_s=10 ** 9), c(validade_s="3600"), c(validade_s=True),
            c(dns=[]), c(dns=["x"]), c(dns=["1.1.1.1"] * 2), c(dns=["1.1.1.1", "1.1.1.2", "1.1.1.3", "1.1.1.4"]),
            c(dominio="a b"), c(dominio="empresa.test\n"),
            c(reservas=[{"mac": "08:00:27:AA:BB:CC", "ip": "192.168.100.20"}]),  # maiúsculas: o console normaliza antes
            c(reservas=[{"mac": "lixo", "ip": "192.168.100.20"}]),
            c(reservas=[{"mac": "08:00:27:aa:bb:cc", "ip": "192.168.100.10"}]),  # IP do servidor
            c(reservas=[{"mac": "08:00:27:aa:bb:cc", "ip": "192.168.100.120"}]),  # dentro da faixa
            c(reservas=[{"mac": "08:00:27:aa:bb:cc", "ip": "192.168.100.0"}]),
            c(reservas=[{"mac": "08:00:27:aa:bb:cc", "ip": "192.168.100.255"}]),
            c(reservas=[{"mac": "08:00:27:aa:bb:cc", "ip": "192.168.200.20"}]),
            c(reservas=[{"mac": "08:00:27:aa:bb:cc", "ip": "192.168.100.20", "hostname": "a;b"}]),
            c(reservas=[{"mac": "08:00:27:aa:bb:cc", "ip": "192.168.100.20"}, {"mac": "08:00:27:aa:bb:cc", "ip": "192.168.100.21"}]),
            c(reservas=[{"mac": "08:00:27:aa:bb:cc", "ip": "192.168.100.20"}, {"mac": "08:00:27:aa:bb:dd", "ip": "192.168.100.20"}]),
            "texto", None,
        ]
        for ruim in ruins:
            r = self.a.pedir(op="dhcp_aplicar", id=self.novo_id("d"), config=ruim)
            self.assertEqual((r["ok"], r["erro"]), (False, "entrada_invalida"), ruim)
        self.assertEqual(self.a.ler("etc/kea/kea-dhcp4.conf"), antes)

    def test_id_invalido(self):
        for ruim in ("../x", "a\n", "", 5):
            self.assertEqual(self.a.pedir(op="dhcp_aplicar", id=ruim, config=CFG_DHCP)["erro"], "id_invalido")

    def test_estado_informa_servico_interface_e_hash(self):
        self.aplicar()
        d = self.a.pedir(op="dhcp_estado")["dados"]
        self.assertTrue(d["ativo"] and d["escutando_udp67"])
        self.assertEqual((d["interface"], d["servidor"], d["reservas"]), ("enp0s8", "192.168.100.10", 1))
        self.a.marcar("sem-escuta")
        self.assertFalse(self.a.pedir(op="dhcp_estado")["dados"]["escutando_udp67"])

    def test_concessoes_usam_a_ultima_linha_de_cada_endereco(self):
        agora = int(time.time())
        self.a.concessao("192.168.100.101", "08:00:27:11:22:33", "pc1", expira=agora + 100)
        self.a.concessao("192.168.100.101", "08:00:27:11:22:33", "pc1", expira=agora + 3000)  # renovação
        self.a.concessao("192.168.100.20", "08:00:27:aa:bb:cc", "cliente", expira=agora + 50)
        d = self.a.pedir(op="dhcp_concessoes")["dados"]
        por_ip = {c["ip"]: c for c in d["concessoes"]}
        self.assertEqual(len(d["concessoes"]), 2)
        self.assertEqual(por_ip["192.168.100.101"]["expira"], agora + 3000)
        self.assertEqual(por_ip["192.168.100.20"]["mac"], "08:00:27:aa:bb:cc")
        self.assertEqual([c["ip"] for c in d["concessoes"]], ["192.168.100.20", "192.168.100.101"])  # ordem numérica

    def test_sem_arquivo_de_concessoes(self):
        os.unlink(os.path.join(self.a.raiz, "var/lib/kea/kea-leases4.csv"))
        d = self.a.pedir(op="dhcp_concessoes")["dados"]
        self.assertEqual((d["concessoes"], d["arquivo"]), ([], False))

    def test_dhcp_e_servico_controlavel(self):
        r = self.a.pedir(op="status", servico="dhcp")
        self.assertEqual(r["dados"]["unidade"], "kea-dhcp4-server.service")


class QosAgenteTestes(AgenteRedeBase):
    def aplicar(self, config, janela=0):
        return self.a.pedir(op="qos_aplicar", id=self.novo_id("q"), config=config, janela_s=janela)

    def test_aplica_htb_com_classes_filtros_e_fq_codel(self):
        r = self.aplicar(qos())
        self.assertTrue(r["ok"], r)
        tc = self.a.tc()
        self.assertEqual(tc["root"], {"default": "20"})  # a classe "padrao" é a segunda: minor 20
        ids = {c["classid"]: c for c in tc["classes"]}
        self.assertEqual(set(ids), {"1:1", "1:10", "1:20", "1:30"})
        self.assertEqual((ids["1:10"]["rate"], ids["1:10"]["ceil"], ids["1:10"]["prio"]), (4000, 20000, "0"))
        self.assertEqual((ids["1:30"]["rate"], ids["1:30"]["ceil"]), (6000, 12000))
        self.assertEqual(sorted(tc["folhas"]), ["1:10", "1:20", "1:30"])
        self.assertEqual(len(tc["filtros"]), 3)
        udp = next(f for f in tc["filtros"] if "17" in f)
        self.assertIn("5303", udp)
        self.assertIn("1:10", udp)

    def test_fila_unica_usa_pfifo(self):
        self.assertTrue(self.aplicar(qos("fila_unica"))["ok"])
        self.assertEqual({c["classid"] for c in self.a.tc()["classes"]}, {"1:1", "1:10"})

    def test_estado_le_o_tc_e_converte_unidades(self):
        self.aplicar(qos())
        d = self.a.pedir(op="qos_estado")["dados"]
        self.assertTrue(d["tc"]["raiz_htb"])
        por_id = {c["classid"]: c for c in d["tc"]["classes"]}
        self.assertEqual((por_id["1:10"]["rate_kbit"], por_id["1:10"]["ceil_kbit"], por_id["1:10"]["prio"]), (4000, 20000, 0))
        self.assertEqual(por_id["1:1"]["rate_kbit"], 20000)
        self.assertEqual(d["interface"], "enp0s8")

    def test_converter_unidades(self):
        k = self.a.servidor._qos_kbit
        self.assertEqual([k("20Mbit"), k("500Kbit"), k("1Gbit"), k("1500Kbit"), k("2.5Mbit")], [20000, 500, 1000000, 1500, 2500])

    def test_substituir_politica_remove_a_anterior(self):
        self.aplicar(qos())
        self.aplicar(qos("fila_unica"))
        self.assertEqual({c["classid"] for c in self.a.tc()["classes"]}, {"1:1", "1:10"})

    def test_remover_politica(self):
        self.aplicar(qos())
        self.assertTrue(self.aplicar(None)["ok"])
        self.assertIsNone(self.a.tc()["root"])
        self.assertTrue(self.aplicar(None)["ok"])  # remover de novo é inofensivo

    def test_falha_do_tc_restaura_a_politica_anterior(self):
        self.aplicar(qos("fila_unica"))
        self.a.marcar("falha-tc")  # a falha acontece nos filtros, depois de montar as classes
        r = self.aplicar(qos())
        self.assertEqual((r["ok"], r["erro"]), (False, "aplicacao"))
        self.a.desmarcar("falha-tc")
        self.assertEqual({c["classid"] for c in self.a.tc()["classes"]}, {"1:1", "1:10"})  # voltou à fila única

    def test_entradas_invalidas(self):
        def mod(f):
            c = qos()
            f(c)
            return c
        ruins = [
            mod(lambda c: c.update(modo="x")), mod(lambda c: c.update(link_kbit=100)), mod(lambda c: c.update(link_kbit=10 ** 8)),
            mod(lambda c: c.update(link_kbit="20000")), mod(lambda c: c.update(classes=[])),
            mod(lambda c: c.update(classes=c["classes"] * 4)),  # ids repetidos
            mod(lambda c: c["classes"][0].update(garantido_kbit=0)),
            mod(lambda c: c["classes"][0].update(teto_kbit=30000)),  # acima do enlace
            mod(lambda c: c["classes"][0].update(garantido_kbit=5000, teto_kbit=4000)),
            mod(lambda c: c["classes"][0].update(prio=9)),
            mod(lambda c: c["classes"][0].update(id="Maiuscula")),
            mod(lambda c: c["classes"][0].update(id="a;b")),
            mod(lambda c: c["classes"][1].update(padrao=False)),  # nenhuma padrão
            mod(lambda c: c["classes"][0].update(padrao=True)),  # duas padrão
            mod(lambda c: c["classes"][1].update(garantido_kbit=20000)),  # soma excede o enlace
            mod(lambda c: c["classes"][0].update(filtros=[{"proto": "tcp", "lado": "origem", "porta": 70000}])),
            mod(lambda c: c["classes"][0].update(filtros=[{"proto": "tcp", "lado": "x", "porta": 80}])),
            mod(lambda c: c["classes"][0].update(filtros=[{"proto": "gre"}])),
            mod(lambda c: c["classes"][0].update(filtros=[{"proto": "icmp"}] * 9)),
            "texto", 5,
        ]
        for ruim in ruins:
            r = self.aplicar(ruim)
            self.assertEqual((r["ok"], r["erro"]), (False, "entrada_invalida"), ruim)
        self.assertIsNone(self.a.tc())

    def test_janela_invalida(self):
        for j in (-1, 601, "10", True):
            self.assertEqual(self.a.pedir(op="qos_aplicar", id=self.novo_id("q"), config=qos(), janela_s=j)["erro"], "janela_invalida")

    def test_politica_pendente_e_confirmada(self):
        id_ = self.novo_id("q")
        self.assertTrue(self.a.pedir(op="qos_aplicar", id=id_, config=qos(), janela_s=30)["ok"])
        d = self.a.pedir(op="qos_estado")["dados"]
        self.assertEqual(d["pendente"]["id"], id_)
        self.assertGreater(d["pendente"]["restam_s"], 20)
        self.assertEqual(self.a.pedir(op="qos_aplicar", id=self.novo_id("q"), config=qos("fila_unica"))["erro"], "pendente")
        self.assertTrue(self.a.pedir(op="qos_confirmar", id=id_)["ok"])
        self.assertIsNone(self.a.pedir(op="qos_estado")["dados"]["pendente"])
        self.assertEqual(self.a.pedir(op="qos_confirmar", id=id_)["erro"], "nada_pendente")

    def test_sem_confirmacao_reverte_automaticamente(self):
        self.aplicar(qos("fila_unica"))  # política em vigor
        id_ = self.novo_id("q")
        self.assertTrue(self.a.pedir(op="qos_aplicar", id=id_, config=qos(), janela_s=1)["ok"])
        self.assertEqual(len(self.a.tc()["classes"]), 4)
        time.sleep(2)
        d = self.a.pedir(op="qos_estado")["dados"]
        self.assertIsNone(d["pendente"])
        self.assertEqual(d["revertida"]["id"], id_)
        self.assertEqual({c["classid"] for c in self.a.tc()["classes"]}, {"1:1", "1:10"})  # voltou à fila única

    def test_reversao_sem_politica_anterior_remove_o_qdisc(self):
        self.assertTrue(self.a.pedir(op="qos_aplicar", id=self.novo_id("q"), config=qos(), janela_s=1)["ok"])
        time.sleep(2)
        self.assertIsNone(self.a.tc()["root"])

    def test_recuperar_ao_iniciar_reverte_pendente(self):
        self.a.pedir(op="qos_aplicar", id=self.novo_id("q"), config=qos(), janela_s=300)
        self.a.servidor._timer_qos.cancel()  # simula a queda do agente: o cronômetro some, o estado fica
        self.a.servidor.qos_recuperar()
        self.assertIsNone(self.a.tc()["root"])
        self.assertIsNotNone(self.a.pedir(op="qos_estado")["dados"]["revertida"])
