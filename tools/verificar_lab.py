"""Verificações de aceitação do laboratório virtual pela API do console (T-VDI-02 e T-VDI-04) e das negações de perfil (T-SEG).

Roda no UBUNTU (ou em qualquer máquina que alcance o console). Cria no máximo UMA instância (a do usuário OP1) e, com --limpar, a exclui.
As senhas vêm do ambiente (XXX_PASS) ou, se faltarem e houver terminal, são PEDIDAS sem eco; nunca são impressas.
Usuários padrão: OP1=operador1, OP2=operador2, LEI=leitor1, ADM=admin (troque com OP1_USER etc.).

  export CONSOLE_URL=https://192.168.100.10:8443        # (padrão)
  python3 tools/verificar_lab.py [--inseguro] [--esperar] [--limpar] [--perfil leve]

  --inseguro  não valida o certificado (o do laboratório é autoassinado; use só se ele não estiver instalado no Ubuntu)
  --esperar   aguarda (até 10 min) a instância ficar "disponível" e registra o tempo de criação
  --limpar    desliga e exclui a instância criada ao final

Saída: uma linha PASS/FAIL por verificação; código de saída 0 só se tudo passou. Grave com:  bash tools/evidencia.sh T-VDI-02 "..." -- python3 tools/verificar_lab.py ...
"""

import argparse
import getpass
import http.cookiejar
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE = os.environ.get("CONSOLE_URL", "https://192.168.100.10:8443").rstrip("/")
falhas = 0


class Cliente:
    def __init__(self, inseguro=False):
        self.jar = http.cookiejar.CookieJar()

        class SemRedirecionar(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None

        manipuladores = [urllib.request.HTTPCookieProcessor(self.jar), SemRedirecionar]
        if inseguro:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            manipuladores.append(urllib.request.HTTPSHandler(context=ctx))
        self.abridor = urllib.request.build_opener(*manipuladores)

    def token(self):
        return next((c.value for c in self.jar if c.name == "csrftoken"), "")

    def req(self, metodo, caminho, dados=None):
        cab = {"Accept": "application/json", "Origin": BASE, "Referer": BASE + "/", "X-CSRFToken": self.token()}
        corpo = urllib.parse.urlencode(dados).encode() if dados is not None else None
        try:
            r = self.abridor.open(urllib.request.Request(BASE + caminho, corpo, cab, method=metodo), timeout=60)
        except urllib.error.HTTPError as e:
            r = e
        bruto = r.read()
        try:
            j = json.loads(bruto)
        except ValueError:
            j = None
        return r.code, j

    def entrar(self, usuario, senha):
        self.req("GET", "/login/")
        corpo = {"username": usuario, "password": senha, "csrfmiddlewaretoken": self.token()}
        return self.req("POST", "/login/", corpo)[0] == 302


def ck(titulo, condicao, detalhe=""):
    global falhas
    falhas += 0 if condicao else 1
    print(("PASS  " if condicao else "FAIL  ") + titulo + (f"  [{detalhe}]" if detalhe != "" else ""), flush=True)
    return condicao


PADRAO = {"OP1": "operador1", "OP2": "operador2", "LEI": "leitor1", "ADM": "admin"}


def sessao(rotulo, inseguro):
    usuario = os.environ.get(f"{rotulo}_USER", PADRAO[rotulo])
    senha = os.environ.get(f"{rotulo}_PASS", "")
    if not senha and sys.stdin.isatty():
        senha = getpass.getpass(f"Senha de {usuario} ({rotulo}): ")
    if not usuario or not senha:
        print(f"Defina {rotulo}_PASS no ambiente (ou rode num terminal para digitá-la).", file=sys.stderr)
        sys.exit(2)
    c = Cliente(inseguro)
    if not ck(f"login de {usuario} ({rotulo})", c.entrar(usuario, senha)):
        sys.exit(1)
    c.nome = usuario
    return c


def meus(resumo):
    return [i for i in resumo["instancias"] if i["meu"]]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--inseguro", action="store_true")
    ap.add_argument("--esperar", action="store_true")
    ap.add_argument("--limpar", action="store_true")
    ap.add_argument("--perfil", default="leve")
    a = ap.parse_args()

    print(f"== Verificação do laboratório em {BASE}\n")
    op1, op2 = sessao("OP1", a.inseguro), sessao("OP2", a.inseguro)
    lei, adm = sessao("LEI", a.inseguro), sessao("ADM", a.inseguro)
    anonimo = Cliente(a.inseguro)
    st, _ = anonimo.req("GET", "/api/lab/")
    ck("API do laboratório sem sessão responde 401", st == 401, st)

    st, resumo = op1.req("GET", "/api/lab/")
    if not ck("op1: consulta ao laboratório => 200", st == 200, st):
        return 1
    ck("o agente do host está disponível", resumo.get("agente", {}).get("disponivel") is True, resumo.get("agente"))
    cat = resumo["catalogo"]
    imagem = cat["imagens"][0]["id"] if cat["imagens"] else None
    perfil = next((p["id"] for p in cat["perfis"] if p["nome"] == a.perfil), None)
    if not ck("catálogo tem a imagem e o perfil pedido", imagem is not None and perfil is not None, a.perfil):
        return 1
    if not ck("pré-condição: op1 não tem instância ativa", not meus(resumo), [i["nome_vm"] for i in meus(resumo)]):
        print("Exclua a instância existente pela página Laboratório e repita.", file=sys.stderr)
        return 1

    print("\n-- T-VDI-02: idempotência, cota e ausência de VM duplicada")
    chave = "verif" + uuid.uuid4().hex[:20]
    t0 = time.time()
    st1, r1 = op1.req("POST", "/api/lab/instancias/", {"imagem": imagem, "perfil": perfil, "idem": chave})
    ck("1ª solicitação aceita (202)", st1 == 202 and r1 and r1.get("instancia"), st1)
    codigo = (r1 or {}).get("instancia", "")
    st2, r2 = op1.req("POST", "/api/lab/instancias/", {"imagem": imagem, "perfil": perfil, "idem": chave})
    ck("mesma chave: repetição ignorada (200) e MESMA instância", st2 == 200 and (r2 or {}).get("instancia") == codigo, f"{st2} {(r2 or {}).get('instancia')}")
    st3, r3 = op1.req("POST", "/api/lab/instancias/", {"imagem": imagem, "perfil": perfil, "idem": "verif" + uuid.uuid4().hex[:20]})
    ck("chave nova do mesmo usuário: recusada pela cota (409 'cota')", st3 == 409 and (r3 or {}).get("erro") == "cota", f"{st3} {(r3 or {}).get('erro')}")
    _, depois = op1.req("GET", "/api/lab/")
    ck("exatamente 1 instância registrada para op1", len(meus(depois)) == 1, len(meus(depois)))

    print("\n-- T-VDI-04: isolamento entre usuários")
    st, lista2 = op2.req("GET", "/api/lab/")
    ck("op2 não enxerga a instância de op1", st == 200 and all(i["codigo"] != codigo for i in lista2["instancias"]), st)
    for acao in ("desligar", "excluir", "iniciar"):
        s, _ = op2.req("POST", f"/api/lab/instancias/{codigo}/{acao}/", {"idem": "verif" + uuid.uuid4().hex[:20]})
        ck(f"op2 tenta {acao} a instância de op1 => negado (403/404)", s in (403, 404), s)
    s, _ = op2.req("POST", f"/api/lab/instancias/{codigo}/conexao/", {})
    ck("op2 pede a senha da instância de op1 => negado (403/404)", s in (403, 404), s)
    s, j = adm.req("POST", f"/api/lab/instancias/{codigo}/conexao/", {})
    ck("administrador também NÃO recebe a senha de outro usuário (403/404)", s in (403, 404) and "senha" not in json.dumps(j or {}), s)

    print("\n-- T-SEG: o backend recusa o que o perfil não permite (a tela escondendo o botão não conta)")
    s, _ = lei.req("POST", "/api/lab/instancias/", {"imagem": imagem, "perfil": perfil, "idem": "verif" + uuid.uuid4().hex[:20]})
    ck("leitor tenta criar ambiente => 403", s == 403, s)
    s, _ = lei.req("POST", "/api/dns/registros/", {"nome": "invasor", "tipo": "A", "valor": "192.168.100.99", "idem": "verif" + uuid.uuid4().hex[:20]})
    ck("leitor tenta criar registro DNS => 403", s == 403, s)
    s, _ = lei.req("POST", "/api/dhcp/reservas/", {"mac": "08:00:27:00:00:01", "ip": "192.168.100.61", "idem": "verif" + uuid.uuid4().hex[:20]})
    ck("leitor tenta criar reserva DHCP => 403", s == 403, s)
    for rot, c in (("leitor", lei), ("operador", op1)):
        s, _ = c.req("POST", "/api/qos/aplicar/", {"preset": "classes", "link_kbit": "20000", "idem": "verif" + uuid.uuid4().hex[:20]})
        ck(f"{rot} tenta aplicar política de QoS => 403 (só administrador)", s == 403, s)

    if a.esperar:
        print("\n-- Aguardando a instância ficar disponível (até 10 min)")
        estado = ""
        while time.time() - t0 < 600:
            _, r = op1.req("GET", "/api/lab/")
            i = next((x for x in meus(r) if x["codigo"] == codigo), None)
            estado = i["estado"] if i else "?"
            if estado in ("disponivel", "falha"):
                break
            time.sleep(5)
        seg = round(time.time() - t0)
        ck("instância chegou a 'disponivel'", estado == "disponivel", f"{estado} em {seg} s (tempo informado pelo console: {i and i.get('tempo_prontidao_s')} s)")
        if estado == "disponivel":
            s, c = op1.req("POST", f"/api/lab/instancias/{codigo}/conexao/", {})
            ck("dono recebe os dados de conexão (host, usuário) — a senha NÃO é impressa aqui", s == 200 and c.get("host") and c.get("usuario"),
               f"{c.get('host')}:{c.get('porta')} usuário {c.get('usuario')}" if s == 200 else s)

    if a.limpar:
        print("\n-- Limpeza")
        op1.req("POST", f"/api/lab/instancias/{codigo}/desligar/", {"idem": "verif" + uuid.uuid4().hex[:20], "forcar": "1"})
        time.sleep(3)
        s, _ = op1.req("POST", f"/api/lab/instancias/{codigo}/excluir/", {"idem": "verif" + uuid.uuid4().hex[:20], "forcar": "1"})
        ck("exclusão solicitada", s in (200, 202), s)
    else:
        print(f"\nInstância criada: {codigo} (exclua pela página Laboratório ou repita com --limpar).")

    print(f"\nRESUMO: {falhas} falha(s)")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
