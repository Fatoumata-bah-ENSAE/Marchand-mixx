from pathlib import Path
import re
from decouple import config, Csv

BASE_DIR = Path(__file__).resolve().parent.parent

# ── Securite ────────────────────────────────────────────────────
SECRET_KEY    = config('SECRET_KEY', default='dev-secret-key-insecure-change-me')
DEBUG         = config('DEBUG', default=False, cast=bool)
ALLOWED_HOSTS = config('ALLOWED_HOSTS', default='127.0.0.1,localhost', cast=Csv())

RENDER_EXTERNAL_HOSTNAME = config('RENDER_EXTERNAL_HOSTNAME', default='')
if RENDER_EXTERNAL_HOSTNAME and RENDER_EXTERNAL_HOSTNAME not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)

CSRF_TRUSTED_ORIGINS = config('CSRF_TRUSTED_ORIGINS', default='', cast=Csv()) or []
if RENDER_EXTERNAL_HOSTNAME:
    origin = f'https://{RENDER_EXTERNAL_HOSTNAME}'
    if origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(origin)
if 'https://*.onrender.com' not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append('https://*.onrender.com')

# ── Applications ─────────────────────────────────────────────────
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'crispy_forms',
    'crispy_bootstrap5',
    'dashboard',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'mixx_dashboard_marchand.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'mixx_dashboard_marchand.wsgi.application'

# ── Base de donnees : SQL Server FREEMONEY ───────────────────────
# Local (WiFi Mixx) : SQL_TRUSTED=yes (Windows Auth)
# Render (cloud)    : SQL_TRUSTED=no  + SQL_USER + SQL_PASSWORD
_sql_trusted = config('SQL_TRUSTED', default='no').lower() in ('yes', 'true', '1')

_db_options = {
    'driver': 'ODBC Driver 17 for SQL Server',
}
if _sql_trusted:
    _db_options['trusted_connection'] = 'yes'

DATABASES = {
    'default': {
        'ENGINE':   'mssql',
        'NAME':     config('SQL_DATABASE', default='FREEMONEY'),
        'HOST':     config('SQL_SERVER',   default='10.0.4.9'),
        'PORT':     config('SQL_PORT',     default='1433'),
        'USER':     config('SQL_USER',     default='') if not _sql_trusted else '',
        'PASSWORD': config('SQL_PASSWORD', default='') if not _sql_trusted else '',
        'OPTIONS':  _db_options,
    }
}

# ── Validation mots de passe ─────────────────────────────────────
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# ── Internationalisation ─────────────────────────────────────────
LANGUAGE_CODE = 'fr-fr'
TIME_ZONE     = 'Africa/Abidjan'
USE_I18N      = True
USE_TZ        = False   # SQL Server n'utilise pas de timezone aware datetimes

# ── Fichiers statiques ───────────────────────────────────────────
STATIC_URL       = '/static/'
STATIC_ROOT      = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATICFILES_STORAGE = 'whitenoise.storage.CompressedStaticFilesStorage'

MEDIA_URL  = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# ── Auth ─────────────────────────────────────────────────────────
DEFAULT_AUTO_FIELD  = 'django.db.models.BigAutoField'
LOGIN_URL           = '/login/'
LOGIN_REDIRECT_URL  = '/marchands/'
LOGOUT_REDIRECT_URL = '/login/'

# ── Crispy Forms ─────────────────────────────────────────────────
CRISPY_ALLOWED_TEMPLATE_PACKS = 'bootstrap5'
CRISPY_TEMPLATE_PACK          = 'bootstrap5'

# ── Cache memoire (simple, pas de base necessaire) ───────────────
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
    }
}

# ── KoboToolbox (proxy image uniquement) ────────────────────────
KOBO_API_TOKEN = config('KOBO_API_TOKEN', default='')
KOBO_BASE_URL  = config('KOBO_BASE_URL',  default='https://kf.kobotoolbox.org')

# ── Token sync (signal local_sync.py → Render) ───────────────────
SYNC_SECRET = config('SYNC_SECRET', default='')

# ── Silencer 404 Chrome DevTools ─────────────────────────────────
IGNORABLE_404_URLS = [re.compile(r'^/\.well-known/')]

# ── Logging ──────────────────────────────────────────────────────
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'simple': {'format': '[%(levelname)s] %(name)s — %(message)s'},
    },
    'handlers': {
        'console': {'class': 'logging.StreamHandler', 'formatter': 'simple'},
    },
    'loggers': {
        'dashboard': {
            'handlers': ['console'],
            'level': 'DEBUG' if DEBUG else 'INFO',
            'propagate': False,
        },
        'django.request': {
            'handlers': ['console'],
            'level': 'ERROR',
            'propagate': False,
        },
    },
}

# ── Securite HTTPS (production uniquement) ───────────────────────
if not DEBUG:
    SECURE_PROXY_SSL_HEADER        = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_SSL_REDIRECT            = True
    SESSION_COOKIE_SECURE          = True
    CSRF_COOKIE_SECURE             = True
    SECURE_HSTS_SECONDS            = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
