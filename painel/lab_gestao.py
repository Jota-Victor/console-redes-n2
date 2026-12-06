"""Laboratório virtual sob demanda: admissão, provisionamento, ciclo de vida, recuperação e indicadores.

Separação de responsabilidades (exigida pelo enunciado):
  console (este módulo, no Debian)  → catálogo, cotas, admissão/reserva, fila de tarefas, estados, auditoria, autorização;
  provisionador (tarefas `lab.*`)    → sequência clonar → configurar → iniciar → verificar prontidão, com limpeza em falha;
  executor (lab-host/lab_agent.py)   → único que roda o VBoxManage, no host físico, por pedidos HTTP assinados.

Estados: solicitada → em_criacao → iniciando → disponivel ⇄ desligada; falha; em_exclusao → excluida.
  "Ligada" não é "disponível": só vira disponível depois que o hipervisor diz `running`, o Kea concedeu um endereço
  ao MAC da instância e o servidor RDP respondeu ao handshake. Só então os dados de conexão são liberados.
Reservas: CPU e memória são reservadas na admissão e liberadas quando a VM desliga ou é excluída; o disco continua
  ocupado até a exclusão. Persistência: o desktop é DESCARTÁVEL — o disco do clone existe até a exclusão, nada é
  apagado no logout, e a exclusão apaga os dados da VM (a interface avisa antes).
"""

import base64
import hashlib
import hmac
import random
import re
import secrets
import time

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from . import auditoria, dhcp_gestao, operacao_servicos, tarefas
from .middleware import correlacao_atual
from .integracao import labagente
from .integracao.erros import ErroConsole, ResultadoDesconhecido
from .models import ImagemLab, InstanciaLab, LabCapacidade, PerfilLab, Tarefa, TransicaoLab

RESERVAM = InstanciaLab.RESERVAM_CPU_MEM
CONTAM_COTA = ("solicitada", "em_criacao", "iniciando", "disponivel", "desligada", "em_exclusao")
TRANSITORIOS = ("solicitada", "em_criacao", "iniciando", "em_exclusao")
TIPOS_TAREFA = ("lab.criar", "lab.iniciar", "lab.desligar", "lab.excluir")


def _cfg():
    return settings.LAB


def _erro(msg, codigo="entrada_invalida"):
    return ErroConsole(msg, codigo)


# --- Identidade da instância -------------------------------------------------------------------------------
def _codigo_novo():
    return secrets.token_hex(4).upper()  # 8 caracteres [0-9A-F]: nome LAB-XXXXXXXX aceito pelo agente


def _mac_novo():
    while True:
        mac = "08:00:27:" + ":".join(f"{random.randrange(256):02x}" for _ in range(3))  # prefixo de VM do VirtualBox
        if not InstanciaLab.objects.filter(mac=mac).exists():
            return mac


# Contas que já existem em um Ubuntu/Debian (ou que a imagem-base usa): o convidado nunca reaproveita esses nomes,
# senão o primeiro boot mudaria a senha de uma conta do sistema. O script do convidado também recusa nomes existentes.
RESERVADOS = frozenset({"root", "daemon", "bin", "sys", "sync", "games", "man", "lp", "mail", "news", "uucp", "proxy", "www-data",
                        "backup", "list", "irc", "gnats", "nobody", "ubuntu", "vboxuser", "administrador", "admin", "operador",
                        "sshd", "messagebus", "polkitd", "xrdp", "syslog", "gdm", "lightdm", "kea", "postfix", "dovecot", "ftp"})


def usuario_convidado(dono):
    base = re.sub(r"[^a-z0-9_-]", "", dono.lower())[:24]
    if not base or not base[0].isalpha():
        base = "u" + base
    if base in RESERVADOS or base.startswith("systemd") or base.startswith("_"):
        base = f"{base}-lab"
    return base


def senha_instancia(codigo, dono):
    """Derivada (HMAC da chave do console) e NUNCA gravada: mostrada somente ao proprietário, com auditoria."""
    d = hmac.new(settings.SECRET_KEY.encode(), f"lab-senha|{codigo}|{dono}".encode(), hashlib.sha256).digest()
    return base64.b32encode(d).decode().lower()[:14]


def _identidade(i):
    """Texto entregue ao convidado pela DMI (product_serial, legível só pelo root da VM): lab1;host;usuário;senha."""
    return f"lab1;{i.hostname};{usuario_convidado(i.dono)};{senha_instancia(i.codigo, i.dono)}"


# --- Catálogo ----------------------------------------------------------------------------------------------
def inicializar_catalogo(checksum="", vm_base=None):
    sem = _cfg()["catalogo_semente"]
    i = dict(sem["imagem"])
    if vm_base:
        i["vm_base"] = vm_base
    imagem, _ = ImagemLab.objects.update_or_create(nome=i.pop("nome"), versao=i.pop("versao"),
                                                  defaults={**i, "checksum": checksum or ""})
    for p in sem["perfis"]:
        PerfilLab.objects.update_or_create(nome=p["nome"], defaults={k: v for k, v in p.items() if k != "nome"})
    LabCapacidade.objects.get_or_create(pk=1)
    return imagem


def catalogo():
    return {"imagens": [{"id": i.id, "nome": i.nome, "versao": i.versao, "sistema": i.sistema, "disco_gib": i.disco_gib,
                         "checksum": i.checksum, "porta_remota": i.porta_remota, "descricao": i.descricao}
                        for i in ImagemLab.objects.filter(ativa=True)],
            "perfis": [{"id": p.id, "nome": p.nome, "vcpus": p.vcpus, "memoria_mib": p.memoria_mib, "descricao": p.descricao}
                       for p in PerfilLab.objects.filter(ativo=True)]}


# --- Capacidade e admissão -------------------------------------------------------------------------------------
def _soma(filtro, campo):
    return InstanciaLab.objects.filter(filtro).aggregate(t=Sum(campo))["t"] or 0


def _reservam_q():
    return Q(estado__in=RESERVAM) | Q(estado="falha", limpeza_pendente=True)


def capacidade(inv):
    """Limites do laboratório (host menos a margem) e o que já está reservado."""
    c = _cfg()
    mem_limite = max(0, inv["memoria_total_mib"] - c["reserva_host_mib"])
    cpu_limite = max(0, int((inv["cpus_logicas"] - c["reserva_host_vcpus"]) * c["sobrecarga_vcpu"]))
    return {"memoria_limite_mib": mem_limite, "memoria_reservada_mib": _soma(_reservam_q(), "reserva_memoria_mib"),
            "vcpus_limite": cpu_limite, "vcpus_reservadas": _soma(_reservam_q(), "reserva_vcpus"),
            "instancias_limite": c["max_instancias"], "instancias": InstanciaLab.objects.filter(estado__in=CONTAM_COTA).count(),
            "disco_livre_gib": inv["disco_livre_gib"], "memoria_livre_mib": inv["memoria_livre_mib"],
            "disco_reservado_gib": _soma(Q(estado__in=("solicitada", "em_criacao")), "reserva_disco_gib")}


def _checar_recursos(inv, vcpus, mem_mib, disco_gib):
    """Lança ErroConsole('capacidade') se a reserva não cabe. Deve rodar DENTRO da transação com a trava de capacidade."""
    c, cap = _cfg(), capacidade(inv)
    if cap["memoria_reservada_mib"] + mem_mib > cap["memoria_limite_mib"]:
        livre = cap["memoria_limite_mib"] - cap["memoria_reservada_mib"]
        raise ErroConsole(f"Sem memória disponível para o laboratório: o perfil pede {mem_mib} MiB e restam {max(0, livre)} MiB "
                          f"reserváveis (host {inv['memoria_total_mib']} MiB menos {c['reserva_host_mib']} MiB de margem). "
                          "Desligue uma instância ou escolha um perfil menor.", "capacidade")
    if cap["vcpus_reservadas"] + vcpus > cap["vcpus_limite"]:
        raise ErroConsole(f"Sem vCPUs disponíveis: o perfil pede {vcpus} e restam "
                          f"{max(0, cap['vcpus_limite'] - cap['vcpus_reservadas'])}.", "capacidade")
    nao_refletidas = _soma(Q(estado__in=("solicitada", "em_criacao", "iniciando")), "reserva_memoria_mib")
    if mem_mib + nao_refletidas + c["margem_livre_mib"] > inv["memoria_livre_mib"]:
        raise ErroConsole(f"O host tem apenas {inv['memoria_livre_mib']} MiB de memória livre agora; é preciso manter "
                          f"{c['margem_livre_mib']} MiB de folga. Encerre aplicativos ou VMs e tente de novo.", "capacidade")
    if disco_gib:
        if inv["disco_livre_gib"] - cap["disco_reservado_gib"] - c["margem_disco_gib"] < disco_gib:
            raise ErroConsole(f"Espaço em disco insuficiente no host ({inv['disco_livre_gib']} GiB livres).", "capacidade")


def _travar_capacidade():
    LabCapacidade.objects.get_or_create(pk=1)
    LabCapacidade.objects.filter(pk=1).update(trava=F("trava") + 1)  # escreve primeiro: serializa as admissões concorrentes


def _limite_usuario(papel):
    return _cfg()["max_por_administrador"] if papel == "administrador" else _cfg()["max_por_usuario"]


def _mudar(i, para, detalhe="", usuario="", tarefa_id=None, **campos):
    de = i.estado
    i.estado = para
    if detalhe is not None:
        i.detalhe = auditoria.limpar_texto(detalhe)
    for k, v in campos.items():
        setattr(i, k, v)
    i.save()
    TransicaoLab.objects.create(instancia=i, de=de, para=para, usuario=usuario, tarefa_id=tarefa_id, detalhe=auditoria.limpar_texto(detalhe or ""))


def admitir(usuario, papel, imagem_id, perfil_id, operacao_id):
    """Valida, aplica cota, reserva capacidade e registra a instância 'solicitada' — tudo na mesma transação."""
    dono = usuario.get_username()
    existente = InstanciaLab.objects.filter(dono=dono, operacao_id=operacao_id).first()
    if existente:
        return existente, False
    imagem = ImagemLab.objects.filter(pk=imagem_id, ativa=True).first()
    perfil = PerfilLab.objects.filter(pk=perfil_id, ativo=True).first()
    if imagem is None or perfil is None:
        raise ErroConsole("Imagem ou perfil inexistente ou desativado.", "nao_encontrado_catalogo")
    inv = labagente.inventario()  # consulta de rede FORA da transação; a decisão usa este retrato e o banco travado
    if perfil.memoria_mib > inv["limites"]["max_memoria_mib"] or perfil.vcpus > inv["limites"]["max_cpus"]:
        raise ErroConsole("O perfil excede o limite por VM configurado no agente do host.", "capacidade")
    with transaction.atomic():
        _travar_capacidade()
        if InstanciaLab.objects.filter(dono=dono, estado__in=CONTAM_COTA).count() >= _limite_usuario(papel):
            raise ErroConsole(f"Cota de instâncias atingida ({_limite_usuario(papel)} por usuário). Exclua uma instância para criar outra.", "cota")
        mem_usuario = _soma(Q(dono=dono) & Q(estado__in=RESERVAM), "reserva_memoria_mib")
        if mem_usuario + perfil.memoria_mib > _cfg()["cota_memoria_usuario_mib"]:
            raise ErroConsole(f"Cota de memória do usuário excedida ({_cfg()['cota_memoria_usuario_mib']} MiB).", "cota")
        if InstanciaLab.objects.filter(estado__in=CONTAM_COTA).count() >= _cfg()["max_instancias"]:
            raise ErroConsole(f"Limite de {_cfg()['max_instancias']} instâncias no host atingido.", "capacidade")
        _checar_recursos(inv, perfil.vcpus, perfil.memoria_mib, imagem.disco_gib)
        codigo = _codigo_novo()
        i = InstanciaLab.objects.create(
            codigo=codigo, dono=dono, imagem=imagem, perfil=perfil, estado="solicitada", nome_vm=f"LAB-{codigo}",
            hostname=f"lab-{codigo.lower()}", mac=_mac_novo(), operacao_id=operacao_id, versao_imagem=imagem.versao,
            reserva_vcpus=perfil.vcpus, reserva_memoria_mib=perfil.memoria_mib, reserva_disco_gib=imagem.disco_gib,
            correlacao=correlacao_atual.get() or "")
        TransicaoLab.objects.create(instancia=i, de="", para="solicitada", usuario=dono, detalhe="admitida: capacidade reservada")
    return i, True


# --- Acesso: proprietário e perfil -------------------------------------------------------------------------------
def obter(usuario, papel, codigo, somente_dono=False):
    i = InstanciaLab.objects.filter(codigo=codigo).exclude(estado="excluida").first()
    if i is None:
        raise ErroConsole("Instância não encontrada.", "nao_encontrado_lab")
    dono = i.dono == usuario.get_username()
    if not dono and (somente_dono or papel != "administrador"):
        raise ErroConsole("Esta instância pertence a outro usuário.", "acesso_negado")
    return i


def _acoes(i, usuario, papel):
    if i.dono != usuario.get_username() and papel != "administrador":
        return []
    mapa = {"disponivel": ["desligar", "excluir"], "desligada": ["iniciar", "excluir"], "falha": ["excluir"],
            "solicitada": [], "em_criacao": [], "iniciando": [], "em_exclusao": []}
    return mapa.get(i.estado, [])


def _dados(i, usuario, papel):
    meu = i.dono == usuario.get_username()
    return {"codigo": i.codigo, "nome_vm": i.nome_vm, "dono": i.dono, "meu": meu, "estado": i.estado, "detalhe": i.detalhe,
            "imagem": f"{i.imagem.nome} {i.versao_imagem}", "perfil": i.perfil.nome, "vcpus": i.reserva_vcpus,
            "memoria_mib": i.reserva_memoria_mib, "hostname": i.hostname, "mac": i.mac,
            "ip": i.ip if i.estado == "disponivel" else "", "vbox_uuid": i.vbox_uuid, "tarefa_id": i.tarefa_id,
            "criada_em": i.criada_em.isoformat(), "tempo_prontidao_s": i.tempo_prontidao_s, "acoes": _acoes(i, usuario, papel),
            "transicoes": [{"de": t.de, "para": t.para, "instante": t.instante.isoformat(), "detalhe": t.detalhe}
                           for t in i.transicoes.all().order_by("-id")[:6]]}


def listar(usuario, papel):
    consulta = InstanciaLab.objects.exclude(estado="excluida").select_related("imagem", "perfil")
    if papel != "administrador":
        consulta = consulta.filter(dono=usuario.get_username())
    return [_dados(i, usuario, papel) for i in consulta[:50]]


def conexao(usuario, papel, codigo):
    """Dados de acesso: só ao proprietário, só quando o desktop está comprovadamente disponível."""
    i = obter(usuario, papel, codigo, somente_dono=True)
    if i.estado != "disponivel" or not i.ip:
        raise ErroConsole("O desktop ainda não está disponível: os dados de conexão só são liberados depois da verificação.", "indisponivel_lab")
    u, s, p = usuario_convidado(i.dono), senha_instancia(i.codigo, i.dono), i.imagem.porta_remota
    return {"host": i.ip, "porta": p, "usuario": u, "senha": s, "hostname": i.hostname,
            "comando_cliente": f"xfreerdp /v:{i.ip}:{p} /u:{u} /cert:ignore /size:1280x720 +clipboard",
            "observacao": "Digite a senha quando o cliente pedir. Ela não é gravada no banco do console."}


# --- Solicitações (criam tarefas) ------------------------------------------------------------------------------------
def _idem_ok(idem):
    return bool(operacao_servicos.CHAVE_IDEM.match(idem or ""))


def _enfileirar(usuario, i, tipo, descricao, idem="", extra=None):
    t, criada = tarefas.solicitar(usuario.get_username(), tipo, f"lab:{i.codigo}", descricao,
                                  {"instancia": i.id, "codigo": i.codigo, **(extra or {})}, exclusivo=True, chave=idem if _idem_ok(idem) else "")
    if criada:
        InstanciaLab.objects.filter(pk=i.pk).update(tarefa_id=t.id)
    return t, criada


def solicitar_criacao(usuario, papel, imagem_id, perfil_id, idem):
    if not _idem_ok(idem):
        raise _erro("Falta o identificador da operação (idem) de 8 a 64 caracteres: ele impede clones duplicados em repetições.", "idem_invalido")
    i, nova = admitir(usuario, papel, imagem_id, perfil_id, idem)
    if not nova:  # repetição da mesma solicitação: devolve a mesma tarefa, não cria outro clone
        t = Tarefa.objects.filter(pk=i.tarefa_id).first()
        return t, i, False
    try:
        t, _ = _enfileirar(usuario, i, "lab.criar", f"criar {i.nome_vm} ({i.perfil.nome})", idem, {"papel": papel})
    except ErroConsole as e:  # não entrou na fila: devolve a reserva
        _mudar(i, "falha", f"não enfileirada: {e.mensagem}", usuario.get_username())
        raise
    i.refresh_from_db()
    return t, i, True


def solicitar_iniciar(usuario, papel, codigo, idem=""):
    i = obter(usuario, papel, codigo)
    if i.estado != "desligada":
        raise ErroConsole(f"A instância está '{i.estado}': só uma instância desligada pode ser iniciada.", "estado_invalido_lab")
    inv = labagente.inventario()
    with transaction.atomic():
        _travar_capacidade()
        i = InstanciaLab.objects.select_for_update().get(pk=i.pk)
        if i.estado != "desligada":
            raise ErroConsole("A instância mudou de estado; atualize a página.", "estado_invalido_lab")
        _checar_recursos(inv, i.reserva_vcpus, i.reserva_memoria_mib, 0)  # reserva de novo ao religar
        _mudar(i, "iniciando", "capacidade reservada para a nova partida", usuario.get_username())
    try:
        t, _ = _enfileirar(usuario, i, "lab.iniciar", f"iniciar {i.nome_vm}", idem, {"papel": papel})
    except ErroConsole as e:
        _mudar(i, "desligada", f"não enfileirada: {e.mensagem}", usuario.get_username())
        raise
    return t, i


def solicitar_desligar(usuario, papel, codigo, forcar=False, idem=""):
    i = obter(usuario, papel, codigo)
    if i.estado != "disponivel":
        raise ErroConsole(f"A instância está '{i.estado}': só uma instância disponível pode ser desligada.", "estado_invalido_lab")
    t, _ = _enfileirar(usuario, i, "lab.desligar", f"desligar {i.nome_vm}" + (" (forçado)" if forcar else ""), idem,
                       {"forcar": bool(forcar), "papel": papel})
    return t, i


def solicitar_exclusao(usuario, papel, codigo, forcar=False, idem=""):
    i = obter(usuario, papel, codigo)
    if i.estado not in ("disponivel", "desligada", "falha"):
        raise ErroConsole(f"A instância está '{i.estado}': aguarde a operação em andamento.", "estado_invalido_lab")
    anterior = i.estado
    _mudar(i, "em_exclusao", f"exclusão solicitada (estava {anterior})", usuario.get_username())
    try:
        t, _ = _enfileirar(usuario, i, "lab.excluir", f"excluir {i.nome_vm}", idem, {"forcar": bool(forcar), "anterior": anterior, "papel": papel})
    except ErroConsole as e:
        _mudar(i, anterior, f"não enfileirada: {e.mensagem}", usuario.get_username())
        raise
    return t, i


# --- Provisionamento (executores das tarefas) --------------------------------------------------------------------------------
def _instancia(t):
    return InstanciaLab.objects.select_related("imagem", "perfil").get(pk=t.parametros["instancia"])


def _auditar(t, acao, resultado, detalhe, dif=None):
    auditoria.registrar(None, "lab", acao, resultado, detalhe, dif, usuario=t.usuario, perfil=(t.parametros or {}).get("papel", "-"),
                        correlacao=t.correlacao)


def _esperar_pronta(i, t, prazo_s, progresso_ini=60, progresso_fim=95):
    """Hipervisor 'running' → endereço do Kea para o MAC → handshake RDP. Devolve o IP; lança ErroConsole se esgotar o prazo."""
    c, fim, t0 = _cfg(), time.monotonic() + prazo_s, time.monotonic()
    ip, fase = "", "aguardando o hipervisor"
    while True:
        vm = labagente.consultar(i.nome_vm)
        if not vm.get("existe"):
            raise ErroConsole("A VM desapareceu do host durante a inicialização.", "lab_vm_ausente")
        if vm["estado"] in ("poweroff", "aborted"):
            raise ErroConsole("A VM desligou durante a inicialização.", "lab_vm_desligou")
        if vm["estado"] == "running":
            ip = ip or dhcp_gestao.ip_por_mac(i.mac) or ""
            if ip:
                if not i.ip:
                    InstanciaLab.objects.filter(pk=i.pk).update(ip=ip)
                    i.ip = ip
                fase = f"endereço {ip}; aguardando o desktop remoto"
                if labagente.sondar_rdp(ip, i.imagem.porta_remota):
                    return ip
            else:
                fase = "VM em execução; aguardando o endereço DHCP"
        decorrido = time.monotonic() - t0
        tarefas.atualizar(t, progresso_ini + min(1.0, decorrido / prazo_s) * (progresso_fim - progresso_ini), fase)
        if time.monotonic() >= fim:
            raise ErroConsole(f"O desktop não ficou disponível em {int(prazo_s)} s (última fase: {fase}).", "lab_prontidao")
        time.sleep(c["intervalo_sondagem_s"])


def _limpar_parcial(i):
    """Remove só o que pertence a esta operação (conferido pelo agente: nome, UUID e proprietário). Retorna (ok, texto)."""
    try:
        achada = labagente.buscar(i.operacao_id)
        if not achada.get("existe"):
            return True, "nenhum recurso parcial no host"
        r = labagente.excluir(achada["nome"], achada["uuid"], i.dono, forcar=True)
        if r.get("excluida"):
            return True, "recursos parciais removidos do host"
        return False, "o host não confirmou a remoção"
    except ErroConsole as e:
        return False, f"limpeza não concluída ({e.codigo})"


def _falha_criacao(i, t, erro):
    ok, texto = _limpar_parcial(i)
    _mudar(i, "falha", f"{erro.mensagem} {texto}.", t.usuario, t.id, reserva_disco_gib=0 if ok else i.reserva_disco_gib, limpeza_pendente=not ok, ip="")
    _auditar(t, "criar", "falha", f"{i.nome_vm} [{erro.codigo}] {texto}")


def _criar(t):
    i = _instancia(t)
    c = _cfg()
    if i.estado != "solicitada":
        raise ErroConsole("A instância não está mais 'solicitada'.", "estado_invalido_lab")
    try:
        _mudar(i, "em_criacao", "clonando a imagem-base", t.usuario, t.id)
        tarefas.atualizar(t, 10, "clonando a imagem-base (copia o disco)")
        vm = labagente.clonar(nome=i.nome_vm, base=i.imagem.vm_base, operacao_id=i.operacao_id, dono=i.dono)
        InstanciaLab.objects.filter(pk=i.pk).update(vbox_uuid=vm["uuid"])
        i.vbox_uuid = vm["uuid"]
        tarefas.atualizar(t, 35, "configurando CPU, memória, rede, MAC e identidade")
        labagente.configurar(nome=i.nome_vm, cpus=i.perfil.vcpus, memoria_mib=i.perfil.memoria_mib, mac=i.mac, rede=c["rede_vbox"],
                             identidade=_identidade(i))
        _mudar(i, "iniciando", "iniciando em modo headless", t.usuario, t.id)
        tarefas.atualizar(t, 50, "iniciando a VM (headless)")
        labagente.iniciar(i.nome_vm)
        ip = _esperar_pronta(i, t, c["prazo_prontidao_s"])
    except ResultadoDesconhecido:
        _auditar(t, "criar", "falha", f"{i.nome_vm}: resultado desconhecido")
        raise
    except ErroConsole as e:
        _falha_criacao(i, t, e)
        raise ErroConsole(f"Criação falhou: {e.mensagem}", e.codigo) from e
    try:
        labagente.limpar_identidade(i.nome_vm)  # a credencial inicial sai da configuração da VM no host
        nota = ""
    except ErroConsole:
        nota = " (aviso: a identidade inicial não foi removida do arquivo da VM no host)"
    seg = round((timezone.now() - i.criada_em).total_seconds(), 1)
    _mudar(i, "disponivel", f"desktop remoto respondendo em {ip}:{i.imagem.porta_remota}{nota}", t.usuario, t.id, ip=ip, pronta_em=timezone.now(),
           tempo_prontidao_s=seg)
    _auditar(t, "criar", "sucesso", f"{i.nome_vm} {i.perfil.nome} pronta em {seg} s", {"instancia": {"dono": i.dono, "perfil": i.perfil.nome, "imagem": i.versao_imagem}})
    return {"detalhe": f"{i.nome_vm} disponível em {seg} s", "codigo": i.codigo, "tempo_s": seg}


def _iniciar(t):
    i = _instancia(t)
    c = _cfg()
    try:
        tarefas.atualizar(t, 20, "iniciando a VM")
        labagente.iniciar(i.nome_vm)
        InstanciaLab.objects.filter(pk=i.pk).update(ip="")
        i.ip = ""
        ip = _esperar_pronta(i, t, c["prazo_prontidao_s"], 30)
    except ResultadoDesconhecido:
        _auditar(t, "iniciar", "falha", f"{i.nome_vm}: resultado desconhecido")
        raise
    except ErroConsole as e:
        try:  # não deixa uma VM meio ligada consumindo memória sem reserva
            labagente.desligar(i.nome_vm, forcar=True)
            texto = "VM desligada por segurança"
        except ErroConsole:
            texto = "não foi possível desligar a VM: confira o host"
        _mudar(i, "desligada", f"partida falhou: {e.mensagem} {texto}.", t.usuario, t.id, ip="")
        _auditar(t, "iniciar", "falha", f"{i.nome_vm} [{e.codigo}]")
        raise ErroConsole(f"Partida falhou: {e.mensagem}", e.codigo) from e
    _mudar(i, "disponivel", f"desktop remoto respondendo em {ip}", t.usuario, t.id, ip=ip)
    _auditar(t, "iniciar", "sucesso", i.nome_vm)
    return {"detalhe": f"{i.nome_vm} disponível em {ip}"}


def _esperar_estado(nome, desejados, prazo_s):
    fim = time.monotonic() + prazo_s
    while True:
        vm = labagente.consultar(nome)
        if not vm.get("existe") or vm["estado"] in desejados:
            return vm
        if time.monotonic() >= fim:
            return vm
        time.sleep(_cfg()["intervalo_sondagem_s"])


def _desligar(t):
    i = _instancia(t)
    forcar = bool((t.parametros or {}).get("forcar"))
    try:
        tarefas.atualizar(t, 20, "enviando o pedido de desligamento" + (" forçado" if forcar else " (ACPI)"))
        labagente.desligar(i.nome_vm, forcar=forcar)
        vm = _esperar_estado(i.nome_vm, ("poweroff", "aborted"), _cfg()["prazo_desligar_s"])
    except ResultadoDesconhecido:
        _auditar(t, "desligar", "falha", f"{i.nome_vm}: resultado desconhecido")
        raise
    except ErroConsole as e:
        _auditar(t, "desligar", "falha", f"{i.nome_vm} [{e.codigo}]")
        raise
    if vm.get("estado") not in ("poweroff", "aborted"):
        _auditar(t, "desligar", "falha", f"{i.nome_vm}: o convidado não confirmou o desligamento ACPI")
        raise ErroConsole(f"O convidado não confirmou o desligamento em {_cfg()['prazo_desligar_s']} s (estado do hipervisor: "
                          f"{vm.get('estado')}). A instância continua disponível; tente de novo ou use o desligamento forçado.", "lab_desligamento")
    _mudar(i, "desligada", "desligamento confirmado pelo hipervisor; CPU e memória liberadas (o disco continua ocupado)", t.usuario, t.id, ip="")
    _auditar(t, "desligar", "sucesso", i.nome_vm)
    return {"detalhe": f"{i.nome_vm} desligada; reserva de CPU/memória liberada"}


def _excluir(t):
    i = _instancia(t)
    p = t.parametros or {}
    try:
        tarefas.atualizar(t, 20, "conferindo proprietário e UUID no host")
        vm = labagente.consultar(i.nome_vm)
        if vm.get("existe"):
            if i.vbox_uuid and vm["uuid"] != i.vbox_uuid:
                raise ErroConsole("O UUID da VM no host não é o registrado para esta instância; nada foi removido.", "lab_uuid_diferente")
            tarefas.atualizar(t, 50, "removendo a VM e o disco")
            r = labagente.excluir(i.nome_vm, vm["uuid"], i.dono, forcar=bool(p.get("forcar")) or i.estado != "disponivel")
            if not r.get("excluida"):
                raise ErroConsole("O host não confirmou a exclusão.", "lab_exclusao")
        else:
            tarefas.atualizar(t, 70, "a VM já não existe no host")
    except ResultadoDesconhecido:
        _auditar(t, "excluir", "falha", f"{i.nome_vm}: resultado desconhecido")
        raise
    except ErroConsole as e:
        _mudar(i, p.get("anterior", "desligada") if p.get("anterior") in ("disponivel", "desligada", "falha") else "falha", f"exclusão falhou: {e.mensagem}", t.usuario, t.id)
        _auditar(t, "excluir", "falha", f"{i.nome_vm} [{e.codigo}]")
        raise
    _mudar(i, "excluida", "VM e disco removidos do host", t.usuario, t.id, ip="", reserva_disco_gib=0, limpeza_pendente=False)
    _auditar(t, "excluir", "sucesso", i.nome_vm, {"instancia": {"dono": i.dono, "perfil": i.perfil.nome}})
    return {"detalhe": f"{i.nome_vm} excluída (VM e disco removidos)"}


tarefas.EXECUTORES["lab.criar"] = _criar
tarefas.EXECUTORES["lab.iniciar"] = _iniciar
tarefas.EXECUTORES["lab.desligar"] = _desligar
tarefas.EXECUTORES["lab.excluir"] = _excluir


# --- Reconciliação ------------------------------------------------------------------------------------------------------------
def reconciliar(t):
    """Resultado desconhecido: o host é a fonte de verdade. Limpa só o que é desta operação e libera a reserva."""
    i = InstanciaLab.objects.select_related("imagem", "perfil").filter(pk=(t.parametros or {}).get("instancia")).first()
    if i is None:
        tarefas.encerrar(t, "falha", "reconciliado: a instância não existe mais no console")
        return t
    try:
        if t.tipo == "lab.criar":
            ok, texto = _limpar_parcial(i)
            _mudar(i, "falha", f"reconciliado: {texto}; a solicitação pode ser repetida", t.usuario, t.id,
                   reserva_disco_gib=0 if ok else i.reserva_disco_gib, limpeza_pendente=not ok, ip="")
            tarefas.encerrar(t, "falha", f"reconciliado: {texto}; pode repetir a solicitação")
        else:
            vm = labagente.consultar(i.nome_vm)
            if t.tipo == "lab.excluir":
                if not vm.get("existe"):
                    _mudar(i, "excluida", "reconciliado: a VM já não existe no host", t.usuario, t.id, ip="", reserva_disco_gib=0, limpeza_pendente=False)
                    tarefas.encerrar(t, "concluida", "reconciliado: a VM não existe mais no host")
                else:
                    _mudar(i, "desligada" if vm["estado"] != "running" else "disponivel", "reconciliado: a VM ainda existe", t.usuario, t.id)
                    tarefas.encerrar(t, "falha", "reconciliado: a VM ainda existe; pode repetir a exclusão")
            elif not vm.get("existe"):
                _mudar(i, "falha", "reconciliado: a VM não existe no host", t.usuario, t.id, ip="", reserva_disco_gib=0)
                tarefas.encerrar(t, "falha", "reconciliado: a VM não existe no host")
            elif vm["estado"] == "running":
                ip = dhcp_gestao.ip_por_mac(i.mac) or ""
                if ip and labagente.sondar_rdp(ip, i.imagem.porta_remota):
                    _mudar(i, "disponivel", f"reconciliado: desktop respondendo em {ip}", t.usuario, t.id, ip=ip)
                    tarefas.encerrar(t, "concluida" if t.tipo == "lab.iniciar" else "falha",
                                     "reconciliado: a VM está ligada e o desktop responde" + ("" if t.tipo == "lab.iniciar" else "; o desligamento não ocorreu"))
                else:
                    _mudar(i, "disponivel" if t.tipo == "lab.desligar" else "iniciando", "reconciliado: VM ligada, desktop ainda não confirmado", t.usuario, t.id)
                    tarefas.encerrar(t, "falha", "reconciliado: a VM está ligada, mas o desktop não foi confirmado")
            else:
                _mudar(i, "desligada", "reconciliado: a VM está desligada", t.usuario, t.id, ip="")
                tarefas.encerrar(t, "concluida" if t.tipo == "lab.desligar" else "falha", "reconciliado: a VM está desligada")
    except ErroConsole as e:
        raise ErroConsole(f"Não foi possível consultar o host agora ({e.codigo}); tente reconciliar de novo.", e.codigo) from e
    _auditar(t, "reconciliar", "sucesso", f"tarefa #{t.id} ({t.tipo}) {i.nome_vm}")
    return t


_ultimo_sync = 0.0


def sincronizar(forcar=False):
    """Compara o banco com o host: VM sumiu, desligou por fora, etc. Não toca em instâncias com tarefa ativa."""
    global _ultimo_sync
    if not forcar and time.monotonic() - _ultimo_sync < 4:
        return 0
    _ultimo_sync = time.monotonic()
    n = 0
    ocupadas = set(Tarefa.objects.filter(estado__in=Tarefa.ATIVOS, tipo__in=TIPOS_TAREFA).values_list("recurso", flat=True))
    for i in InstanciaLab.objects.filter(estado__in=("disponivel", "desligada")):
        if f"lab:{i.codigo}" in ocupadas:
            continue
        try:
            vm = labagente.consultar(i.nome_vm)
        except ErroConsole:
            return n  # sem agente não há o que comparar
        if not vm.get("existe"):
            _mudar(i, "falha", "a VM não existe mais no host (removida por fora do console?)", "sistema", ip="", reserva_disco_gib=0)
            n += 1
        elif i.estado == "disponivel" and vm["estado"] in ("poweroff", "aborted"):
            _mudar(i, "desligada", "a VM foi desligada fora do console (pelo convidado ou no host)", "sistema", ip="")
            n += 1
    if n:
        auditoria.registrar(None, "lab", "sincronizar", "sucesso", f"{n} instância(s) divergente(s) do host", None, usuario="sistema", perfil="-")
    return n


def reconciliar_orfas():
    """Na partida do console: instâncias em estado transitório cujo executor se perdeu. Só marca; o operador reconcilia."""
    n = 0
    for i in InstanciaLab.objects.filter(estado__in=TRANSITORIOS):
        t = Tarefa.objects.filter(pk=i.tarefa_id).first()
        if t is not None and t.estado in Tarefa.ATIVOS:
            continue
        if t is None or t.estado == "falha":
            if i.estado == "solicitada":
                _mudar(i, "falha", "a tarefa não chegou a executar (console reiniciado); nada foi criado no host", "sistema", ip="")
                n += 1
    return n


# --- Indicadores: atribuído x medido ---------------------------------------------------------------------------------------------------------
def indicadores(usuario, papel):
    m = labagente.metricas()
    inv_cap = None
    try:
        inv = labagente.inventario()
        inv_cap = capacidade(inv)
        inv_cap["cpus_logicas"] = inv["cpus_logicas"]
        inv_cap["memoria_total_mib"] = inv["memoria_total_mib"]
        inv_cap["virtualbox"] = inv["virtualbox"]
        inv_cap["sistema"] = inv["sistema"]
    except ErroConsole:
        pass
    por_vm = {v["nome"]: v for v in m["vms"]}
    instancias = []
    for i in InstanciaLab.objects.exclude(estado="excluida").select_related("perfil"):
        if papel != "administrador" and i.dono != usuario.get_username():
            continue
        v = por_vm.get(i.nome_vm, {})
        instancias.append({"codigo": i.codigo, "nome_vm": i.nome_vm, "dono": i.dono, "estado": i.estado,
                           "atribuido": {"vcpus": i.reserva_vcpus, "memoria_mib": i.reserva_memoria_mib, "disco_gib": i.reserva_disco_gib},
                           "medido": {"cpu_pct": v.get("cpu_pct"), "memoria_usada_mib": v.get("memoria_usada_mib")},
                           "estado_host": v.get("estado")})
    return {"instante": m["instante"], "intervalo_s": m["intervalo_s"], "host": m["host"], "fonte_host": m["fonte_host"],
            "fonte_vms": m["fonte_vms"], "capacidade": inv_cap, "instancias": instancias}


def resumo(usuario, papel):
    out = {"catalogo": catalogo(), "instancias": [], "cotas": {"por_usuario": _limite_usuario(papel), "memoria_usuario_mib": _cfg()["cota_memoria_usuario_mib"],
                                                              "max_instancias": _cfg()["max_instancias"]}}
    try:
        sincronizar()
        out["agente"] = {"disponivel": True, **{k: v for k, v in labagente.estado().items() if k in ("virtualbox", "versao_agente")}}
    except ErroConsole as e:
        out["agente"] = {"disponivel": False, "erro": e.codigo, "mensagem": e.mensagem}
    out["instancias"] = listar(usuario, papel)
    return out
