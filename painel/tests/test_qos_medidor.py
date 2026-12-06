"""Medidor do experimento de QoS (tools/qos_medidor.py): estatística, servidor/cliente em loopback e comparação."""

import contextlib
import io
import json
import os
import socket
import sys
import tempfile
import threading
from unittest import mock

from django.test import SimpleTestCase

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools"))
import qos_medidor as m  # noqa: E402


def base_livre():
    for base in range(41000, 60000, 7):
        socks = []
        try:
            for i, tipo in enumerate((socket.SOCK_STREAM, socket.SOCK_STREAM, socket.SOCK_DGRAM)):
                s = socket.socket(socket.AF_INET, tipo)
                s.bind(("127.0.0.1", base + i))
                socks.append(s)
            return base
        except OSError:
            continue
        finally:
            for s in socks:
                s.close()
    raise RuntimeError("sem portas livres")


class EstatisticaTestes(SimpleTestCase):
    def test_percentis(self):
        v = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        self.assertEqual(m.percentil(v, 50), 5.5)
        self.assertEqual((m.percentil(v, 0), m.percentil(v, 100)), (1, 10))
        self.assertAlmostEqual(m.percentil(v, 95), 9.55)
        self.assertIsNone(m.percentil([], 50))
        self.assertEqual(m.percentil([7], 99), 7)

    def test_resumo_conta_perda_e_jitter(self):
        r = m.resumir([10.0, 12.0, 11.0, 15.0], 5)
        self.assertEqual((r["enviadas"], r["respondidas"], r["perda_pct"]), (5, 4, 20.0))
        self.assertEqual((r["min_ms"], r["max_ms"], r["media_ms"]), (10.0, 15.0, 12.0))
        self.assertEqual(r["jitter_ms"], 2.33)  # |12-10|, |11-12|, |15-11| → (2+1+4)/3
        vazio = m.resumir([], 3)
        self.assertEqual((vazio["perda_pct"], vazio["p50_ms"], vazio["jitter_ms"]), (100.0, None, None))
        self.assertIsNone(m.resumir([], 0)["perda_pct"])


class LoopbackTestes(SimpleTestCase):
    def test_servidor_e_cliente_medem_em_loopback(self):
        base = base_livre()
        parar, pronto = threading.Event(), threading.Event()
        t = threading.Thread(target=m.servidor, args=("127.0.0.1", base, parar, pronto), daemon=True)
        with contextlib.redirect_stdout(io.StringIO()):
            t.start()
            self.assertTrue(pronto.wait(5))
            with tempfile.TemporaryDirectory() as d:
                arq = os.path.join(d, "r.json")
                with mock.patch.object(m, "INTERVALO_SONDA_S", 0.02):
                    r = m.cliente("127.0.0.1", base, "teste", 2, 2, arq, ocioso_s=1)
                salvo = json.load(open(arq))
            parar.set()
            t.join(5)
        self.assertEqual(salvo["rotulo"], "teste")
        sem, com = r["fases"]["sem_carga"], r["fases"]["com_carga"]
        for fase in (sem, com):
            for canal in ("interativo_tcp", "interativo_udp"):
                self.assertGreater(fase[canal]["respondidas"], 5, canal)
                self.assertEqual(fase[canal]["perda_pct"], 0.0)
        self.assertEqual(sem["volume"]["bytes"], 0)
        self.assertGreater(com["volume"]["bytes"], 1_000_000)  # em loopback a vazão é alta; só conferimos que houve volume
        self.assertEqual(com["volume"]["fluxos"], 2)

    def test_servidor_so_ecoa_sonda_do_tamanho_esperado(self):
        base = base_livre()
        parar, pronto = threading.Event(), threading.Event()
        t = threading.Thread(target=m.servidor, args=("127.0.0.1", base, parar, pronto), daemon=True)
        with contextlib.redirect_stdout(io.StringIO()):
            t.start()
            self.assertTrue(pronto.wait(5))
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.6)
            s.sendto(b"x" * 200, ("127.0.0.1", base + 2))  # grande: não pode ser refletido (evita virar amplificador)
            with self.assertRaises(socket.timeout):
                s.recv(300)
            s.sendto(b"y" * m.TAM_SONDA, ("127.0.0.1", base + 2))
            self.assertEqual(s.recv(300), b"y" * m.TAM_SONDA)
            s.close()
        finally:
            parar.set()
            t.join(5)

    def test_porta_do_volume_limita_o_numero_de_conexoes(self):
        base = base_livre()
        parar, pronto = threading.Event(), threading.Event()
        t = threading.Thread(target=m.servidor, args=("127.0.0.1", base, parar, pronto), daemon=True)
        with contextlib.redirect_stdout(io.StringIO()):
            t.start()
            self.assertTrue(pronto.wait(5))
        conexoes = []
        try:
            for _ in range(m.MAX_CONEXOES_VOLUME):
                c = socket.create_connection(("127.0.0.1", base), timeout=2)
                c.recv(1)
                conexoes.append(c)
            extra = socket.create_connection(("127.0.0.1", base), timeout=2)
            extra.settimeout(2)
            self.assertEqual(extra.recv(10), b"")  # a nona conexão é encerrada pelo servidor
            extra.close()
        finally:
            for c in conexoes:
                c.close()
            parar.set()
            t.join(5)


class CompararTestes(SimpleTestCase):
    def resultado(self, rotulo, p50, perda, vazao):
        canal = lambda p: {"enviadas": 100, "respondidas": 100, "perda_pct": perda, "p50_ms": p, "p95_ms": p * 2, "p99_ms": p * 3,  # noqa: E731
                           "max_ms": p * 4, "min_ms": 1, "media_ms": p, "jitter_ms": 1.0}
        return {"rotulo": rotulo, "servidor": "x", "quando": "agora", "fases": {
            "sem_carga": {"interativo_tcp": canal(1), "interativo_udp": canal(1), "volume": {"fluxos": 0, "bytes": 0, "mbit_s": 0}},
            "com_carga": {"interativo_tcp": canal(p50), "interativo_udp": canal(p50), "volume": {"fluxos": 4, "bytes": 1, "mbit_s": vazao}}}}

    def test_tabela_mostra_a_razao_sem_interpretar(self):
        a, b = self.resultado("fila_unica", 200.0, 4.0, 19.0), self.resultado("classes", 20.0, 0.0, 14.0)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            linhas = m.comparar(a, b, markdown=True)
        txt = buf.getvalue()
        self.assertIn("| Interativo TCP · mediana (ms) | 200.0 | 20.0 | 0.10× |", txt)
        self.assertIn("| Volume · vazão (Mbit/s) | 19.0 | 14.0 | 0.74× |", txt)
        self.assertIn("A: fila_unica", txt)
        self.assertEqual([l for l in linhas if "perda" in l[0]][0][3], "0.00×")  # perda caiu de 4 % para 0 %
        with contextlib.redirect_stdout(io.StringIO()):
            invertida = m.comparar(b, a)  # base com perda 0: a razão seria divisão por zero → traço, não erro
        self.assertEqual([l for l in invertida if "perda" in l[0]][0][3], "—")
        with contextlib.redirect_stdout(io.StringIO()):
            m.comparar(a, b)  # modo texto também funciona
            m.imprimir(a)

    def test_varias_repeticoes_usam_a_mediana_de_cada_metrica(self):
        a = [self.resultado(f"fila_unica-{i}", p, 4.0, v) for i, (p, v) in enumerate(((100.0, 18.0), (300.0, 19.0), (200.0, 20.0)), 1)]
        b = [self.resultado(f"classes-{i}", p, 0.0, v) for i, (p, v) in enumerate(((10.0, 14.0), (30.0, 15.0), (20.0, 13.0)), 1)]
        agg = m.agregar(a)
        self.assertEqual(agg["rotulo"], "fila_unica (mediana de 3)")
        self.assertEqual(agg["fases"]["com_carga"]["interativo_tcp"]["p50_ms"], 200.0)
        self.assertEqual(agg["fases"]["com_carga"]["volume"]["mbit_s"], 19.0)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            m.comparar(a, b, markdown=True)
        self.assertIn("| Interativo TCP · mediana (ms) | 200.0 | 20.0 | 0.10× |", buf.getvalue())
        self.assertIn("A: fila_unica (mediana de 3)", buf.getvalue())
        self.assertEqual(m.agregar(a[:1]), a[0])  # uma só repetição: nada muda
        self.assertEqual(m._mediana_de([1, 2, 3, 4]), 2.5)

    def test_linha_de_comando_aceita_lista_separada_por_virgula(self):
        d = tempfile.mkdtemp()
        caminhos = {}
        for rot, p, v in (("fila_unica-1", 100.0, 18.0), ("fila_unica-2", 300.0, 20.0), ("classes-1", 10.0, 14.0), ("classes-2", 30.0, 13.0)):
            caminhos[rot] = os.path.join(d, rot + ".json")
            json.dump(self.resultado(rot, p, 0.0, v), open(caminhos[rot], "w"))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(m.principal(["comparar", caminhos["fila_unica-1"] + "," + caminhos["fila_unica-2"],
                                          caminhos["classes-1"] + "," + caminhos["classes-2"], "--markdown"]), 0)
        self.assertIn("(mediana de 2)", buf.getvalue())
        self.assertIn("| Interativo TCP · mediana (ms) | 200.0 | 20.0 | 0.10× |", buf.getvalue())

    def test_cliente_rejeita_parametros_fora_da_faixa(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            m.principal(["cliente", "--rotulo", "x", "--duracao", "5"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            m.principal(["cliente", "--rotulo", "x", "--fluxos", "20"])
