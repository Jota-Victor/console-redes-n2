"""tools/verificar_lab.py executado DE VERDADE contra o console (servidor HTTP real) com o agente do host e o VBoxManage simulados.

Prova que o script de aceitação (T-VDI-02, T-VDI-04, T-SEG) faz o que o guia promete: mesma chave => mesma instância, cota,
isolamento entre usuários, senha só para o dono, leitor recusado — e que não imprime senha.
"""

import os
import subprocess
import sys
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import LiveServerTestCase, SimpleTestCase, override_settings

from painel import lab_gestao
from painel.models import InstanciaLab
from painel.integracao import labagente
from painel.tests.ambiente_lab import SEGREDO, AmbienteLab
from painel.tests.ambiente_rede import AmbienteRede
from painel.tests.test_lab import SENHA, SONDA_REAL

import lab_agent  # noqa: E402  (o caminho foi acrescentado por ambiente_lab)

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "..", "tools", "verificar_lab.py")


class VerificarLabTestes(LiveServerTestCase):
    """Servidor HTTP real: exige TransactionTestCase, cujo `flush` final é barrado de propósito pelo gatilho que torna a
    auditoria somente de anexação. O banco de teste é descartado ao fim da execução, então o `flush` é dispensado aqui
    e os dados são recriados de forma idempotente (nenhuma outra classe transacional compartilha este banco)."""

    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        cls.rede = AmbienteRede()
        cls.amb = AmbienteLab(cls.rede.raiz + "/var/lib/kea/kea-leases4.csv")
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.amb.parar()
        cls.rede.parar()

    def setUp(self):
        amb = self.amb
        amb.zerar()
        amb.reiniciar_agente(porta=amb.porta)
        self.rede.zerar()
        lab = {**settings.LAB, "agente_url": amb.url, "segredo": SEGREDO, "timeout_s": 5, "timeout_acao_s": 8, "prazo_prontidao_s": 3,
               "intervalo_sondagem_s": 0.05, "prazo_desligar_s": 1, "reserva_host_mib": 7168, "max_instancias": 2, "max_por_usuario": 1}
        sonda = lambda ip, porta=3389, timeout=3: SONDA_REAL("127.0.0.1", amb.rdp.porta, timeout)  # noqa: E731
        for cfg in (override_settings(AGENTE={"socket": self.rede.sock, "timeout": 3, "timeout_acao": 20}, LAB=lab,
                                      SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False, TAREFAS_EM_SEGUNDO_PLANO=False),
                    mock.patch.object(lab_agent, "memoria_host", return_value=(10000, 6000)),
                    mock.patch.object(lab_agent.os, "cpu_count", return_value=8),
                    mock.patch.object(lab_agent, "_disco_livre_gib", return_value=500.0),  # independe do disco de quem roda o teste
                    mock.patch.object(labagente, "sondar_rdp", sonda)):
            cfg.enable() if hasattr(cfg, "enable") else cfg.start()
            self.addCleanup(cfg.disable if hasattr(cfg, "disable") else cfg.stop)
        call_command("criar_perfis", verbosity=0)
        call_command("lab_inicializar", verbosity=0)
        User = get_user_model()
        for nome, grupo in (("adm", "administrador"), ("op1", "operador"), ("op2", "operador"), ("lei1", "leitor")):
            u, _ = User.objects.get_or_create(username=nome)
            u.set_password(SENHA)
            u.save()
            u.groups.set([Group.objects.get(name=grupo)])
        InstanciaLab.objects.all().delete()

    def rodar(self, *args, **env_extra):
        env = {"PATH": os.environ.get("PATH", ""), "CONSOLE_URL": self.live_server_url,
               "OP1_USER": "op1", "OP1_PASS": SENHA, "OP2_USER": "op2", "OP2_PASS": SENHA,
               "LEI_USER": "lei1", "LEI_PASS": SENHA, "ADM_USER": "adm", "ADM_PASS": SENHA, **env_extra}
        return subprocess.run([sys.executable, SCRIPT, *args], env=env, capture_output=True, text=True, timeout=120)

    def test_aceitacao_completa_passa_e_nao_imprime_senha(self):
        r = self.rodar("--esperar", "--limpar")
        saida = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, saida)
        self.assertIn("RESUMO: 0 falha(s)", saida)
        for trecho in ("API do laboratório sem sessão responde 401", "mesma chave: repetição ignorada", "recusada pela cota", "op2 não enxerga", "administrador também NÃO recebe a senha",
                       "leitor tenta criar ambiente => 403", "leitor tenta criar registro DNS => 403", "leitor tenta criar reserva DHCP => 403",
                       "operador tenta aplicar política de QoS => 403", "instância chegou a 'disponivel'", "exclusão solicitada"):
            self.assertIn(trecho, saida)
        self.assertNotIn("FAIL", saida)
        self.assertNotIn(SENHA, saida)
        u = lab_gestao.usuario_convidado("op1")
        self.assertNotIn(lab_gestao.senha_instancia("qualquer", "op1"), saida)
        self.assertTrue(u)


class VerificarLabSemCredenciaisTestes(SimpleTestCase):
    def test_sem_credenciais_nao_roda(self):
        env = {"PATH": os.environ.get("PATH", ""), "CONSOLE_URL": "http://127.0.0.1:9", "OP1_USER": "op1"}
        r = subprocess.run([sys.executable, SCRIPT], env=env, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 2)
        self.assertIn("Defina OP1_PASS", r.stderr)
