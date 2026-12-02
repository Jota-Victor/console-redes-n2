"""Testes da trilha de auditoria. Execução: bin/manage test painel"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, connection, transaction
from django.test import TestCase

from painel.auditoria import sanitizar
from painel.models import EventoAuditoria

SENHA = "Senha-Forte-123"


def criar(nome, perfil, superuser=False):
    User = get_user_model()
    u = (User.objects.create_superuser if superuser else User.objects.create_user)(nome, password=SENHA)
    if perfil:
        u.groups.add(Group.objects.get_or_create(name=perfil)[0])
    return u


class AuditoriaTestes(TestCase):
    def setUp(self):
        self.adm = criar("adm", "administrador", superuser=True)
        self.op = criar("op1", "operador")
        self.lei = criar("lei1", "leitor")

    def entrar(self, nome):
        self.assertTrue(self.client.login(username=nome, password=SENHA))
        EventoAuditoria.objects.all()  # login via client.login não passa pela view

    # --- sessão ---------------------------------------------------------------
    def test_login_logout_e_falha_sao_registrados(self):
        self.client.post("/login/", {"username": "op1", "password": SENHA})
        e = EventoAuditoria.objects.get(recurso="sessao", acao="login", resultado="sucesso")
        self.assertEqual((e.usuario, e.perfil), ("op1", "operador"))
        self.assertRegex(e.correlacao, r"^[0-9a-f]{32}$")
        self.client.post("/sair/")
        self.assertTrue(EventoAuditoria.objects.filter(acao="logout", usuario="op1").exists())
        self.client.post("/login/", {"username": "op1", "password": "errada-errada"})
        f = EventoAuditoria.objects.get(acao="login", resultado="falha")
        self.assertEqual(f.usuario, "op1")

    def test_senha_nunca_vai_para_a_trilha(self):
        self.client.post("/login/", {"username": "op1", "password": "SegredoUnico-999"})
        self.client.post("/login/", {"username": "SegredoUnico-999 x", "password": "SegredoUnico-999"})
        for e in EventoAuditoria.objects.all():
            self.assertNotIn("SegredoUnico", " ".join(str(v) for v in vars(e).values()))
        self.assertTrue(EventoAuditoria.objects.filter(usuario="(nome inválido)").exists())

    def test_cabecalho_de_correlacao(self):
        r = self.client.get("/login/")
        self.assertRegex(r["X-Correlation-ID"], r"^[0-9a-f]{32}$")

    # --- imutabilidade ----------------------------------------------------------
    def test_orm_recusa_alterar_e_apagar(self):
        e = EventoAuditoria.objects.create(
            usuario="x", perfil="p", recurso="r", acao="a", resultado="sucesso", correlacao="0" * 32
        )
        e.detalhe = "alterado"
        with self.assertRaises(PermissionError):
            e.save()
        with self.assertRaises(PermissionError):
            e.delete()
        with self.assertRaises(PermissionError):
            EventoAuditoria.objects.all().update(usuario="y")
        with self.assertRaises(PermissionError):
            EventoAuditoria.objects.all().delete()

    def test_banco_recusa_update_e_delete(self):
        EventoAuditoria.objects.create(
            usuario="x", perfil="p", recurso="r", acao="a", resultado="sucesso", correlacao="0" * 32
        )
        for sql in ("UPDATE painel_eventoauditoria SET usuario='y'", "DELETE FROM painel_eventoauditoria"):
            with self.assertRaises(DatabaseError), transaction.atomic():
                connection.cursor().execute(sql)
        self.assertEqual(EventoAuditoria.objects.filter(usuario="x").count(), 1)

    def test_sanitizar(self):
        s = sanitizar({"senha": "x", "Token": "y", "nome": "a\nb", "n": 3, "lista": list(range(50))})
        self.assertEqual((s["senha"], s["Token"]), ("***", "***"))
        self.assertEqual(s["nome"], "a b")
        self.assertEqual(len(s["lista"]), 20)

    # --- tela e API --------------------------------------------------------------
    def test_leitor_negado_e_a_recusa_fica_registrada(self):
        self.entrar("lei1")
        self.assertEqual(self.client.get("/api/auditoria/").status_code, 403)
        self.assertEqual(self.client.get("/auditoria/").status_code, 403)
        e = EventoAuditoria.objects.filter(usuario="lei1", resultado="negado")
        self.assertEqual(e.count(), 2)
        self.assertEqual(e.first().recurso, "auditoria")

    def test_sem_sessao_api_retorna_401(self):
        self.assertEqual(self.client.get("/api/auditoria/").status_code, 401)

    def test_operador_ve_so_o_proprio_e_administrador_ve_tudo(self):
        for u in ("op1", "adm", "outro"):
            EventoAuditoria.objects.create(
                usuario=u, perfil="p", recurso="ftp", acao="listar", resultado="sucesso", correlacao="1" * 32
            )
        self.entrar("op1")
        r = self.client.get("/api/auditoria/", {"usuario": "adm"}).json()  # tentativa de ver outro usuário
        self.assertEqual(r["escopo"], "proprio")
        self.assertTrue(r["eventos"] and all(e["usuario"] == "op1" for e in r["eventos"]))
        self.client.logout()
        self.entrar("adm")
        r = self.client.get("/api/auditoria/").json()
        self.assertEqual(r["escopo"], "global")
        self.assertGreaterEqual({e["usuario"] for e in r["eventos"]} & {"op1", "adm", "outro"}, {"op1", "adm", "outro"})

    def test_consulta_de_auditoria_tambem_e_auditada(self):
        self.entrar("adm")
        self.client.get("/api/auditoria/")
        self.assertTrue(
            EventoAuditoria.objects.filter(usuario="adm", recurso="auditoria", acao="consultar").exists()
        )

    def test_paginacao_e_filtros(self):
        for i in range(30):
            EventoAuditoria.objects.create(
                usuario="u", perfil="p", recurso="ftp", acao="listar",
                resultado="falha" if i % 2 else "sucesso", correlacao="2" * 32,
            )
        self.entrar("adm")
        r = self.client.get("/api/auditoria/", {"usuario": "u", "tamanho": 10}).json()
        self.assertEqual((r["total"], r["paginas"], len(r["eventos"])), (30, 3, 10))
        r = self.client.get("/api/auditoria/", {"usuario": "u", "resultado": "falha"}).json()
        self.assertEqual(r["total"], 15)

    def test_filtros_invalidos_retornam_400(self):
        self.entrar("adm")
        for params in ({"resultado": "x"}, {"correlacao": "abc"}, {"de": "31/12/2026"}, {"recurso": "a b"},
                       {"pagina": "z"}):
            self.assertEqual(self.client.get("/api/auditoria/", params).status_code, 400, params)

    # --- ações dos serviços ----------------------------------------------------------
    def test_polling_nao_gera_evento(self):
        self.entrar("adm")
        antes = EventoAuditoria.objects.count()
        with mock.patch("painel.views.metricas.instantaneo", return_value={}):
            self.assertEqual(self.client.get("/api/visao-geral/").status_code, 200)
        self.assertEqual(EventoAuditoria.objects.count(), antes)

    def test_alterar_hostname_registra_antes_e_depois(self):
        self.entrar("adm")
        with mock.patch("painel.views.ssh.hostname_estatico",
                        side_effect=[("debian-servidor", "debian-servidor"), ("teste-n2", "teste-n2")]), \
                mock.patch("painel.views.ssh.executar"):
            r = self.client.post("/api/ssh/hostname/alterar/", {"nome": "teste-n2"})
        self.assertEqual(r.status_code, 200, r.content)
        e = EventoAuditoria.objects.get(recurso="ssh", acao="alterar_hostname")
        self.assertEqual((e.resultado, e.usuario), ("sucesso", "adm"))
        self.assertEqual(e.diferenca, {"hostname": {"de": "debian-servidor", "para": "teste-n2"}})

    def test_operador_sem_permissao_de_hostname_fica_negado_na_trilha(self):
        self.entrar("op1")
        self.assertEqual(self.client.post("/api/ssh/hostname/alterar/", {"nome": "x"}).status_code, 403)
        e = EventoAuditoria.objects.get(usuario="op1", recurso="ssh", acao="alterar_hostname")
        self.assertEqual(e.resultado, "negado")

    def test_falha_de_servico_registra_codigo_do_erro(self):
        self.entrar("adm")
        from painel.integracao.erros import ErroConsole

        with mock.patch("painel.views.ftp.listar", side_effect=ErroConsole("fora", "ftp_indisponivel")):
            self.assertEqual(self.client.get("/api/arquivos/").status_code, 502)
        e = EventoAuditoria.objects.get(recurso="ftp", acao="listar")
        self.assertEqual(e.resultado, "falha")
        self.assertIn("ftp_indisponivel", e.detalhe)
