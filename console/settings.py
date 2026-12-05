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
}
