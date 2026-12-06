"""Configuração do Console N2 (Redes II).

Tudo o que é sensível ou muda de ambiente para ambiente vem de variáveis de
ambiente, carregadas de /etc/console/console.env (fora do repositório).
"""

import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env(nome, padrao=None):
    return os.environ.get(nome, padrao)


def env_bool(nome, padrao=False):
    return str(env(nome, padrao)).strip().lower() in ("1", "true", "sim", "yes")


def env_lista(nome, padrao=""):
    return [x.strip() for x in env(nome, padrao).split(",") if x.strip()]


# --- Núcleo do Django -------------------------------------------------------
SECRET_KEY = env("CONSOLE_SECRET_KEY")
if not SECRET_KEY:
    raise RuntimeError("Defina CONSOLE_SECRET_KEY em /etc/console/console.env")
DEBUG = env_bool("CONSOLE_DEBUG", False)
ALLOWED_HOSTS = env_lista("CONSOLE_ALLOWED_HOSTS", "192.168.100.10,console.empresa.test,localhost")
CSRF_TRUSTED_ORIGINS = env_lista("CONSOLE_CSRF_ORIGINS")
ROOT_URLCONF = "console.urls"
WSGI_APPLICATION = "console.wsgi.application"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "painel",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "painel.middleware.CorrelacaoMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "painel.sessao.ExpiracaoSessaoMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "painel.permissoes.contexto",
            ]
        },
    }
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": env("CONSOLE_DB", "/var/lib/console/db.sqlite3"),
    }
}

# Senhas: PBKDF2-SHA256 (padrão do Django) + validadores de qualidade
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 8},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Fortaleza"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

# --- Sessão e cookies --------------------------------------------------------
HTTPS = env_bool("CONSOLE_HTTPS", False)
# Expiração: por inatividade (só conta ação do usuário, não a atualização automática da tela) e absoluta.
SESSAO_OCIOSA_S = int(env("CONSOLE_SESSAO_OCIOSA_S", env("CONSOLE_SESSAO_SEGUNDOS", 900)))  # 15 min
SESSAO_ABSOLUTA_S = int(env("CONSOLE_SESSAO_ABSOLUTA_S", 28800))  # 8 h
SESSION_COOKIE_AGE = SESSAO_ABSOLUTA_S
SESSION_SAVE_EVERY_REQUEST = False  # renovar a cada requisição manteria viva a sessão da tela que só atualiza sozinha
# Limite de tentativas de login (por usuário+origem e por origem)
LOGIN_MAX_FALHAS = int(env("CONSOLE_LOGIN_MAX_FALHAS", 5))
LOGIN_MAX_FALHAS_ORIGEM = int(env("CONSOLE_LOGIN_MAX_FALHAS_ORIGEM", 20))
LOGIN_JANELA_S = int(env("CONSOLE_LOGIN_JANELA_S", 900))
LOGIN_BLOQUEIO_S = int(env("CONSOLE_LOGIN_BLOQUEIO_S", 900))
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = HTTPS
CSRF_COOKIE_SECURE = HTTPS
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "visao-geral"
LOGOUT_REDIRECT_URL = "login"

# Uploads: limite aplicado também pelo Django, antes das nossas validações
ARQUIVOS_TAMANHO_MAX = int(env("CONSOLE_UPLOAD_MAX_BYTES", 10 * 1024 * 1024))
DATA_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
FILE_UPLOAD_PERMISSIONS = 0o600

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"simples": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "simples"}},
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {"paramiko": {"level": "WARNING"}},
}

# --- Parâmetros do laboratório (valores padrão = ambiente da N1) ---------------
SERVIDOR = {
    "nome": env("CONSOLE_SERVIDOR_NOME", "Debian"),
    "ip": env("CONSOLE_SERVIDOR_IP", "192.168.100.10"),
}
# Agente de controle (socket Unix local, independente do SSH)
AGENTE = {
    "socket": env("CONSOLE_AGENTE_SOCKET", "/run/console-agente/agente.sock"),
    "timeout": 5,  # consultas (ping, status)
    "timeout_acao": 45,  # iniciar, parar, reiniciar
}

# Tarefas: execução em segundo plano com limites
TAREFAS_EM_SEGUNDO_PLANO = env_bool("CONSOLE_TAREFAS_SEGUNDO_PLANO", True)
TAREFAS_MAX_SIMULTANEAS = int(env("CONSOLE_TAREFAS_MAX", 3))  # as demais esperam como "solicitada"
TAREFAS_MAX_ATIVAS_USUARIO = int(env("CONSOLE_TAREFAS_MAX_USUARIO", 5))
TAREFAS_VALIDADE_S = int(env("CONSOLE_TAREFAS_VALIDADE_S", 600))  # tarefa ativa mais velha = vencida
INTERVALO_COLETA = int(env("CONSOLE_INTERVALO_S", 5))  # métricas e estados
INTERVALO_HTTP = int(env("CONSOLE_INTERVALO_HTTP_S", 15))  # teste HTTP periódico
INTERVALO_PROTOCOLOS = int(env("CONSOLE_INTERVALO_PROTO_S", 30))  # banners TCP

HTTP_URL_TESTE = env("CONSOLE_HTTP_URL", "http://site.empresa.test/")
HTTP_URL_ARQUIVOS = env("CONSOLE_HTTP_ARQUIVOS", "http://site.empresa.test/arquivos/")
DISCO_ARQUIVOS = env("CONSOLE_DISCO_ARQUIVOS", "/srv/portal/arquivos")

# Serviços monitorados: unidade(s) systemd, porta e protocolo do teste de banner
SERVICOS = [
    {
        "chave": "apache",
        "rotulo": "Apache · HTTP",
        "aba": "http",
        "unidades": ["apache2.service"],
        "porta": 80,
        "proto": "http",
    },
    {
        "chave": "vsftpd",
        "rotulo": "vsftpd · FTP",
        "aba": "ftp",
        "unidades": ["vsftpd.service"],
        "porta": 21,
        "proto": "ftp",
    },
    {
        "chave": "postfix",
        "rotulo": "Postfix · SMTP",
        "aba": "email",
        "unidades": ["postfix@-.service", "postfix.service"],
        "porta": 25,
        "proto": "smtp",
    },
    {
        "chave": "dovecot",
        "rotulo": "Dovecot · IMAP",
        "aba": "email",
        "unidades": ["dovecot.service"],
        "porta": 143,
        "proto": "imap",
    },
    {
        "chave": "ssh",
        "rotulo": "OpenSSH · SSH",
        "aba": "ssh",
        "unidades": ["ssh.service"],
        "porta": 22,
        "proto": "ssh",
    },
    {
        "chave": "dns",
        "rotulo": "BIND9 · DNS",
        "aba": "dns",
        "unidades": ["named.service", "bind9.service"],
        "porta": 53,
        "proto": "dns",
    },
    {
        "chave": "dhcp",
        "rotulo": "Kea · DHCPv4",
        "aba": "dhcp",
        "unidades": ["kea-dhcp4-server.service", "isc-kea-dhcp4-server.service"],
        "porta": 67,
        "proto": "dhcp",
    },
]

# FTP (usa o endereço do vsftpd da N1, mesmo com o backend no próprio Debian)
FTP = {
    "host": SERVIDOR["ip"],
    "porta": int(env("CONSOLE_FTP_PORTA", 21)),
    "usuario": env("CONSOLE_FTP_USER", "ftpuser"),
    "senha": env("CONSOLE_FTP_PASSWORD", ""),
    "diretorio": env("CONSOLE_FTP_DIR", "/arquivos"),
    "timeout": 10,
}
ARQUIVOS_EXTENSOES = {e.lower() for e in env_lista("CONSOLE_UPLOAD_EXTENSOES", ".pdf,.txt,.png,.jpg,.csv")}

# E-mail: SMTP/IMAP sem TLS (laboratório isolado). Contas em arquivo JSON à parte.
SMTP = {"host": SERVIDOR["ip"], "porta": int(env("CONSOLE_SMTP_PORTA", 25)), "timeout": 10}
IMAP = {"host": SERVIDOR["ip"], "porta": int(env("CONSOLE_IMAP_PORTA", 143)), "timeout": 10}
EMAIL_DOMINIOS_PERMITIDOS = {d.lower() for d in env_lista("CONSOLE_EMAIL_DOMINIOS", "empresa.test")}
EMAIL_HELO = env("CONSOLE_EMAIL_HELO", "console.empresa.test")


def _carregar_contas():
    caminho = env("CONSOLE_CONTAS_EMAIL", "/etc/console/contas_email.json")
    try:
        with open(caminho, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


CONTAS_EMAIL = _carregar_contas()

# SSH: conta técnica, chave privada e known_hosts fora do repositório
SSH = {
    "host": SERVIDOR["ip"],
    "porta": int(env("CONSOLE_SSH_PORTA", 22)),
    "usuario": env("CONSOLE_SSH_USER", "consolesvc"),
    "chave": env("CONSOLE_SSH_KEY", "/etc/console/ssh/console_ed25519"),
    "known_hosts": env("CONSOLE_SSH_KNOWN_HOSTS", "/etc/console/ssh/known_hosts"),
    "timeout": 8,
}

# Logs técnicos: serviço -> unidade do journal e/ou arquivo
LOGS = {
    "apache": {"rotulo": "Apache (acesso)", "arquivo": "/var/log/apache2/access.log"},
    "apache-erro": {
        "rotulo": "Apache (erros)",
        "arquivo": "/var/log/apache2/error.log",
        "unidade": "apache2.service",
    },
    "vsftpd": {"rotulo": "vsftpd", "unidade": "vsftpd.service", "arquivo": "/var/log/vsftpd.log"},
    "postfix": {"rotulo": "Postfix", "unidade": "postfix@-.service", "arquivo": "/var/log/mail.log"},
    "dovecot": {"rotulo": "Dovecot", "unidade": "dovecot.service"},
    "ssh": {"rotulo": "OpenSSH", "unidade": "ssh.service"},
    "dns": {"rotulo": "BIND9 (DNS)", "unidade": "named.service"},
    "dhcp": {"rotulo": "Kea (DHCPv4)", "unidade": "kea-dhcp4-server.service"},
    "agente": {"rotulo": "Agente de controle (DNS, DHCP, QoS)", "unidade": "console-agente.service"},
}


# DNS interno (BIND9). O console só envia registros estruturados ao agente; o agente gera as zonas.
DNS = {
    "servidor": env("CONSOLE_DNS_SERVIDOR", SERVIDOR["ip"]),
    "porta": int(env("CONSOLE_DNS_PORTA", 53)),
    "zona": env("CONSOLE_DNS_ZONA", "empresa.test"),
    "reversa": env("CONSOLE_DNS_REVERSA", "100.168.192.in-addr.arpa"),
    "redes": env_lista("CONSOLE_DNS_REDES", "192.168.100.0/24"),  # endereços A/PTR só dentro destas redes
    "timeout": 3,
    "max_registros": 100,
    "ttl_padrao": 300,
    # Registros da versão 1 ("original"), aplicados por `manage.py dns_inicializar`.
    "semente": [
        {"zona": "direta", "nome": "ns1", "tipo": "A", "valor": "192.168.100.10", "protegido": True},
        {"zona": "direta", "nome": "site", "tipo": "A", "valor": "192.168.100.10"},
        {"zona": "direta", "nome": "correio", "tipo": "A", "valor": "192.168.100.10"},
        {"zona": "direta", "nome": "console", "tipo": "A", "valor": "192.168.100.10"},
        {"zona": "direta", "nome": "cliente", "tipo": "A", "valor": "192.168.100.20"},
        {"zona": "direta", "nome": "www", "tipo": "CNAME", "valor": "site.empresa.test."},
        {"zona": "direta", "nome": "@", "tipo": "MX", "prio": 10, "valor": "correio.empresa.test."},
        {"zona": "reversa", "nome": "10", "tipo": "PTR", "valor": "site.empresa.test."},
        {"zona": "reversa", "nome": "20", "tipo": "PTR", "valor": "cliente.empresa.test."},
    ],
}


# DHCP interno (Kea DHCPv4). Escuta só na interface da rede interna; o Debian não é anunciado como gateway.
DHCP = {
    "rede": env("CONSOLE_DHCP_REDE", "192.168.100.0/24"),
    "infra": env_lista("CONSOLE_DHCP_INFRA", SERVIDOR["ip"]),  # endereços fixos: fora da faixa e das reservas
    "prazo_verificacao": 8,
    "max_reservas": 50,
    "semente": {
        "pool": [env("CONSOLE_DHCP_POOL_INICIO", "192.168.100.100"), env("CONSOLE_DHCP_POOL_FIM", "192.168.100.150")],
        "validade_s": int(env("CONSOLE_DHCP_VALIDADE_S", 3600)),
        "dns": env_lista("CONSOLE_DHCP_DNS", SERVIDOR["ip"]),
        "dominio": env("CONSOLE_DHCP_DOMINIO", "empresa.test"),
    },
}

# QoS (tc/HTB) na interface da rede interna: serviço exclusivo do projeto.
QOS = {
    "janela_padrao_s": int(env("CONSOLE_QOS_JANELA_S", 60)),  # sem confirmação nesse prazo, o agente reverte
    "protegidas": [("tcp", "origem", 22), ("tcp", "origem", 8443)],  # respostas do SSH e do console: sempre na classe prioritária
    "link_padrao_kbit": int(env("CONSOLE_QOS_LINK_KBIT", 20000)),
    "prazo_verificacao": 6,
}


# Laboratório virtual sob demanda. O console (Debian) só fala com o agente do host físico por HTTP assinado
# (HMAC) na rede host-only; quem executa o VBoxManage é o agente, nunca o console nem o navegador.
LAB = {
    "agente_url": env("CONSOLE_LAB_AGENTE_URL", "http://192.168.56.1:8765"),
    "segredo": env("CONSOLE_LAB_SEGREDO", ""),  # mesmo valor do agente; fica em /etc/console/console.env (0600)
    "timeout_s": 15,  # consultas
    "timeout_acao_s": 600,  # clonar copia o disco: demora; estourou = resultado desconhecido
    "rede_vbox": env("CONSOLE_LAB_REDE_VBOX", "lab"),  # rede interna do VirtualBox dos clones (a mesma do Debian e do Ubuntu)
    "usuario_convidado_prefixo": "lab",
    # Capacidade: o que sobra do host depois de reservar margem para Windows, Debian, Ubuntu-Cliente e serviços.
    "reserva_host_mib": int(env("CONSOLE_LAB_RESERVA_HOST_MIB", 7168)),
    "reserva_host_vcpus": int(env("CONSOLE_LAB_RESERVA_HOST_VCPUS", 2)),
    "sobrecarga_vcpu": float(env("CONSOLE_LAB_SOBRECARGA_VCPU", 1.0)),  # vCPUs não equivalem a núcleos físicos
    "margem_livre_mib": int(env("CONSOLE_LAB_MARGEM_LIVRE_MIB", 512)),  # memória livre real mínima após a reserva
    "margem_disco_gib": 5,
    "max_instancias": int(env("CONSOLE_LAB_MAX_INSTANCIAS", 2)),
    "max_por_usuario": int(env("CONSOLE_LAB_MAX_POR_USUARIO", 1)),
    "max_por_administrador": 2,
    "cota_memoria_usuario_mib": int(env("CONSOLE_LAB_COTA_MEM_MIB", 4096)),
    "prazo_prontidao_s": int(env("CONSOLE_LAB_PRAZO_PRONTIDAO_S", 420)),
    "prazo_desligar_s": 90,
    "intervalo_sondagem_s": 4,
    "catalogo_semente": {
        "imagem": {"nome": "Linux Desktop (Xfce + xrdp)", "versao": "v1", "vm_base": "BASE-LINUX-v1", "sistema": "Ubuntu 26.04 LTS + Xfce + xrdp",
                   "disco_gib": 12, "porta_remota": 3389},
        "perfis": [
            {"nome": "leve", "vcpus": 1, "memoria_mib": 1024, "descricao": "1 vCPU · 1 GiB (cabe com Debian e Ubuntu ligados)"},
            {"nome": "padrao", "vcpus": 2, "memoria_mib": 2048, "descricao": "2 vCPUs · 2 GiB (exige margem: desligue o Ubuntu-Cliente)"},
        ],
    },
}
