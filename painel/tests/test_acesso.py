"""Testes de limite de login, expiração de sessão e gestão de usuários."""

import time
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from painel import limite_login
from painel.models import ContaAutorizada, EventoAuditoria, TentativaLogin

SENHA = "Senha-Forte-123"
ORIGEM = {"REMOTE_ADDR": "10.1.1.1"}


class Base(TestCase):
    def setUp(self):
        call_command("criar_perfis", verbosity=0)
        User = get_user_model()
        self.adm = User.objects.create_superuser("adm", password=SENHA)
        self.adm2 = User.objects.create_user("adm2", password=SENHA)
        self.adm2.groups.add(Group.objects.get(name="administrador"))
        self.op = User.objects.create_user("op1", password=SENHA)
        self.op.groups.add(Group.objects.get(name="operador"))
        self.lei = User.objects.create_user("lei1", password=SENHA)
        self.lei.groups.add(Group.objects.get(name="leitor"))

    def entrar(self, nome, senha=SENHA, **extra):
        return self.client.post("/login/", {"username": nome, "password": senha}, **extra)

    def sessao(self):
        s = self.client.session
        return s


class LimiteDeLoginTestes(Base):
    def falhar(self, vezes, nome="op1", **extra):
        for _ in range(vezes):
            r = self.entrar(nome, "errada-errada", **extra)
        return r

    def test_bloqueia_apos_cinco_falhas_mesmo_com_a_senha_certa(self):
        self.falhar(5, **ORIGEM)
        r = self.entrar("op1", SENHA, **ORIGEM)
        self.assertEqual(r.status_code, 429)
        self.assertContains(r, "Muitas tentativas", status_code=429)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(EventoAuditoria.objects.filter(acao="bloquear", usuario="op1").exists())
        self.assertTrue(EventoAuditoria.objects.filter(acao="login", resultado="negado", usuario="op1").exists())

    def test_quatro_falhas_ainda_permitem_entrar_e_zeram_o_contador(self):
        self.falhar(4, **ORIGEM)
        self.assertEqual(self.entrar("op1", SENHA, **ORIGEM).status_code, 302)
        self.assertEqual(TentativaLogin.objects.filter(chave__startswith="u:op1|").count(), 0)

    def test_usuario_inexistente_tem_a_mesma_resposta(self):
        r1 = self.falhar(5, "fantasma", **ORIGEM)
        r2 = self.entrar("fantasma", SENHA, **ORIGEM)
        self.assertEqual(r2.status_code, 429)
        self.assertNotIn(b"fantasma", r2.content)  # sem eco do nome nem pista de existência
        self.assertEqual(r1.status_code, 200)

    def test_outra_origem_nao_e_afetada_pelo_bloqueio_do_usuario(self):
        self.falhar(5, **ORIGEM)
        self.assertEqual(self.entrar("op1", SENHA, REMOTE_ADDR="10.2.2.2").status_code, 302)

    def test_limite_por_origem_vale_para_varios_nomes(self):
        for i in range(20):
            self.entrar(f"nome{i}", "errada-errada", **ORIGEM)
        self.assertEqual(self.entrar("op1", SENHA, **ORIGEM).status_code, 429)

    def test_bloqueio_acaba_com_o_tempo(self):
        self.falhar(5, **ORIGEM)
        TentativaLogin.objects.update(bloqueado_ate=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.entrar("op1", SENHA, **ORIGEM).status_code, 302)

    def test_janela_antiga_nao_acumula(self):
        self.falhar(4, **ORIGEM)
        TentativaLogin.objects.update(primeira_em=timezone.now() - timedelta(hours=1))
        self.falhar(4, **ORIGEM)  # a janela venceu: recomeça em 1, não chega a 5
        self.assertEqual(self.entrar("op1", SENHA, **ORIGEM).status_code, 302)

    def test_mensagem_de_erro_nao_revela_se_o_usuario_existe(self):
        a = self.entrar("op1", "errada-errada", **ORIGEM)
        b = self.entrar("fantasma", "errada-errada", **ORIGEM)
        self.assertEqual((a.status_code, b.status_code), (200, 200))
        for r in (a, b):
            self.assertContains(r, "Usuário ou senha inválidos")


@override_settings(SESSAO_OCIOSA_S=60, SESSAO_ABSOLUTA_S=600)
class SessaoTestes(Base):
    def atrasar(self, **chaves):
        s = self.client.session
        for k, segundos in chaves.items():
            s[k] = time.time() - segundos
        s.save()

    def test_inatividade_expira_a_sessao_e_nao_executa_a_acao(self):
        self.client.login(username="adm", password=SENHA)
        self.atrasar(sessao_atividade=120)
        with mock.patch("painel.views.ssh.executar") as ssh:
            r = self.client.post("/api/ssh/hostname/alterar/", {"nome": "x"})
        self.assertEqual((r.status_code, r.json()["erro"]), (401, "sessao_expirada"))
        ssh.assert_not_called()
        self.assertTrue(EventoAuditoria.objects.filter(acao="expirar", usuario="adm").exists())
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_pagina_expirada_volta_ao_login_com_aviso(self):
        self.client.login(username="adm", password=SENHA)
        self.atrasar(sessao_atividade=120)
        r = self.client.get("/servicos/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login/", r["Location"])
        self.assertIn("expirada=1", r["Location"])

    def test_tempo_maximo_absoluto_expira_mesmo_com_atividade(self):
        self.client.login(username="adm", password=SENHA)
        self.atrasar(sessao_inicio=700)  # atividade recente, mas a sessão passou do teto
        self.assertEqual(self.client.get("/api/auditoria/").status_code, 401)
        self.assertIn("tempo máximo", EventoAuditoria.objects.get(acao="expirar").detalhe)

    def test_acao_do_usuario_renova_a_inatividade(self):
        self.client.login(username="adm", password=SENHA)
        self.atrasar(sessao_atividade=50)
        self.assertEqual(self.client.get("/api/auditoria/").status_code, 200)
        self.assertLess(time.time() - self.client.session["sessao_atividade"], 5)

    def test_atualizacao_automatica_nao_renova(self):
        self.client.login(username="adm", password=SENHA)
        self.atrasar(sessao_atividade=50)
        with mock.patch("painel.views.metricas.instantaneo", return_value={}):
            self.assertEqual(self.client.get("/api/visao-geral/").status_code, 200)
        self.assertGreater(time.time() - self.client.session["sessao_atividade"], 45)  # continua velha
        self.atrasar(sessao_atividade=120)
        with mock.patch("painel.views.metricas.instantaneo", return_value={}):
            self.assertEqual(self.client.get("/api/visao-geral/").status_code, 401)

    def test_logout_invalida_o_cookie_antigo(self):
        self.entrar("adm")
        cookie = self.client.cookies["sessionid"].value
        self.client.post("/sair/")
        self.client.cookies["sessionid"] = cookie  # reapresenta o cookie antigo
        self.assertEqual(self.client.get("/api/auditoria/").status_code, 401)


class UsuariosTestes(Base):
    def setUp(self):
        super().setUp()
        self.client.login(username="adm", password=SENHA)

    def criar(self, **kw):
        dados = {"username": "novo1", "perfil": "operador", "senha": "Outra-Senha-456"}
        dados.update(kw)
        return self.client.post("/api/usuarios/novo/", dados)

    def alterar(self, uid, acao, valor=""):
        return self.client.post(f"/api/usuarios/{uid}/", {"acao": acao, "valor": valor})

    def test_somente_administrador_acessa(self):
        for nome in ("op1", "lei1"):
            self.client.logout()
            self.client.login(username=nome, password=SENHA)
            self.assertEqual(self.client.get("/api/usuarios/").status_code, 403, nome)
            self.assertEqual(self.criar(username="x" + nome).status_code, 403)
            self.assertEqual(self.client.get("/usuarios/").status_code, 403)
        self.assertFalse(get_user_model().objects.filter(username__startswith="xop").exists())
        self.assertTrue(EventoAuditoria.objects.filter(usuario="op1", recurso="usuarios", resultado="negado").exists())

    def test_administrador_group_tambem_acessa(self):
        self.client.logout()
        self.client.login(username="adm2", password=SENHA)
        self.assertEqual(self.client.get("/api/usuarios/").status_code, 200)

    def test_criar_usuario_com_perfil_e_conta(self):
        with override_settings(CONTAS_EMAIL={"aluno": {}, "suporte": {}}):
            r = self.client.post("/api/usuarios/novo/", {"username": "novo1", "perfil": "operador",
                                                         "senha": "Outra-Senha-456", "contas": ["aluno"]})
        self.assertEqual(r.status_code, 201, r.content)
        u = get_user_model().objects.get(username="novo1")
        self.assertEqual(u.contas_email.get().conta, "aluno")
        self.assertTrue(u.check_password("Outra-Senha-456"))
        self.assertNotEqual(u.password, "Outra-Senha-456")  # guardada com hash
        self.assertTrue(u.password.startswith("pbkdf2_"))
        self.client.logout()
        self.assertEqual(self.entrar("novo1", "Outra-Senha-456").status_code, 302)

    def test_validacoes_na_criacao(self):
        casos = (({"username": "ab"}, "usuario_invalido"), ({"username": "com espaco"}, "usuario_invalido"),
                 ({"perfil": "root"}, "perfil_invalido"), ({"senha": "123"}, "senha_fraca"),
                 ({"senha": "12345678"}, "senha_fraca"), ({"senha": "password"}, "senha_fraca"),
                 ({"username": "op1"}, "usuario_existe"), ({"username": "OP1"}, "usuario_existe"),
                 ({"contas": ["inexistente"]}, "conta_invalida"))
        for extra, codigo in casos:
            dados = {"username": "novo1", "perfil": "operador", "senha": "Outra-Senha-456"}
            dados.update(extra)
            r = self.client.post("/api/usuarios/novo/", dados)
            self.assertEqual(r.json()["erro"], codigo, extra)
        self.assertFalse(get_user_model().objects.filter(username="novo1").exists())

    def test_alterar_perfil_audita_o_antes_e_depois(self):
        r = self.alterar(self.op.id, "perfil", "leitor")
        self.assertEqual((r.status_code, r.json()["perfil"]), (200, "leitor"), r.content)
        e = EventoAuditoria.objects.filter(recurso="usuarios", acao="alterar").first()
        self.assertEqual(e.diferenca, {"perfil": {"de": "operador", "para": "leitor"}})
        self.assertEqual(self.alterar(self.op.id, "perfil", "root").json()["erro"], "perfil_invalido")

    def test_salvaguardas_contra_trancar_o_sistema(self):
        self.assertEqual(self.alterar(self.adm.id, "perfil", "leitor").json()["erro"], "proprio_usuario")
        self.assertEqual(self.alterar(self.adm.id, "ativo", "0").status_code, 403)
        self.client.logout()
        self.client.login(username="adm2", password=SENHA)
        self.assertEqual(self.alterar(self.adm.id, "ativo", "0").json()["erro"], "protegido")  # superusuário
        self.assertEqual(self.alterar(self.adm.id, "senha", "Nova-Senha-789").json()["erro"], "protegido")
        self.assertTrue(get_user_model().objects.get(username="adm").is_active)

    def test_desativar_encerra_o_acesso_e_reativar_devolve(self):
        outro, anonimo = type(self.client)(), type(self.client)()
        outro.login(username="op1", password=SENHA)
        self.assertEqual(outro.get("/api/auditoria/").status_code, 200)
        self.alterar(self.op.id, "ativo", "0")
        self.assertEqual(outro.get("/api/auditoria/").status_code, 401)  # a sessão aberta deixa de valer
        r = anonimo.post("/login/", {"username": "op1", "password": SENHA})
        self.assertEqual(r.status_code, 200)  # e não entra de novo
        self.alterar(self.op.id, "ativo", "1")
        r = type(self.client)().post("/login/", {"username": "op1", "password": SENHA})
        self.assertEqual(r.status_code, 302)

    def test_redefinir_senha_troca_a_senha_e_derruba_sessoes(self):
        outro = type(self.client)()
        outro.login(username="op1", password=SENHA)
        r = self.alterar(self.op.id, "senha", "Nova-Senha-789")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(outro.get("/api/auditoria/").status_code, 401)
        self.client.logout()
        self.assertEqual(self.entrar("op1", SENHA).status_code, 200)  # a antiga não vale mais
        self.assertEqual(self.entrar("op1", "Nova-Senha-789").status_code, 302)

    def test_senha_fraca_na_redefinicao_e_recusada(self):
        self.assertEqual(self.alterar(self.op.id, "senha", "123").json()["erro"], "senha_fraca")
        self.assertTrue(get_user_model().objects.get(username="op1").check_password(SENHA))

    def test_senhas_nunca_aparecem_na_auditoria(self):
        self.criar(senha="Senha-Secreta-Unica-1")
        self.alterar(self.op.id, "senha", "Outra-Secreta-Unica-2")
        for e in EventoAuditoria.objects.all():
            texto = " ".join(str(v) for v in vars(e).values())
            self.assertNotIn("Secreta-Unica", texto)

    def test_contas_de_email_atribuidas(self):
        with override_settings(CONTAS_EMAIL={"aluno": {}, "suporte": {}}):
            self.assertEqual(self.alterar(self.op.id, "contas", "aluno,suporte").status_code, 200)
            self.assertEqual(sorted(c.conta for c in ContaAutorizada.objects.filter(usuario=self.op)), ["aluno", "suporte"])
            self.alterar(self.op.id, "contas", "aluno")
            self.assertEqual(ContaAutorizada.objects.filter(usuario=self.op).count(), 1)
            self.assertEqual(self.alterar(self.op.id, "contas", "outra").json()["erro"], "conta_invalida")

    def test_desbloquear_login(self):
        anonimo = type(self.client)()  # quem erra a senha ainda não está logado
        for _ in range(5):
            anonimo.post("/login/", {"username": "op1", "password": "errada-errada"}, **ORIGEM)
        self.assertTrue(limite_login.usuario_bloqueado("op1"))
        lista = self.client.get("/api/usuarios/").json()["usuarios"]
        self.assertTrue(next(u for u in lista if u["username"] == "op1")["bloqueado"])
        self.alterar(self.op.id, "desbloquear")
        self.assertFalse(limite_login.usuario_bloqueado("op1"))

    def test_acao_invalida_e_usuario_inexistente(self):
        self.assertEqual(self.alterar(self.op.id, "apagar").status_code, 400)
        self.assertEqual(self.alterar(99999, "ativo", "0").status_code, 404)
        self.assertEqual(self.client.get(f"/api/usuarios/{self.op.id}/").status_code, 405)

    def test_pagina_de_usuarios_renderiza(self):
        r = self.client.get("/usuarios/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Novo usuário")
