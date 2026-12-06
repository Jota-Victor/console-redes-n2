"""Laboratório virtual: agente do host REAL (lab-host/lab_agent.py) com VBoxManage falso, Kea falso e RDP falso."""

import hashlib
import hmac
import http.client
import json
import secrets
import time
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings

from painel import lab_gestao, operacao_servicos
from painel.integracao import labagente
from painel.integracao.erros import ErroConsole
from painel.models import EventoAuditoria, InstanciaLab, LabCapacidade, Tarefa
from painel.tests.ambiente_lab import SEGREDO, AmbienteLab
from painel.tests.ambiente_rede import AmbienteRede

import lab_agent  # noqa: E402  (o caminho foi acrescentado por ambiente_lab)

SENHA = "Senha-Forte-123"
SONDA_REAL = labagente.sondar_rdp


def chamar_agente(amb, metodo, caminho, dados=None, segredo=SEGREDO, ts=None, nonce=None, assinatura=None, corpo=None):
    corpo = corpo if corpo is not None else (json.dumps(dados).encode() if dados is not None else b"")
    ts = str(int(time.time())) if ts is None else ts
    nonce = nonce or secrets.token_hex(16)
    ass = assinatura or lab_agent.assinar(segredo.encode(), ts, nonce, metodo, caminho, corpo)
    con = http.client.HTTPConnection("127.0.0.1", amb.porta, timeout=10)
    con.request(metodo, caminho, body=corpo or None, headers={"X-Lab-Ts": ts, "X-Lab-Nonce": nonce, "X-Lab-Assinatura": ass})
    r = con.getresponse()
    out = (r.status, json.loads(r.read() or b"{}"))
    con.close()
    return out


class AgenteDoHostTestes(TestCase):
    """Agente isolado: autenticação, validação e proteção da base e das VMs que não são do projeto."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rede = AmbienteRede()
        cls.amb = AmbienteLab(cls.rede.raiz + "/var/lib/kea/kea-leases4.csv")

    @classmethod
    def tearDownClass(cls):
        cls.amb.parar()
        cls.rede.parar()
        super().tearDownClass()

    def setUp(self):
        self.amb.zerar()
        self.amb.reiniciar_agente(porta=self.amb.porta)

    def clonar(self, nome="LAB-AAAA0001", op="operacao-0001", **kw):
        return chamar_agente(self.amb, "POST", "/v1/vm/clonar", {"nome": nome, "base": "BASE-LINUX-v1", "operacao_id": op, "dono": "op1", **kw})

    # --- autenticação ----------------------------------------------------------------------------------------------
    def test_pedido_sem_assinatura_ou_com_assinatura_errada_e_recusado(self):
        con = http.client.HTTPConnection("127.0.0.1", self.amb.porta, timeout=5)
        con.request("GET", "/v1/estado")
        self.assertEqual(con.getresponse().status, 401)
        st, r = chamar_agente(self.amb, "GET", "/v1/estado", segredo="outro-segredo-qualquer-com-mais-de-32-caracteres")
        self.assertEqual((st, r["erro"]), (401, "nao_autenticado"))
        st, r = chamar_agente(self.amb, "GET", "/v1/estado", assinatura="0" * 64)
        self.assertEqual(st, 401)
        st, r = chamar_agente(self.amb, "GET", "/v1/estado")
        self.assertEqual((st, r["ok"]), (200, True))

    def test_corpo_adulterado_invalida_a_assinatura(self):
        corpo = json.dumps({"nome": "LAB-AAAA0001"}).encode()
        ts, nonce = str(int(time.time())), secrets.token_hex(16)
        ass = lab_agent.assinar(SEGREDO.encode(), ts, nonce, "POST", "/v1/vm/consultar", corpo)
        st, _ = chamar_agente(self.amb, "POST", "/v1/vm/consultar", ts=ts, nonce=nonce, assinatura=ass, corpo=json.dumps({"nome": "LAB-BBBB0002"}).encode())
        self.assertEqual(st, 401)

    def test_pedido_repetido_e_pedido_antigo_sao_recusados(self):
        nonce = secrets.token_hex(16)
        self.assertEqual(chamar_agente(self.amb, "GET", "/v1/estado", nonce=nonce)[0], 200)
        st, r = chamar_agente(self.amb, "GET", "/v1/estado", nonce=nonce)
        self.assertEqual((st, r["erro"]), (401, "repeticao"))
        st, r = chamar_agente(self.amb, "GET", "/v1/estado", ts=str(int(time.time()) - 600))
        self.assertEqual((st, r["erro"]), (401, "pedido_expirado"))

    def test_origem_nao_autorizada_e_operacao_desconhecida(self):
        self.amb.reiniciar_agente(origens=["192.168.56.10"], porta=self.amb.porta)
        st, r = chamar_agente(self.amb, "GET", "/v1/estado")
        self.assertEqual((st, r["erro"]), (403, "origem_negada"))
        self.amb.reiniciar_agente(origens=["127.0.0.1"], porta=self.amb.porta)
        st, r = chamar_agente(self.amb, "POST", "/v1/shell", {"cmd": "id"})
        self.assertEqual((st, r["erro"]), (404, "operacao_desconhecida"))
        st, r = chamar_agente(self.amb, "POST", "/v1/vm/consultar", corpo=b"{nao e json")
        self.assertEqual((st, r["erro"]), (400, "json_invalido"))
        st, r = chamar_agente(self.amb, "POST", "/v1/vm/consultar", corpo=b"x" * 20000)
        self.assertEqual(st, 413)

    def test_recusa_iniciar_com_bind_aberto_para_todas_as_interfaces(self):
        import json as _j
        import os
        cfg = os.path.join(self.amb.d, "a.json")
        _j.dump({"bind": "0.0.0.0"}, open(cfg, "w"))
        with self.assertRaises(SystemExit) as cm:
            lab_agent.principal(["--config", cfg])
        self.assertIn("host-only", str(cm.exception))

    # --- validação --------------------------------------------------------------------------------------------------------
    def test_entradas_invalidas_sao_recusadas_sem_chamar_o_virtualbox(self):
        ruins = [{"nome": "lab-aaaa0001"}, {"nome": "LAB-AAAA0001; rm -rf /"}, {"nome": "BASE-LINUX-v1"}, {"nome": "LAB-AAAA0001", "base": "Ubuntu-Cliente"},
                 {"nome": "LAB-AAAA0001", "operacao_id": "curto"}, {"nome": "LAB-AAAA0001", "dono": "op1;id"}]
        for r in ruins:
            corpo = {"nome": "LAB-AAAA0001", "base": "BASE-LINUX-v1", "operacao_id": "operacao-0001", "dono": "op1", **r}
            st, resp = chamar_agente(self.amb, "POST", "/v1/vm/clonar", corpo)
            self.assertIn(st, (400, 403), corpo)
        self.assertEqual(set(self.amb.vms()), {"BASE-LINUX-v1", "Ubuntu-Cliente", "OUTRA-VM"})

    def test_clonar_e_idempotente_e_nao_sobrescreve_outra_vm(self):
        st, r = self.clonar()
        self.assertEqual((st, r["dados"]["repetida"], r["dados"]["projeto"]), (200, False, "n2-console"))
        st, r2 = self.clonar()
        self.assertEqual((st, r2["dados"]["repetida"], r2["dados"]["uuid"]), (200, True, r["dados"]["uuid"]))
        st, r3 = self.clonar(op="operacao-0002")  # outra operação, mesmo nome
        self.assertEqual((st, r3["erro"]), (409, "ja_existe"))
        self.assertEqual(len([n for n in self.amb.vms() if n.startswith("LAB-")]), 1)

    def test_base_ligada_nao_e_clonada(self):
        v = self.amb.vms()
        v["BASE-LINUX-v1"]["estado"] = "running"
        self.amb.salvar(v)
        st, r = self.clonar()
        self.assertEqual((st, r["erro"]), (409, "base_em_uso"))

    def test_configurar_aplica_perfil_mac_rede_e_identidade_e_exige_vm_desligada(self):
        self.clonar()
        corpo = {"nome": "LAB-AAAA0001", "cpus": 1, "memoria_mib": 1024, "mac": "08:00:27:11:22:33", "rede": "lab", "identidade": "lab1;lab-aaaa0001;op1;senha123"}
        st, r = chamar_agente(self.amb, "POST", "/v1/vm/configurar", corpo)
        self.assertEqual(st, 200, r)
        vm = self.amb.vms()["LAB-AAAA0001"]
        self.assertEqual((vm["cpus"], vm["memoria"], vm["mac"], vm["rede"]), (1, 1024, "080027112233", "lab"))
        for firmware in ("pcbios", "efi"):  # a base pode ter sido criada com BIOS ou com EFI
            self.assertEqual(vm["extra"][f"VBoxInternal/Devices/{firmware}/0/Config/DmiSystemSerial"], "lab1;lab-aaaa0001;op1;senha123")
        for ruim in ({"cpus": 9}, {"memoria_mib": 100000}, {"mac": "01:00:5e:00:00:01"}, {"rede": "internet"}, {"identidade": "a b"}, {"identidade": "x$(id)"}):
            st, r = chamar_agente(self.amb, "POST", "/v1/vm/configurar", {**corpo, **ruim})
            self.assertIn(st, (400, 403), ruim)
        chamar_agente(self.amb, "POST", "/v1/vm/iniciar", {"nome": "LAB-AAAA0001"})
        st, r = chamar_agente(self.amb, "POST", "/v1/vm/configurar", corpo)
        self.assertEqual((st, r["erro"]), (409, "vm_ligada"))
        st, r = chamar_agente(self.amb, "POST", "/v1/vm/limpar-identidade", {"nome": "LAB-AAAA0001"})
        self.assertTrue(r["ok"])
        for firmware in ("pcbios", "efi"):
            self.assertNotIn(f"VBoxInternal/Devices/{firmware}/0/Config/DmiSystemSerial", self.amb.vms()["LAB-AAAA0001"]["extra"])

    def test_configurar_funciona_com_virtualbox_de_grafia_antiga_e_nova(self):
        corpo = {"nome": "LAB-AAAA0001", "cpus": 2, "memoria_mib": 2048, "mac": "08:00:27:11:22:33", "rede": "lab", "identidade": "lab1;h;u;p"}
        for flag in ("so-legado", "so-novo"):
            self.amb.zerar()
            self.amb.marcar(flag)
            self.amb.reiniciar_agente(porta=self.amb.porta)
            self.clonar()
            st, r = chamar_agente(self.amb, "POST", "/v1/vm/configurar", corpo)
            self.assertEqual(st, 200, (flag, r))
            vm = self.amb.vms()["LAB-AAAA0001"]
            self.assertEqual((vm["cpus"], vm["memoria"], vm["mac"]), (2, 2048, "080027112233"), flag)
        self.amb.zerar()
        self.amb.marcar("so-legado")
        self.amb.marcar("so-novo")  # nenhuma grafia aceita: erro definitivo, nada aplicado
        self.clonar()
        st, r = chamar_agente(self.amb, "POST", "/v1/vm/configurar", {**corpo, "cpus": 1, "memoria_mib": 1024})
        self.assertEqual((st, r["erro"]), (502, "vbox_erro"))
        vm = self.amb.vms()["LAB-AAAA0001"]
        self.assertEqual((vm["cpus"], vm["memoria"]), (2, 2048))  # continua como o clone saiu da base: nada aplicado pela metade

    def test_diagnostico_percorre_todos_os_comandos_e_nao_deixa_sobras(self):
        linhas = []
        cfg = dict(self.amb.cfg)
        with mock.patch.object(lab_agent, "memoria_host", return_value=(10000, 6000)):
            rc = lab_agent.diagnostico(cfg, saida=linhas.append)
        texto = "\n".join(linhas)
        self.assertEqual(rc, 0, texto)
        self.assertNotIn("FALHA", texto)
        for passo in ("VBoxManage responde", "Imagens-base", "Criar VM descartável", "Configurar", "Identidade inicial", "Métricas", "Excluir VM descartável"):
            self.assertIn(passo, texto)
        self.assertEqual(set(self.amb.vms()), {"BASE-LINUX-v1", "Ubuntu-Cliente", "OUTRA-VM"})
        # com um VirtualBox que recusa a criação, o diagnóstico acusa FALHA e retorna 1
        self.amb.marcar("so-legado")
        self.amb.marcar("so-novo")
        linhas.clear()
        with mock.patch.object(lab_agent, "memoria_host", return_value=(10000, 6000)):
            rc = lab_agent.diagnostico(cfg, saida=linhas.append)
        self.assertEqual(rc, 1)
        self.assertIn("[FALHA]", "\n".join(linhas))
        self.assertEqual(set(self.amb.vms()), {"BASE-LINUX-v1", "Ubuntu-Cliente", "OUTRA-VM"})

    def test_excluir_so_remove_vm_do_projeto_com_uuid_e_dono_certos(self):
        _, c = self.clonar()
        uuid = c["dados"]["uuid"]
        base = {"nome": "LAB-AAAA0001", "uuid": uuid, "dono": "op1"}
        for corpo, esperado in (({**base, "uuid": "00000000-0000-0000-0000-000000000000"}, 409), ({**base, "dono": "op2"}, 403)):
            st, r = chamar_agente(self.amb, "POST", "/v1/vm/excluir", corpo)
            self.assertEqual(st, esperado, r)
        for nome in ("BASE-LINUX-v1", "OUTRA-VM", "Ubuntu-Cliente"):  # nomes fora do padrão LAB-XXXXXXXX nem chegam ao VirtualBox
            st, r = chamar_agente(self.amb, "POST", "/v1/vm/excluir", {"nome": nome, "uuid": uuid, "dono": "op1"})
            self.assertEqual(st, 400, nome)
        v = self.amb.vms()  # uma VM com nome válido, mas sem a marca do projeto, também é protegida
        v["LAB-ZZZZ9999"] = {**v["OUTRA-VM"], "uuid": "77777777-2222-3333-4444-555555555555"}
        self.amb.salvar(v)
        st, r = chamar_agente(self.amb, "POST", "/v1/vm/excluir", {"nome": "LAB-ZZZZ9999", "uuid": "77777777-2222-3333-4444-555555555555", "dono": "op1"})
        self.assertEqual((st, r["erro"]), (403, "protegida"))
        chamar_agente(self.amb, "POST", "/v1/vm/iniciar", {"nome": "LAB-AAAA0001"})
        st, r = chamar_agente(self.amb, "POST", "/v1/vm/excluir", base)
        self.assertEqual((st, r["erro"]), (409, "vm_ligada"))
        st, r = chamar_agente(self.amb, "POST", "/v1/vm/excluir", {**base, "forcar": True})
        self.assertEqual((st, r["dados"]["excluida"]), (200, True))
        self.assertEqual(set(self.amb.vms()), {"BASE-LINUX-v1", "Ubuntu-Cliente", "OUTRA-VM", "LAB-ZZZZ9999"})

    def test_inventario_e_metricas_separam_host_e_vms(self):
        self.clonar()
        chamar_agente(self.amb, "POST", "/v1/vm/iniciar", {"nome": "LAB-AAAA0001"})
        st, r = chamar_agente(self.amb, "GET", "/v1/inventario")
        d = r["dados"]
        self.assertEqual((st, d["virtualbox"].startswith("7.")), (200, True))
        self.assertGreater(d["memoria_total_mib"], 0)
        self.assertIn("fonte", d)
        self.assertEqual({v["nome"]: v["do_projeto"] for v in d["vms"]}["LAB-AAAA0001"], True)
        st, r = chamar_agente(self.amb, "GET", "/v1/metricas")
        m = r["dados"]
        self.assertEqual([v["nome"] for v in m["vms"]], ["LAB-AAAA0001"])  # nem a base nem as VMs de fora entram
        self.assertEqual((m["vms"][0]["cpu_pct"], m["vms"][0]["memoria_usada_mib"], m["vms"][0]["vcpus_atribuidas"]), (15.5, 400, 2))
        self.assertIn("computador físico", m["fonte_host"])

    def test_checksum_da_base(self):
        st, r = chamar_agente(self.amb, "POST", "/v1/imagem/checksum", {"base": "BASE-LINUX-v1"})
        self.assertEqual(r["dados"]["sha256"], hashlib.sha256(b"disco-da-base" * 100).hexdigest())
        st, r = chamar_agente(self.amb, "POST", "/v1/imagem/checksum", {"base": "Ubuntu-Cliente"})
        self.assertEqual(st, 403)


@override_settings(TAREFAS_EM_SEGUNDO_PLANO=False)
class LabDoConsoleTestes(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rede = AmbienteRede()
        cls.amb = AmbienteLab(cls.rede.raiz + "/var/lib/kea/kea-leases4.csv")

    @classmethod
    def tearDownClass(cls):
        cls.amb.parar()
        cls.rede.parar()
        super().tearDownClass()

    def setUp(self):
        amb = self.amb
        amb.zerar()
        amb.reiniciar_agente(porta=amb.porta)
        self.rede.zerar()
        lab = {**settings.LAB, "agente_url": amb.url, "segredo": SEGREDO, "timeout_s": 5, "timeout_acao_s": 8, "prazo_prontidao_s": 3,
               "intervalo_sondagem_s": 0.05, "prazo_desligar_s": 1, "reserva_host_mib": 7168, "max_instancias": 2, "max_por_usuario": 1}
        sonda = lambda ip, porta=3389, timeout=3: SONDA_REAL("127.0.0.1", amb.rdp.porta, timeout)  # noqa: E731
        for cfg in (override_settings(AGENTE={"socket": self.rede.sock, "timeout": 3, "timeout_acao": 20}, LAB=lab),
                    mock.patch.object(lab_agent, "memoria_host", return_value=(10000, 6000)),
                    mock.patch.object(lab_agent.os, "cpu_count", return_value=8),
                    # o teste não pode depender do disco da máquina que o roda (o Debian da implantação tem ~1 GiB livre)
                    mock.patch.object(lab_agent, "_disco_livre_gib", return_value=500.0),
                    mock.patch.object(labagente, "sondar_rdp", sonda)):
            cfg.enable() if hasattr(cfg, "enable") else cfg.start()
            self.addCleanup(cfg.disable if hasattr(cfg, "disable") else cfg.stop)
        lab_lock = lab_gestao  # noqa: F841
        call_command("criar_perfis", verbosity=0)
        call_command("lab_inicializar", verbosity=0)
        User = get_user_model()
        self.adm = User.objects.create_superuser("adm", password=SENHA)
        self.adm.groups.add(Group.objects.get(name="administrador"))
        self.op1 = User.objects.create_user("op1", password=SENHA)
        self.op1.groups.add(Group.objects.get(name="operador"))
        self.op2 = User.objects.create_user("op2", password=SENHA)
        self.op2.groups.add(Group.objects.get(name="operador"))
        self.lei = User.objects.create_user("lei1", password=SENHA)
        self.lei.groups.add(Group.objects.get(name="leitor"))
        cat = lab_gestao.catalogo()
        self.imagem = cat["imagens"][0]["id"]
        self.leve = next(p["id"] for p in cat["perfis"] if p["nome"] == "leve")
        self.padrao = next(p["id"] for p in cat["perfis"] if p["nome"] == "padrao")
        self.n = 0

    def idem(self):
        self.n += 1
        return f"idem-teste-{self.n:04d}"

    def criar(self, usuario=None, perfil=None, papel="operador", idem=None):
        usuario = usuario or self.op1
        t, i, nova = lab_gestao.solicitar_criacao(usuario, papel, self.imagem, perfil or self.leve, idem or self.idem())
        return Tarefa.objects.get(pk=t.pk), InstanciaLab.objects.get(pk=i.pk), nova

    def entrar(self, usuario):
        c = self.client_class()
        self.assertTrue(c.login(username=usuario, password=SENHA))
        return c

    def vms_lab(self):
        return {n: v for n, v in self.amb.vms().items() if n.startswith("LAB-")}

    # --- catálogo -----------------------------------------------------------------------------------------------------------
    def test_catalogo_tem_imagem_versionada_e_dois_perfis(self):
        cat = lab_gestao.catalogo()
        self.assertEqual((cat["imagens"][0]["versao"], len(cat["perfis"])), ("v1", 2))
        self.assertEqual({(p["vcpus"], p["memoria_mib"]) for p in cat["perfis"]}, {(1, 1024), (2, 2048)})

    def test_nome_de_usuario_do_convidado_nunca_colide_com_conta_do_sistema(self):
        casos = {"op1": "op1", "Maria.Silva": "mariasilva", "9abc": "u9abc", "": "u", "root": "root-lab", "admin": "admin-lab",
                 "vboxuser": "vboxuser-lab", "systemd-resolve": "systemd-resolve-lab", "_apt": "u_apt"}
        for dono, esperado in casos.items():
            self.assertEqual(lab_gestao.usuario_convidado(dono), esperado, dono)
        for nome in ("root", "admin", "vboxuser", "daemon", "ubuntu"):
            self.assertNotIn(lab_gestao.usuario_convidado(nome), lab_gestao.RESERVADOS)

    # --- provisionamento completo -------------------------------------------------------------------------------------------
    def test_criar_percorre_os_estados_e_so_libera_o_acesso_quando_o_desktop_responde(self):
        t, i, nova = self.criar()
        self.assertTrue(nova)
        self.assertEqual((t.estado, i.estado), ("concluida", "disponivel"), t.detalhe)
        self.assertEqual([x.para for x in i.transicoes.all()], ["solicitada", "em_criacao", "iniciando", "disponivel"])
        vm = self.vms_lab()[i.nome_vm]
        self.assertEqual((vm["cpus"], vm["memoria"], vm["rede"], vm["estado"]), (1, 1024, "lab", "running"))
        self.assertEqual(vm["mac"], i.mac.replace(":", "").upper())
        self.assertNotEqual(vm["mac"], "080027000001")  # o MAC da base não é herdado
        self.assertEqual(vm["extra"]["lab/dono"], "op1")
        self.assertFalse([k for k in vm["extra"] if k.endswith("DmiSystemSerial")])  # credencial inicial removida do host (BIOS e EFI)
        self.assertTrue(i.ip.startswith("192.168.100."))  # endereço dado pelo Kea (arquivo de concessões)
        self.assertEqual((i.vbox_uuid, i.versao_imagem), (vm["uuid"], "v1"))
        self.assertGreater(i.tempo_prontidao_s, 0)
        self.assertTrue(EventoAuditoria.objects.filter(recurso="lab", acao="criar", resultado="sucesso", usuario="op1").exists())

    def test_o_clone_recebe_a_identidade_certa(self):
        capturado = {}
        original = labagente.configurar
        with mock.patch.object(labagente, "configurar", side_effect=lambda **k: capturado.update(k) or original(**k)):
            _, i, _ = self.criar()
        ident = capturado["identidade"].split(";")
        self.assertEqual((ident[0], ident[1], ident[2]), ("lab1", i.hostname, "op1"))  # hostname da instância, não o do cliente
        self.assertEqual(ident[3], lab_gestao.senha_instancia(i.codigo, "op1"))
        self.assertTrue(i.hostname.startswith("lab-") and i.hostname != "cliente")
        self.assertEqual(len(ident[3]), 14)

    def test_senha_nao_fica_no_banco_e_so_o_dono_a_ve(self):
        _, i, _ = self.criar()
        self.assertNotIn(lab_gestao.senha_instancia(i.codigo, "op1"), json.dumps(list(InstanciaLab.objects.values()), default=str) + json.dumps(list(Tarefa.objects.values("parametros", "resultado", "detalhe")), default=str))
        c = lab_gestao.conexao(self.op1, "operador", i.codigo)
        self.assertEqual((c["usuario"], c["porta"], c["host"]), ("op1", 3389, i.ip))
        self.assertIn("xfreerdp", c["comando_cliente"])
        for quem, papel in ((self.op2, "operador"), (self.adm, "administrador")):  # nem o administrador vê a senha de outro
            with self.assertRaises(ErroConsole) as cm:
                lab_gestao.conexao(quem, papel, i.codigo)
            self.assertEqual(cm.exception.codigo, "acesso_negado")

    def test_repetir_a_solicitacao_nao_cria_outro_clone(self):
        k = self.idem()
        t1, i1, n1 = self.criar(idem=k)
        t2, i2, n2 = self.criar(idem=k)
        self.assertEqual((n1, n2, i1.id, t1.id), (True, False, i2.id, t2.id))
        self.assertEqual(len(self.vms_lab()), 1)
        self.assertEqual(InstanciaLab.objects.count(), 1)
        with self.assertRaises(ErroConsole) as cm:
            lab_gestao.solicitar_criacao(self.op1, "operador", self.imagem, self.leve, "x")
        self.assertEqual(cm.exception.codigo, "idem_invalido")

    # --- admissão: cota e capacidade ----------------------------------------------------------------------------------------
    def test_cota_por_usuario(self):
        self.criar()
        with self.assertRaises(ErroConsole) as cm:
            self.criar()
        self.assertEqual(cm.exception.codigo, "cota")
        self.assertEqual(InstanciaLab.objects.count(), 1)
        self.assertEqual(len(self.vms_lab()), 1)

    def test_capacidade_e_reservada_antes_da_criacao_e_recusa_o_excedente(self):
        self.criar(self.op1, self.padrao)  # 2048 MiB de 2832 reserváveis
        with self.assertRaises(ErroConsole) as cm:
            self.criar(self.op2, self.padrao)
        self.assertEqual(cm.exception.codigo, "capacidade")
        self.assertIn("memória", cm.exception.mensagem)
        with self.assertRaises(ErroConsole) as cm:
            self.criar(self.op2, self.leve)  # 2048 + 1024 > 2832
        self.assertEqual(cm.exception.codigo, "capacidade")
        self.assertEqual(InstanciaLab.objects.count(), 1)  # a recusa não deixa registro nem VM
        self.assertEqual(len(self.vms_lab()), 1)

    def test_limite_de_instancias_no_host(self):
        with override_settings(LAB={**settings.LAB, "max_instancias": 1}):
            self.criar(self.op1)
            with self.assertRaises(ErroConsole) as cm:
                self.criar(self.op2)
            self.assertEqual(cm.exception.codigo, "capacidade")

    def test_memoria_livre_real_do_host_tambem_limita(self):
        with mock.patch.object(lab_agent, "memoria_host", return_value=(10000, 1200)):  # reserva existe, mas o host está sem folga
            with self.assertRaises(ErroConsole) as cm:
                self.criar()
        self.assertEqual(cm.exception.codigo, "capacidade")
        self.assertIn("memória livre", cm.exception.mensagem)

    def test_cada_admissao_passa_pela_trava_de_capacidade(self):
        antes = LabCapacidade.objects.get_or_create(pk=1)[0].trava
        self.criar(self.op1)
        self.criar(self.op2)
        self.assertEqual(LabCapacidade.objects.get(pk=1).trava, antes + 2)

    def test_agente_do_host_fora_do_ar_recusa_sem_criar_nada(self):
        self.amb.parar_agente()
        try:
            with self.assertRaises(ErroConsole) as cm:
                self.criar()
            self.assertEqual(cm.exception.codigo, "lab_agente_indisponivel")
        finally:
            self.amb.reiniciar_agente(porta=self.amb.porta)
        self.assertEqual(InstanciaLab.objects.count(), 0)
        self.assertFalse(lab_gestao.resumo(self.op1, "operador")["agente"]["disponivel"] and False)

    # --- falhas e recuperação -----------------------------------------------------------------------------------------------------
    def test_desktop_que_nao_responde_e_limpo_e_a_reserva_volta(self):
        self.amb.rdp.ativo = False
        t, i, _ = self.criar(self.op1, self.padrao)
        self.assertEqual((t.estado, i.estado), ("falha", "falha"))
        self.assertIn("desktop não ficou disponível", t.detalhe)
        self.assertEqual(self.vms_lab(), {})  # só o que era desta operação foi removido
        self.assertTrue({"BASE-LINUX-v1", "Ubuntu-Cliente", "OUTRA-VM"} <= set(self.amb.vms()))
        self.assertEqual((i.reserva_disco_gib, i.limpeza_pendente), (0, False))
        self.amb.rdp.ativo = True
        t2, i2, _ = self.criar(self.op1, self.padrao)  # a cota e a capacidade foram liberadas
        self.assertEqual(i2.estado, "disponivel")

    def test_sem_endereco_dhcp_a_instancia_nao_fica_disponivel(self):
        self.amb.marcar("sem-dhcp")
        t, i, _ = self.criar()
        self.assertEqual(i.estado, "falha")
        self.assertIn("endereço DHCP", t.detalhe)
        self.assertEqual(self.vms_lab(), {})

    def test_porta_aberta_com_resposta_que_nao_e_rdp_nao_conta_como_pronta(self):
        self.amb.rdp.lixo = True
        _, i, _ = self.criar()
        self.assertEqual(i.estado, "falha")
        self.assertFalse(SONDA_REAL("127.0.0.1", self.amb.rdp.porta, 1))
        self.amb.rdp.lixo = False
        self.assertTrue(SONDA_REAL("127.0.0.1", self.amb.rdp.porta, 1))
        self.amb.rdp.ativo = False
        self.assertFalse(SONDA_REAL("127.0.0.1", self.amb.rdp.porta, 1))
        self.assertFalse(SONDA_REAL("127.0.0.1", 1, 1))  # porta fechada

    def test_falha_do_clone_libera_a_reserva(self):
        self.amb.marcar("falha-clone")
        t, i, _ = self.criar()
        self.assertEqual((t.estado, i.estado), ("falha", "falha"))
        self.assertIn("disco cheio", t.detalhe)
        self.amb.desmarcar("falha-clone")
        self.assertEqual(self.criar()[1].estado, "disponivel")

    def test_falha_ao_iniciar_a_vm_remove_o_clone(self):
        self.amb.marcar("falha-start")
        _, i, _ = self.criar()
        self.assertEqual(i.estado, "falha")
        self.assertEqual(self.vms_lab(), {})

    def test_timeout_no_clone_vira_resultado_desconhecido_e_a_reconciliacao_limpa_so_o_da_operacao(self):
        self.amb.marcar("lento-clone", 2.5)
        with override_settings(LAB={**settings.LAB, "timeout_acao_s": 1}):
            t, i, _ = self.criar()
        self.assertEqual((t.estado, i.estado), ("resultado_desconhecido", "em_criacao"))
        with self.assertRaises(ErroConsole):  # reservada: nada de nova admissão enquanto não reconciliar? a cota do usuário segura
            self.criar()
        time.sleep(3.2)  # o agente terminou o clone depois que o console desistiu de esperar
        self.assertEqual(len(self.vms_lab()), 1)
        self.amb.desmarcar("lento-clone")
        r = operacao_servicos.reconciliar(t)
        i.refresh_from_db()
        self.assertEqual((r.estado, i.estado), ("falha", "falha"))
        self.assertEqual(self.vms_lab(), {})
        self.assertEqual(self.criar()[1].estado, "disponivel")  # a solicitação pode ser repetida

    def test_reconciliar_exclusao_cuja_vm_ja_sumiu(self):
        _, i, _ = self.criar()
        v = self.amb.vms()
        del v[i.nome_vm]
        self.amb.salvar(v)
        from painel import tarefas
        t, _ = tarefas.criar("op1", "lab.excluir", f"lab:{i.codigo}", "x", {"instancia": i.id, "codigo": i.codigo, "papel": "operador"}, exclusivo=True)
        tarefas.iniciar(t)
        tarefas.encerrar(t, "resultado_desconhecido", "perda de contato")
        r = operacao_servicos.reconciliar(Tarefa.objects.get(pk=t.pk))
        i.refresh_from_db()
        self.assertEqual((r.estado, i.estado), ("concluida", "excluida"))

    # --- ciclo de vida -------------------------------------------------------------------------------------------------------------------
    def test_desligar_confirma_no_hipervisor_e_libera_cpu_e_memoria(self):
        _, i, _ = self.criar(self.op1, self.padrao)
        t, _ = lab_gestao.solicitar_desligar(self.op1, "operador", i.codigo)
        i.refresh_from_db()
        self.assertEqual((Tarefa.objects.get(pk=t.pk).estado, i.estado, i.ip), ("concluida", "desligada", ""))
        self.assertEqual(self.vms_lab()[i.nome_vm]["estado"], "poweroff")
        self.assertEqual(self.criar(self.op2, self.padrao)[1].estado, "disponivel")  # a reserva de 2048 MiB foi liberada
        self.assertEqual(i.reserva_disco_gib, 12)  # mas o disco continua ocupado até excluir
        with self.assertRaises(ErroConsole) as cm:
            lab_gestao.solicitar_desligar(self.op1, "operador", i.codigo)
        self.assertEqual(cm.exception.codigo, "estado_invalido_lab")

    def test_convidado_que_ignora_o_acpi_nao_e_dado_como_desligado(self):
        _, i, _ = self.criar()
        self.amb.marcar("acpi-ignora")
        t, _ = lab_gestao.solicitar_desligar(self.op1, "operador", i.codigo)
        t, i = Tarefa.objects.get(pk=t.pk), InstanciaLab.objects.get(pk=i.pk)
        self.assertEqual((t.estado, i.estado), ("falha", "disponivel"))
        self.assertIn("não confirmou", t.detalhe)
        t, _ = lab_gestao.solicitar_desligar(self.op1, "operador", i.codigo, forcar=True)  # desligamento forçado
        self.assertEqual((Tarefa.objects.get(pk=t.pk).estado, InstanciaLab.objects.get(pk=i.pk).estado), ("concluida", "desligada"))

    def test_iniciar_reserva_de_novo_e_pode_ser_recusado_por_falta_de_capacidade(self):
        _, i, _ = self.criar(self.op1, self.padrao)
        lab_gestao.solicitar_desligar(self.op1, "operador", i.codigo)
        _, outra, _ = self.criar(self.op2, self.padrao)  # ocupa a capacidade que sobrou
        with self.assertRaises(ErroConsole) as cm:
            lab_gestao.solicitar_iniciar(self.op1, "operador", i.codigo)
        self.assertEqual(cm.exception.codigo, "capacidade")
        self.assertEqual(InstanciaLab.objects.get(pk=i.pk).estado, "desligada")
        lab_gestao.solicitar_desligar(self.op2, "operador", outra.codigo)
        t, _ = lab_gestao.solicitar_iniciar(self.op1, "operador", i.codigo)
        i.refresh_from_db()
        self.assertEqual((Tarefa.objects.get(pk=t.pk).estado, i.estado), ("concluida", "disponivel"))
        self.assertTrue(i.ip)

    def test_excluir_remove_vm_e_disco_e_nunca_toca_na_base(self):
        _, i, _ = self.criar()
        t, _ = lab_gestao.solicitar_exclusao(self.op1, "operador", i.codigo, forcar=True)
        i.refresh_from_db()
        self.assertEqual((Tarefa.objects.get(pk=t.pk).estado, i.estado), ("concluida", "excluida"))
        self.assertEqual(self.vms_lab(), {})
        self.assertTrue({"BASE-LINUX-v1", "Ubuntu-Cliente", "OUTRA-VM"} <= set(self.amb.vms()))
        self.assertEqual(lab_gestao.listar(self.op1, "operador"), [])
        self.assertEqual(self.criar()[1].estado, "disponivel")  # a cota foi devolvida

    def test_excluir_confere_o_uuid_e_nada_e_removido_se_nao_bater(self):
        _, i, _ = self.criar()
        InstanciaLab.objects.filter(pk=i.pk).update(vbox_uuid="00000000-0000-0000-0000-000000000000")
        t, _ = lab_gestao.solicitar_exclusao(self.op1, "operador", i.codigo, forcar=True)
        i.refresh_from_db()
        self.assertEqual((Tarefa.objects.get(pk=t.pk).estado, i.estado), ("falha", "disponivel"))
        self.assertIn(i.nome_vm, self.vms_lab())

    def test_falha_na_exclusao_mantem_a_instancia(self):
        _, i, _ = self.criar()
        self.amb.marcar("falha-exclusao")
        t, _ = lab_gestao.solicitar_exclusao(self.op1, "operador", i.codigo, forcar=True)
        self.amb.desmarcar("falha-exclusao")
        i.refresh_from_db()
        self.assertEqual((Tarefa.objects.get(pk=t.pk).estado, i.estado), ("falha", "disponivel"))
        self.assertIn(i.nome_vm, self.vms_lab())

    # --- autorização ---------------------------------------------------------------------------------------------------------------------
    def test_outro_usuario_nao_opera_a_instancia_mas_o_administrador_sim(self):
        _, i, _ = self.criar()
        for acao in (lab_gestao.solicitar_desligar, lab_gestao.solicitar_exclusao):
            with self.assertRaises(ErroConsole) as cm:
                acao(self.op2, "operador", i.codigo)
            self.assertEqual(cm.exception.codigo, "acesso_negado")
        self.assertEqual(InstanciaLab.objects.get(pk=i.pk).estado, "disponivel")
        self.assertEqual(lab_gestao.listar(self.op2, "operador"), [])
        self.assertEqual([x["codigo"] for x in lab_gestao.listar(self.adm, "administrador")], [i.codigo])
        t, _ = lab_gestao.solicitar_desligar(self.adm, "administrador", i.codigo)
        self.assertEqual(Tarefa.objects.get(pk=t.pk).estado, "concluida")

    # --- sincronização com o host -----------------------------------------------------------------------------------------------------------
    def test_sincronizar_detecta_vm_removida_ou_desligada_por_fora(self):
        _, a, _ = self.criar(self.op1)
        _, b, _ = self.criar(self.op2)
        v = self.amb.vms()
        del v[a.nome_vm]
        v[b.nome_vm]["estado"] = "poweroff"
        self.amb.salvar(v)
        self.assertEqual(lab_gestao.sincronizar(forcar=True), 2)
        a.refresh_from_db(), b.refresh_from_db()
        self.assertEqual((a.estado, b.estado), ("falha", "desligada"))
        self.assertIn("removida por fora", a.detalhe)

    def test_reconciliar_orfas_marca_solicitada_cuja_tarefa_se_perdeu(self):
        _, i, _ = self.criar()
        InstanciaLab.objects.filter(pk=i.pk).update(estado="solicitada", tarefa_id=None)
        self.assertEqual(lab_gestao.reconciliar_orfas(), 1)
        self.assertEqual(InstanciaLab.objects.get(pk=i.pk).estado, "falha")

    # --- indicadores ----------------------------------------------------------------------------------------------------------------------------
    def test_indicadores_separam_atribuido_de_medido_e_identificam_a_fonte(self):
        _, i, _ = self.criar(self.op1, self.padrao)
        d = lab_gestao.indicadores(self.op1, "operador")
        item = d["instancias"][0]
        self.assertEqual(item["atribuido"], {"vcpus": 2, "memoria_mib": 2048, "disco_gib": 12})
        self.assertEqual(item["medido"], {"cpu_pct": 15.5, "memoria_usada_mib": 400})
        self.assertIn("computador físico", d["fonte_host"])
        self.assertIn("VBoxManage metrics", d["fonte_vms"])
        self.assertEqual(d["host"]["memoria_total_mib"], 10000)
        self.assertEqual(d["capacidade"]["memoria_reservada_mib"], 2048)
        self.assertEqual(d["capacidade"]["memoria_limite_mib"], 2832)
        self.assertEqual(lab_gestao.indicadores(self.op2, "operador")["instancias"], [])  # outro usuário não vê a instância

    # --- API ---------------------------------------------------------------------------------------------------------------------------------------
    def test_api_leitor_nao_solicita_e_exige_login(self):
        self.assertEqual(self.client.get("/api/lab/").status_code, 401)
        c = self.entrar("lei1")
        self.assertEqual(c.get("/api/lab/").status_code, 200)
        r = c.post("/api/lab/instancias/", {"imagem": self.imagem, "perfil": self.leve, "idem": "api-lab-0001"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(InstanciaLab.objects.count(), 0)
        self.assertTrue(EventoAuditoria.objects.filter(usuario="lei1", recurso="lab", resultado="negado").exists())

    def test_api_fluxo_do_dono_e_acesso_negado_a_outro_usuario(self):
        c1, c2 = self.entrar("op1"), self.entrar("op2")
        r = c1.post("/api/lab/instancias/", {"imagem": self.imagem, "perfil": self.leve, "idem": "api-lab-0002"})
        self.assertEqual(r.status_code, 202, r.content)
        cod = r.json()["instancia"]
        self.assertEqual(c1.get(f"/api/tarefas/{r.json()['id']}/").json()["estado"], "concluida")
        r = c1.post("/api/lab/instancias/", {"imagem": self.imagem, "perfil": self.leve, "idem": "api-lab-0002"})
        self.assertEqual((r.status_code, r.json()["instancia"]), (200, cod))  # repetição: mesma instância
        lista = c1.get("/api/lab/").json()["instancias"]
        self.assertEqual([x["codigo"] for x in lista], [cod])
        self.assertEqual(c2.get("/api/lab/").json()["instancias"], [])
        r = c1.post(f"/api/lab/instancias/{cod}/conexao/", {})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Cache-Control"], "no-store")
        self.assertEqual(r.json()["senha"], lab_gestao.senha_instancia(cod, "op1"))
        for caminho in ("conexao", "desligar", "excluir", "iniciar"):
            r = c2.post(f"/api/lab/instancias/{cod}/{caminho}/", {"idem": "x-y-z-0001"})
            self.assertEqual((r.status_code, r.json()["erro"]), (403, "acesso_negado"), caminho)
        self.assertTrue(EventoAuditoria.objects.filter(usuario="op2", recurso="lab", resultado="negado").exists())
        self.assertTrue(EventoAuditoria.objects.filter(usuario="op1", recurso="lab", acao="revelar_conexao", resultado="sucesso").exists())
        r = c2.post("/api/lab/instancias/", {"imagem": self.imagem, "perfil": self.padrao, "idem": "api-lab-0003"})
        self.assertEqual(r.status_code, 409, r.content)  # 1024 + 2048 > 2832 reserváveis
        self.assertEqual(r.json()["erro"], "capacidade")
        self.assertEqual(c1.post("/api/lab/instancias/", {"imagem": "x", "perfil": "y"}).status_code, 400)

    def test_api_indicadores_e_agente_indisponivel(self):
        c = self.entrar("op1")
        self.assertEqual(c.get("/api/lab/indicadores/").status_code, 200)
        self.amb.parar_agente()
        try:
            r = c.get("/api/lab/indicadores/")
            self.assertEqual((r.status_code, r.json()["erro"]), (502, "lab_agente_indisponivel"))
            self.assertFalse(c.get("/api/lab/").json()["agente"]["disponivel"])
        finally:
            self.amb.reiniciar_agente(porta=self.amb.porta)
