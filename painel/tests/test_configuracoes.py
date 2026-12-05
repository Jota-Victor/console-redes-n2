"""Testes das configurações versionadas: agente (arquivos e comandos de mentira) e console."""

import json
import os
import stat
import tempfile
import threading
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings

from agente import console_agente as ag
from painel import configuracoes, operacao_servicos, tarefas
from painel.integracao import agente
from painel.integracao.erros import ErroConsole
from painel.models import ConfiguracaoVersao, EventoAuditoria, Tarefa

SENHA = "Senha-Forte-123"
SSH_ARQ = "etc/ssh/sshd_config.d/05-console-tentativas.conf"
DOVE_ARQ = "etc/dovecot/conf.d/99-console-limites.conf"
VSFTPD = "# vsftpd de teste\nlisten=YES\nmax_clients=2000\nanon_enable=NO\n"
MAIN_CF = "myhostname = teste\nmessage_size_limit = 10240000\nmynetworks = 127.0.0.0/8\n"

SYSTEMCTL = """#!/bin/bash
d="@D@"
case "$1" in
  show) u="$2"; e=$(cat "$d/$u" 2>/dev/null || echo active)
        echo "LoadState=loaded"; echo "ActiveState=$e"; echo "SubState=$e" ;;
  start|restart) echo active > "$d/$2" ;;
  stop) echo inactive > "$d/$2" ;;
  reload) [ -e "$d/falha-reload" ] && { echo "reload falhou" >&2; exit 1; }; exit 0 ;;
esac
"""
SSHD = """#!/bin/bash
d="@D@"; f="@R@/%s"
case "$1" in
  -t) [ -e "$d/invalido-sshd" ] && { echo "sshd: erro de sintaxe" >&2; exit 1; }; exit 0 ;;
  -T) v=$(awk '/^MaxAuthTries/{print $2}' "$f" 2>/dev/null); echo "maxauthtries ${v:-6}" ;;
esac
""" % SSH_ARQ
DOVECONF = """#!/bin/bash
d="@D@"; f="@R@/%s"
case "$1" in
  -n) [ -e "$d/invalido-doveconf" ] && { echo "doveconf: erro" >&2; exit 1; }; exit 0 ;;
  -h) v=$(awk -F' = ' '/^mail_max_userip_connections/{print $2}' "$f" 2>/dev/null); echo "${v:-10}" ;;
esac
""" % DOVE_ARQ
POSTCONF = """#!/bin/bash
f="@R@/etc/postfix/main.cf"
case "$1" in
  -e) k="${2%%=*}"; v="${2#*=}"; grep -v "^$k = " "$f" > "$f.tmp"; echo "$k = $v" >> "$f.tmp"; mv "$f.tmp" "$f" ;;
  -h) awk -F' = ' -v k="$2" '$1==k{print $2}' "$f" | tail -1 ;;
esac
"""
POSTFIX = """#!/bin/bash
d="@D@"
case "$1" in
  check) [ -e "$d/invalido-postfix" ] && { echo "postfix: erro" >&2; exit 1; }; exit 0 ;;
  reload) [ -e "$d/falha-reload" ] && { echo "reload falhou" >&2; exit 1; }; exit 0 ;;
esac
"""


class Ambiente:
    """Agente de verdade, em socket temporário, sobre uma raiz de arquivos e comandos de mentira."""

    def __init__(self):
        self.d = tempfile.mkdtemp(prefix="cfg-")
        self.raiz = os.path.join(self.d, "raiz")
        self.estado = os.path.join(self.d, "estado")
        for pasta in ("etc/ssh/sshd_config.d", "etc/dovecot/conf.d", "etc/postfix", "bin"):
            os.makedirs(os.path.join(self.raiz, pasta) if pasta != "bin" else os.path.join(self.d, "bin"))
        os.makedirs(self.estado)
        self.escrever("etc/vsftpd.conf", VSFTPD)
        self.escrever("etc/postfix/main.cf", MAIN_CF)
        cfg = ag.Configuracao()
        cfg.socket, cfg.raiz, cfg.backups = os.path.join(self.d, "agente.sock"), self.raiz, os.path.join(self.d, "backups")
        cfg.timeout_acao = 5
        for nome, modelo in (("systemctl", SYSTEMCTL), ("sshd", SSHD), ("doveconf", DOVECONF),
                             ("postconf", POSTCONF), ("postfix", POSTFIX)):
            caminho = os.path.join(self.d, "bin", nome)
            with open(caminho, "w") as f:
                f.write(modelo.replace("@D@", self.estado).replace("@R@", self.raiz))
            os.chmod(caminho, os.stat(caminho).st_mode | stat.S_IEXEC)
            cfg.bins[nome] = caminho
            if nome == "systemctl":
                cfg.systemctl = caminho  # status/start/stop usam este campo
        self.sock = cfg.socket
        self.servidor = ag.ServidorAgente(cfg, {os.getuid()})
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()

    def escrever(self, rel, texto):
        with open(os.path.join(self.raiz, rel), "w") as f:
            f.write(texto)

    def ler(self, rel):
        try:
            return open(os.path.join(self.raiz, rel)).read()
        except FileNotFoundError:
            return None

    def marcar(self, nome):
        open(os.path.join(self.estado, nome), "w").close()

    def desmarcar(self, nome):
        try:
            os.unlink(os.path.join(self.estado, nome))
        except FileNotFoundError:
            pass

    def parar(self):
        self.servidor.shutdown()
        self.servidor.server_close()

    def pedir(self, **pedido):
        import socket

        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.sock)
        s.sendall(json.dumps(pedido).encode() + b"\n")
        r = json.loads(s.recv(65536))
        s.close()
        return r


class AgenteDeConfiguracaoTestes(TestCase):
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
        a.escrever("etc/vsftpd.conf", VSFTPD)
        a.escrever("etc/postfix/main.cf", MAIN_CF)
        for rel in (SSH_ARQ, DOVE_ARQ):
            if a.ler(rel) is not None:
                os.unlink(os.path.join(a.raiz, rel))
        for n in ("invalido-sshd", "invalido-doveconf", "invalido-postfix", "falha-reload"):
            a.desmarcar(n)
        self.n = getattr(self, "n", 0)

    def idb(self, nome):
        AgenteDeConfiguracaoTestes.contador = getattr(AgenteDeConfiguracaoTestes, "contador", 0) + 1
        return f"{nome}-{AgenteDeConfiguracaoTestes.contador}"

    def test_ler_valores_em_vigor(self):
        for parametro, esperado in (("vsftpd.max_clients", "2000"), ("postfix.message_size_limit", "10240000"),
                                    ("dovecot.mail_max_userip_connections", "10"), ("ssh.MaxAuthTries", "6")):
            self.assertEqual(self.a.pedir(op="config_ler", parametro=parametro)["dados"]["valor"], esperado)

    def test_vsftpd_troca_so_a_linha_da_chave_e_guarda_copia(self):
        r = self.a.pedir(op="config_aplicar", parametro="vsftpd.max_clients", valor="40", id=self.idb("ftp"))
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.a.ler("etc/vsftpd.conf"), VSFTPD.replace("max_clients=2000", "max_clients=40"))
        self.assertEqual(r["dados"]["valor"], "40")
        copia = os.path.join(self.a.servidor.cfg.backups, "vsftpd.max_clients", r["dados"]["backup_id"], "arquivo.bak")
        self.assertEqual(open(copia).read(), VSFTPD)  # a cópia guarda a versão anterior, inteira

    def test_vsftpd_acrescenta_a_chave_quando_ausente(self):
        self.a.escrever("etc/vsftpd.conf", "listen=YES\n")
        self.a.pedir(op="config_aplicar", parametro="vsftpd.max_clients", valor="5", id=self.idb("ftp"))
        self.assertEqual(self.a.ler("etc/vsftpd.conf"), "listen=YES\nmax_clients=5\n")

    def test_dropin_do_ssh_tem_cabecalho_e_valor(self):
        r = self.a.pedir(op="config_aplicar", parametro="ssh.MaxAuthTries", valor="3", id=self.idb("ssh"))
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.a.ler(SSH_ARQ), ag.CABECALHO + "MaxAuthTries 3\n")
        self.assertEqual(r["dados"]["valor"], "3")

    def test_validacao_recusada_restaura_e_nao_aplica(self):
        self.a.marcar("invalido-sshd")
        r = self.a.pedir(op="config_aplicar", parametro="ssh.MaxAuthTries", valor="3", id=self.idb("ssh"))
        self.assertEqual((r["ok"], r["erro"]), (False, "validacao"))
        self.assertIn("sintaxe", r["mensagem"])
        self.assertIsNone(self.a.ler(SSH_ARQ))  # o arquivo novo foi removido: nada ficou pela metade

    def test_postfix_restaura_o_main_cf_quando_a_validacao_falha(self):
        self.a.marcar("invalido-postfix")
        r = self.a.pedir(op="config_aplicar", parametro="postfix.message_size_limit", valor="20971520",
                         id=self.idb("pf"))
        self.assertEqual(r["erro"], "validacao")
        self.assertEqual(self.a.ler("etc/postfix/main.cf"), MAIN_CF)

    def test_falha_ao_recarregar_restaura_a_configuracao(self):
        self.a.marcar("falha-reload")
        r = self.a.pedir(op="config_aplicar", parametro="dovecot.mail_max_userip_connections", valor="7",
                         id=self.idb("dc"))
        self.assertEqual(r["erro"], "aplicacao")
        self.assertIsNone(self.a.ler(DOVE_ARQ))

    def test_valores_e_nomes_invalidos_sao_recusados_sem_tocar_em_nada(self):
        casos = (dict(parametro="ssh.MaxAuthTries", valor="0"), dict(parametro="ssh.MaxAuthTries", valor="11"),
                 dict(parametro="ssh.MaxAuthTries", valor="3; reboot"), dict(parametro="ssh.MaxAuthTries", valor=3),
                 dict(parametro="ssh.MaxAuthTries", valor="-1"), dict(parametro="../../etc/passwd", valor="3"),
                 dict(parametro="ssh.PermitRootLogin", valor="1"))
        for c in casos:
            r = self.a.pedir(op="config_aplicar", id=self.idb("x"), **c)
            self.assertFalse(r["ok"], c)
            self.assertIn(r["erro"], ("valor_invalido", "parametro_invalido"), c)
        self.assertIsNone(self.a.ler(SSH_ARQ))
        r = self.a.pedir(op="config_aplicar", parametro="ssh.MaxAuthTries", valor="3", id="../fuga")
        self.assertEqual(r["erro"], "id_invalido")

    def test_restaurar_volta_ao_arquivo_anterior(self):
        id_ = self.idb("rest")
        self.a.pedir(op="config_aplicar", parametro="postfix.message_size_limit", valor="20971520", id=id_)
        self.assertIn("20971520", self.a.ler("etc/postfix/main.cf"))
        r = self.a.pedir(op="config_restaurar", parametro="postfix.message_size_limit", id=id_)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.a.ler("etc/postfix/main.cf"), MAIN_CF)
        # cópia que não existia: restaurar apaga o arquivo criado
        id2 = self.idb("rest")
        self.a.pedir(op="config_aplicar", parametro="ssh.MaxAuthTries", valor="2", id=id2)
        self.assertTrue(self.a.pedir(op="config_restaurar", parametro="ssh.MaxAuthTries", id=id2)["ok"])
        self.assertIsNone(self.a.ler(SSH_ARQ))
        self.assertEqual(self.a.pedir(op="config_restaurar", parametro="ssh.MaxAuthTries", id="inexistente")["erro"], "interno")


@override_settings(TAREFAS_EM_SEGUNDO_PLANO=False)
class ConfiguracoesDoConsoleTestes(TestCase):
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
        a.escrever("etc/vsftpd.conf", VSFTPD)
        a.escrever("etc/postfix/main.cf", MAIN_CF)
        for rel in (SSH_ARQ, DOVE_ARQ):
            if a.ler(rel) is not None:
                os.unlink(os.path.join(a.raiz, rel))
        for n in ("invalido-sshd", "invalido-doveconf", "invalido-postfix", "falha-reload"):
            a.desmarcar(n)
        cfg = override_settings(AGENTE={"socket": a.sock, "timeout": 3, "timeout_acao": 5})
        cfg.enable()
        self.addCleanup(cfg.disable)
        self.porta_ok = {"ok": True, "ms": 1, "banner": "x"}
        self.p_porta = mock.patch("painel.operacao_servicos.servicos.teste_protocolo", side_effect=lambda *a, **k: self.porta_ok)
        self.p_ssh = mock.patch("painel.configuracoes.ssh.executar", return_value={"usuario": "consolesvc"})
        for p in (self.p_porta, self.p_ssh, mock.patch("painel.operacao_servicos.PRAZO_ESTADO_S", 1),
                  mock.patch("painel.operacao_servicos.PRAZO_PORTA_S", 0),
                  mock.patch("painel.operacao_servicos.time.sleep")):
            p.start()
            self.addCleanup(p.stop)
        call_command("criar_perfis", verbosity=0)
        User = get_user_model()
        self.adm = User.objects.create_superuser("adm", password=SENHA)
        self.adm.groups.add(Group.objects.get(name="administrador"))
        self.op = User.objects.create_user("op1", password=SENHA)
        self.op.groups.add(Group.objects.get(name="operador"))
        self.lei = User.objects.create_user("lei1", password=SENHA)
        self.lei.groups.add(Group.objects.get(name="leitor"))

    def alterar(self, parametro, valor, **kw):
        t, _ = configuracoes.solicitar(self.adm, "administrador", parametro, valor, **kw)
        return t

    def versoes(self, parametro):
        return {v.versao: v for v in ConfiguracaoVersao.objects.filter(parametro=parametro)}

    # --- fluxo feliz --------------------------------------------------------------------------
    def test_primeira_alteracao_cria_a_versao_original_e_a_nova(self):
        t = self.alterar("ssh.MaxAuthTries", "3")
        self.assertEqual(t.estado, "concluida", t.detalhe)
        v = self.versoes("ssh.MaxAuthTries")
        self.assertEqual((v[1].valor, v[1].estado, v[1].origem), ("6", "anterior", "original"))
        self.assertEqual((v[2].valor, v[2].estado, v[2].origem, v[2].autor), ("3", "atual", "alteracao", "adm"))
        self.assertEqual(self.a.pedir(op="config_ler", parametro="ssh.MaxAuthTries")["dados"]["valor"], "3")
        e = EventoAuditoria.objects.get(recurso="configuracao", acao="alterar")
        self.assertEqual((e.resultado, e.usuario), ("sucesso", "adm"))
        self.assertEqual(e.diferenca, {"ssh.MaxAuthTries": {"de": "6", "para": "3"}})
        self.assertTrue(configuracoes.ssh.executar.called)  # nova conexão SSH testada

    def test_so_existe_uma_versao_atual_por_parametro(self):
        self.alterar("vsftpd.max_clients", "10")
        self.alterar("vsftpd.max_clients", "20")
        self.assertEqual(ConfiguracaoVersao.objects.filter(parametro="vsftpd.max_clients", estado="atual").count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ConfiguracaoVersao.objects.create(parametro="vsftpd.max_clients", servico="vsftpd", versao=99,
                                              valor="1", estado="atual", autor="x")

    # --- alteração recusada ------------------------------------------------------------------
    def test_valor_fora_da_faixa_nao_cria_versao_nem_tarefa(self):
        for valor in ("0", "11", "abc", "3 ", "1e2", "-4", ""):
            if valor == "3 ":
                continue  # espaços nas pontas são aparados
            with self.assertRaises(ErroConsole) as cm:
                configuracoes.solicitar(self.adm, "administrador", "ssh.MaxAuthTries", valor)
            self.assertEqual(cm.exception.codigo, "valor_invalido", valor)
        self.assertEqual(ConfiguracaoVersao.objects.count(), 0)
        self.assertEqual(Tarefa.objects.count(), 0)

    def test_validacao_do_agente_recusa_e_preserva_a_versao_valida(self):
        configuracoes.garantir_base("ssh.MaxAuthTries")
        self.a.marcar("invalido-sshd")
        t = self.alterar("ssh.MaxAuthTries", "3")
        self.assertEqual(t.estado, "falha")
        self.assertIn("continua em vigor", t.detalhe)
        v = self.versoes("ssh.MaxAuthTries")
        self.assertEqual((v[1].estado, v[2].estado), ("atual", "recusada"))
        self.assertIn("sintaxe", v[2].validacao)
        self.assertEqual(self.a.pedir(op="config_ler", parametro="ssh.MaxAuthTries")["dados"]["valor"], "6")

    def test_mesmo_valor_nao_gera_versao(self):
        t = self.alterar("ssh.MaxAuthTries", "6")
        self.assertEqual(t.estado, "falha")
        self.assertIn("já é o da versão", t.detalhe)
        self.assertEqual(len(self.versoes("ssh.MaxAuthTries")), 1)

    # --- verificação e reversão automática ----------------------------------------------------
    def test_verificacao_que_falha_reverte_automaticamente(self):
        self.porta_ok = {"ok": False, "ms": None, "banner": ""}
        t = self.alterar("dovecot.mail_max_userip_connections", "7")
        self.assertEqual(t.estado, "falha")
        self.assertIn("restaurada automaticamente", t.detalhe)
        v = self.versoes("dovecot.mail_max_userip_connections")
        self.assertEqual((v[1].estado, v[2].estado), ("atual", "revertida"))
        self.assertEqual(self.a.pedir(op="config_ler", parametro="dovecot.mail_max_userip_connections")["dados"]["valor"], "10")

    def test_nova_conexao_ssh_que_falha_reverte(self):
        configuracoes.ssh.executar.side_effect = ErroConsole("sem conexão", "ssh_indisponivel")
        t = self.alterar("ssh.MaxAuthTries", "2")
        self.assertEqual(t.estado, "falha")
        self.assertIn("nova conexão SSH falhou", t.detalhe)
        self.assertEqual(self.versoes("ssh.MaxAuthTries")[2].estado, "revertida")
        self.assertEqual(self.a.pedir(op="config_ler", parametro="ssh.MaxAuthTries")["dados"]["valor"], "6")

    # --- restauração --------------------------------------------------------------------------
    def test_restaurar_versao_antiga_cria_nova_versao(self):
        self.alterar("postfix.message_size_limit", "20971520")
        t, _ = configuracoes.solicitar_restauracao(self.adm, "administrador", "postfix.message_size_limit", 1)
        self.assertEqual(t.estado, "concluida", t.detalhe)
        v = self.versoes("postfix.message_size_limit")
        self.assertEqual((v[3].estado, v[3].origem, v[3].restaura_versao, v[3].valor), ("atual", "restauracao", 1, "10240000"))
        self.assertEqual(v[2].estado, "anterior")
        self.assertEqual(self.a.ler("etc/postfix/main.cf").count("message_size_limit"), 1)

    def test_restaurar_a_versao_original_do_vsftpd_valor_padrao_2000(self):
        # regressão: o valor original (2000, padrão do vsftpd) precisa estar dentro da faixa editável
        self.alterar("vsftpd.max_clients", "50")
        self.assertIn("max_clients=50", self.a.ler("etc/vsftpd.conf"))
        t, _ = configuracoes.solicitar_restauracao(self.adm, "administrador", "vsftpd.max_clients", 1)
        self.assertEqual(t.estado, "concluida", t.detalhe)
        self.assertIn("max_clients=2000", self.a.ler("etc/vsftpd.conf"))
        self.assertEqual(self.versoes("vsftpd.max_clients")[3].valor, "2000")

    def test_valores_originais_de_todos_os_parametros_cabem_na_faixa(self):
        for parametro, original in (("vsftpd.max_clients", 2000), ("postfix.message_size_limit", 10240000),
                                    ("dovecot.mail_max_userip_connections", 10), ("ssh.MaxAuthTries", 6)):
            self.assertEqual(configuracoes.validar_valor(parametro, original), original)

    def test_so_restaura_versao_que_ja_esteve_em_vigor(self):
        configuracoes.garantir_base("ssh.MaxAuthTries")
        self.a.marcar("invalido-sshd")
        self.alterar("ssh.MaxAuthTries", "3")  # v2 recusada
        with self.assertRaises(ErroConsole) as cm:
            configuracoes.solicitar_restauracao(self.adm, "administrador", "ssh.MaxAuthTries", 2)
        self.assertEqual(cm.exception.codigo, "versao_invalida")

    # --- reconciliação ------------------------------------------------------------------------
    def test_reconciliar_versao_incerta_cujo_valor_esta_em_vigor(self):
        configuracoes.garantir_base("vsftpd.max_clients")
        self.a.pedir(op="config_aplicar", parametro="vsftpd.max_clients", valor="33", id="manual-1")
        t, _ = tarefas.criar("adm", "config.alterar", "servico:vsftpd", "x",
                             {"parametro": "vsftpd.max_clients", "valor": "33", "perfil": "administrador"})
        tarefas.iniciar(t)
        ConfiguracaoVersao.objects.create(parametro="vsftpd.max_clients", servico="vsftpd", versao=2, valor="33",
                                          estado="incerta", autor="adm", tarefa_id=t.id)
        tarefas.encerrar(t, "resultado_desconhecido", "timeout")
        operacao_servicos.reconciliar(t)
        self.assertEqual(t.estado, "concluida")
        v = self.versoes("vsftpd.max_clients")
        self.assertEqual((v[1].estado, v[2].estado), ("anterior", "atual"))

    # --- API e permissões ---------------------------------------------------------------------
    def test_api_somente_administrador_altera(self):
        for nome in ("op1", "lei1"):
            self.client.login(username=nome, password=SENHA)
            r = self.client.post("/api/configuracao/ssh.MaxAuthTries/", {"valor": "3"})
            self.assertEqual(r.status_code, 403, nome)
            self.assertEqual(self.client.post("/api/configuracao/ssh.MaxAuthTries/restaurar/", {"versao": "1"}).status_code, 403)
            self.assertEqual(self.client.get("/api/configuracoes/ssh/").status_code, 200)  # consultar todos podem
            self.client.logout()
        self.assertTrue(EventoAuditoria.objects.filter(usuario="op1", recurso="configuracao", resultado="negado").exists())
        self.assertEqual(self.a.pedir(op="config_ler", parametro="ssh.MaxAuthTries")["dados"]["valor"], "6")

    def test_api_alterar_listar_e_restaurar(self):
        self.client.login(username="adm", password=SENHA)
        r = self.client.post("/api/configuracao/ssh.MaxAuthTries/", {"valor": "4"})
        self.assertEqual((r.status_code, r.json()["estado"]), (202, "concluida"), r.content)
        lista = self.client.get("/api/configuracoes/ssh/").json()["itens"][0]
        self.assertEqual((lista["valor_efetivo"], lista["versao_atual"], len(lista["historico"])), ("4", 2, 2))
        r = self.client.post("/api/configuracao/ssh.MaxAuthTries/restaurar/", {"versao": "1"})
        self.assertEqual((r.status_code, r.json()["estado"]), (202, "concluida"), r.content)
        self.assertEqual(self.client.get("/api/configuracoes/ssh/").json()["itens"][0]["valor_efetivo"], "6")

    def test_api_erros(self):
        self.client.login(username="adm", password=SENHA)
        self.assertEqual(self.client.post("/api/configuracao/ssh.MaxAuthTries/", {"valor": "99"}).status_code, 400)
        self.assertEqual(self.client.post("/api/configuracao/ssh.PermitRootLogin/", {"valor": "1"}).status_code, 404)
        self.assertEqual(self.client.post("/api/configuracao/ssh.MaxAuthTries/restaurar/", {"versao": "x"}).status_code, 400)
        self.assertEqual(self.client.get("/api/configuracoes/dns/").status_code, 404)
        self.assertEqual(self.client.get("/api/configuracao/ssh.MaxAuthTries/").status_code, 405)

    def test_api_idempotencia_e_concorrencia_com_acao_de_servico(self):
        self.client.login(username="adm", password=SENHA)
        r1 = self.client.post("/api/configuracao/vsftpd.max_clients/", {"valor": "12", "idem": "idem12345678"})
        r2 = self.client.post("/api/configuracao/vsftpd.max_clients/", {"valor": "12", "idem": "idem12345678"})
        self.assertEqual((r1.status_code, r2.status_code, r1.json()["id"] == r2.json()["id"]), (202, 200, True))
        Tarefa.objects.create(usuario="outro", tipo="servico.parar", recurso="servico:vsftpd", exclusivo=True,
                              estado="em_execucao")
        r3 = self.client.post("/api/configuracao/vsftpd.max_clients/", {"valor": "13"})
        self.assertEqual((r3.status_code, r3.json()["erro"]), (409, "ocupado"))

    def test_agente_indisponivel_nao_altera_nada(self):
        with override_settings(AGENTE={"socket": "/tmp/nao-existe.sock", "timeout": 1, "timeout_acao": 1}):
            t = self.alterar("ssh.MaxAuthTries", "3")
            self.assertEqual(t.estado, "falha")
            self.assertEqual(ConfiguracaoVersao.objects.count(), 0)
        self.assertIsNone(self.a.ler(SSH_ARQ))
