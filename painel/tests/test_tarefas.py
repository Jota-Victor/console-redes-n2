"""Testes das tarefas persistentes. Execução: bin/manage test painel"""

from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.utils import timezone

from painel import tarefas
from painel.integracao import operacoes
from painel.integracao.erros import ErroConsole, ResultadoDesconhecido
from painel.models import Tarefa

SENHA = "Senha-Forte-123"


def criar_usuario(nome, perfil, superuser=False):
    User = get_user_model()
    u = (User.objects.create_superuser if superuser else User.objects.create_user)(nome, password=SENHA)
    u.groups.add(Group.objects.get_or_create(name=perfil)[0])
    return u


@override_settings(TAREFAS_EM_SEGUNDO_PLANO=False)
class NucleoDeTarefasTestes(TestCase):
    def test_ciclo_completo_e_duracao(self):
        t, criada = tarefas.criar("ana", "servico.reiniciar", "apache", "teste")
        self.assertTrue(criada)
        self.assertEqual(t.estado, "solicitada")
        tarefas.iniciar(t)
        tarefas.encerrar(t, "concluida", "ok")
        t.refresh_from_db()
        self.assertEqual(t.estado, "concluida")
        self.assertIsNotNone(t.iniciada_em)
        self.assertIsNotNone(t.duracao_ms)

    def test_transicoes_invalidas(self):
        t, _ = tarefas.criar("ana", "x", "r")
        with self.assertRaises(tarefas.TransicaoInvalida):
            tarefas.encerrar(t, "concluida")  # não pode concluir sem executar
        tarefas.iniciar(t)
        tarefas.encerrar(t, "falha", "erro")
        with self.assertRaises(tarefas.TransicaoInvalida):
            tarefas.encerrar(t, "concluida")  # estado final não volta atrás

    def test_resultado_desconhecido_so_vira_final_apos_reconciliar(self):
        t, _ = tarefas.criar("ana", "x", "r")
        tarefas.iniciar(t)
        tarefas.encerrar(t, "resultado_desconhecido", "timeout")
        tarefas.encerrar(t, "concluida", "reconciliado: serviço ativo")  # permitido: verificação real
        self.assertEqual(t.estado, "concluida")

    def test_recurso_exclusivo_recusa_segunda_tarefa_ativa(self):
        a, _ = tarefas.criar("ana", "servico.reiniciar", "apache", exclusivo=True)
        with self.assertRaises(ErroConsole) as cm:
            tarefas.criar("bia", "servico.parar", "apache", exclusivo=True)
        self.assertEqual(cm.exception.codigo, "ocupado")
        tarefas.criar("bia", "servico.parar", "vsftpd", exclusivo=True)  # outro recurso: livre
        tarefas.iniciar(a)
        tarefas.encerrar(a, "concluida")
        tarefas.criar("bia", "servico.parar", "apache", exclusivo=True)  # liberado após concluir

    @override_settings(TAREFAS_VALIDADE_S=60)
    def test_tarefa_vencida_libera_o_recurso(self):
        velha, _ = tarefas.criar("ana", "x", "apache", exclusivo=True)
        tarefas.iniciar(velha)
        Tarefa.objects.filter(pk=velha.pk).update(solicitada_em=timezone.now() - timedelta(seconds=300))
        tarefas.criar("bia", "x", "apache", exclusivo=True)
        velha.refresh_from_db()
        self.assertEqual(velha.estado, "resultado_desconhecido")

    @override_settings(TAREFAS_MAX_ATIVAS_USUARIO=2)
    def test_limite_de_tarefas_ativas_por_usuario(self):
        tarefas.criar("ana", "x", "r1")
        tarefas.criar("ana", "x", "r2")
        with self.assertRaises(ErroConsole) as cm:
            tarefas.criar("ana", "x", "r3")
        self.assertEqual(cm.exception.codigo, "limite")
        tarefas.criar("bia", "x", "r3")  # o limite é por usuário

    def test_executor_sucesso_falha_desconhecido_e_erro_interno(self):
        casos = {
            "ok": (lambda t: {"detalhe": "feito", "x": 1}, "concluida"),
            "erro": (mock.Mock(side_effect=ErroConsole("nao deu", "x_codigo")), "falha"),
            "timeout": (mock.Mock(side_effect=ResultadoDesconhecido("sem resposta")), "resultado_desconhecido"),
            "bug": (mock.Mock(side_effect=RuntimeError("segredo-interno")), "falha"),
        }
        for nome, (funcao, esperado) in casos.items():
            t, _ = tarefas.solicitar("ana", "teste", f"rec-{nome}", executor=funcao)
            self.assertEqual(t.estado, esperado, nome)
        bug = Tarefa.objects.get(recurso="rec-bug")
        self.assertNotIn("segredo-interno", bug.detalhe)  # erro interno não vaza detalhes
        self.assertEqual(Tarefa.objects.get(recurso="rec-ok").resultado["x"], 1)

    def test_chave_de_idempotencia_evita_repeticao(self):
        chamadas = []
        executor = lambda t: chamadas.append(t.id)  # noqa: E731
        t1, c1 = tarefas.solicitar("ana", "teste", "r", chave="abc", executor=executor)
        t2, c2 = tarefas.solicitar("ana", "teste", "r", chave="abc", executor=executor)
        self.assertEqual((c1, c2, t1.id == t2.id, len(chamadas)), (True, False, True, 1))
        self.assertEqual(Tarefa.objects.count(), 1)

    def test_reconciliacao_na_partida(self):
        a, _ = tarefas.criar("ana", "x", "r1")  # solicitada: nada rodou
        b, _ = tarefas.criar("ana", "x", "r2")
        tarefas.iniciar(b)  # em execução: efeito desconhecido
        c, _ = tarefas.criar("ana", "x", "r3")
        tarefas.iniciar(c)
        tarefas.encerrar(c, "concluida")
        self.assertEqual(tarefas.reconciliar_na_partida(), 2)
        for t in (a, b, c):
            t.refresh_from_db()
        self.assertEqual((a.estado, b.estado, c.estado), ("falha", "resultado_desconhecido", "concluida"))
        self.assertIn("nada foi executado", a.detalhe)
        self.assertIn("verifique", b.detalhe)

    def test_correlacao_acompanha_a_requisicao(self):
        t, _ = tarefas.criar("ana", "x", "r", correlacao="a" * 32)
        self.assertEqual(t.correlacao, "a" * 32)


@override_settings(TAREFAS_EM_SEGUNDO_PLANO=False)
class OperacoesPersistentesTestes(TestCase):
    def test_operacao_vira_tarefa_persistente(self):
        with operacoes.registrar("ana", "ftp.upload", "a.pdf") as op:
            op.atualizar(50, "enviando")
            self.assertEqual(Tarefa.objects.get(pk=op.id).estado, "em_execucao")
        t = Tarefa.objects.get(pk=op.id)
        self.assertEqual((t.estado, t.progresso), ("concluida", 100))
        self.assertEqual(operacoes.recentes("ana")[0]["id"], t.id)
        self.assertEqual(operacoes.recentes("outra"), [])  # cada usuário vê as suas

    def test_falha_e_finalizar_manual(self):
        with self.assertRaises(ErroConsole):
            with operacoes.registrar("ana", "ftp.upload", "b.pdf"):
                raise ErroConsole("tamanho inválido", "tamanho")
        self.assertEqual(Tarefa.objects.get(descricao="b.pdf").estado, "falha")
        with operacoes.registrar("ana", "email.enviar", "c") as op:
            op.finalizar("falha", "cópia em Enviados falhou")
        self.assertEqual(Tarefa.objects.get(descricao="c").estado, "falha")

    def test_excecao_inesperada_nao_vaza_detalhe(self):
        with self.assertRaises(RuntimeError):
            with operacoes.registrar("ana", "x", "d"):
                raise RuntimeError("caminho/secreto")
        t = Tarefa.objects.get(descricao="d")
        self.assertEqual(t.estado, "falha")
        self.assertNotIn("secreto", t.detalhe)


class ApiDeTarefasTestes(TestCase):
    def setUp(self):
        self.adm = criar_usuario("adm", "administrador", superuser=True)
        self.op = criar_usuario("op1", "operador")
        self.t_adm, _ = tarefas.criar("adm", "x", "r1")
        self.t_op, _ = tarefas.criar("op1", "x", "r2")

    def test_sem_sessao_401(self):
        self.assertEqual(self.client.get("/api/tarefas/").status_code, 401)

    def test_operador_ve_so_as_proprias_e_admin_ve_todas(self):
        self.client.login(username="op1", password=SENHA)
        ids = {t["id"] for t in self.client.get("/api/tarefas/").json()["tarefas"]}
        self.assertEqual(ids, {self.t_op.id})
        self.assertEqual(self.client.get(f"/api/tarefas/{self.t_op.id}/").status_code, 200)
        self.assertEqual(self.client.get(f"/api/tarefas/{self.t_adm.id}/").status_code, 404)
        self.client.logout()
        self.client.login(username="adm", password=SENHA)
        ids = {t["id"] for t in self.client.get("/api/tarefas/").json()["tarefas"]}
        self.assertEqual(ids, {self.t_adm.id, self.t_op.id})

    def test_filtros(self):
        self.client.login(username="adm", password=SENHA)
        self.assertEqual(self.client.get("/api/tarefas/", {"estado": "xx"}).status_code, 400)
        self.assertEqual(self.client.get("/api/tarefas/", {"tipo": "a b"}).status_code, 400)
        self.assertEqual(self.client.get("/api/tarefas/", {"estado": "solicitada"}).json()["total"], 2)

    def test_hostname_concorrente_retorna_409(self):
        Tarefa.objects.create(usuario="outro", tipo="ssh.hostname", recurso="ssh-hostname",
                              exclusivo=True, estado="em_execucao")
        self.client.login(username="adm", password=SENHA)
        with mock.patch("painel.views.ssh.hostname_estatico", return_value=("debian-servidor", "x")), \
                mock.patch("painel.views.ssh.executar"):
            r = self.client.post("/api/ssh/hostname/alterar/", {"nome": "teste-n2"})
        self.assertEqual(r.status_code, 409, r.content)
        self.assertEqual(r.json()["erro"], "ocupado")
