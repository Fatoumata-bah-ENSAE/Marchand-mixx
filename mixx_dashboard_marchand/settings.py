from pathlib import Path
import dj_database_url
from decouple import config, Csv
import re

BASE_DIR = Path(__file__).resolve().parent.parent

# ── Sécurité ──────────────────────────────────────────────────
SECRET_KEY    = config('SECRET_KEY', default='dev-secret-key-insecure-change-me')
DEBUG         = config('DEBUG', default=False, cast=bool)
ALLOWED_HOSTS = config('ALLOWED_HOSTS', default='127.0.0.1,localhost', cast=Csv())

# Render.com : accepte automatiquement le domaine *.onrender.com
RENDER_EXTERNAL_HOSTNAME = config('RENDER_EXTERNAL_HOSTNAME', default='')
if RENDER_EXTERNAL_HOSTNAME and RENDER_EXTERNAL_HOSTNAME not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)

# CSRF : requis par Django 4+ pour les POST HTTPS (login, formulaires, webhook)
# Sans ces origines autorisées, tout POST depuis le domaine Render renvoie 403/500.
CSRF_TRUSTED_ORIGINS = config(
    'CSRF_TRUSTED_ORIGINS',
    default='',
    cast=Csv(),
) or []
if RENDER_EXTERNAL_HOSTNAME:
    origin = f'https://{RENDER_EXTERNAL_HOSTNAME}'
    if origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(origin)
# Fallback universel pour tous les sous-domaines onrender.com
if 'https://*.onrender.com' not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append('https://*.onrender.com')

# ── Applications ───────────────────────────────────────────────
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
    'sync',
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

# ── Base de données (Neon PostgreSQL) ─────────────────────────
_db_url = config('DATABASE_URL', default='').strip()
if not _db_url:
    _db_url = f'sqlite:///{BASE_DIR / "db.sqlite3"}'

DATABASES = {
    'default': dj_database_url.parse(
        _db_url,
        conn_max_age=600,
        conn_health_checks=True,
    )
}

# ── Validation mots de passe ───────────────────────────────────
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# ── Internationalisation ───────────────────────────────────────
LANGUAGE_CODE = 'fr-fr'
TIME_ZONE     = 'Africa/Abidjan'
USE_I18N      = True
USE_TZ        = True

# ── Fichiers statiques (WhiteNoise) ───────────────────────────
STATIC_URL       = '/static/'
STATIC_ROOT      = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATICFILES_STORAGE = 'whitenoise.storage.CompressedStaticFilesStorage'

# ── Fichiers media (pull_marchand.csv généré automatiquement) ──
MEDIA_URL  = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Chemin du CSV (surchargeable via .env pour déploiement)
PULL_MARCHAND_CSV_PATH = config(
    'PULL_MARCHAND_CSV_PATH',
    default=str(BASE_DIR / 'media' / 'pull_data' / 'pull_marchand.csv')
)

# ── Auth ───────────────────────────────────────────────────────
DEFAULT_AUTO_FIELD  = 'django.db.models.BigAutoField'
LOGIN_URL           = '/login/'
LOGIN_REDIRECT_URL  = '/marchands/'
LOGOUT_REDIRECT_URL = '/login/'

# ── Crispy Forms ───────────────────────────────────────────────
CRISPY_ALLOWED_TEMPLATE_PACKS = 'bootstrap5'
CRISPY_TEMPLATE_PACK          = 'bootstrap5'

# ── Silencer les 404 Chrome DevTools ──────────────────────────
IGNORABLE_404_URLS = [re.compile(r'^/\.well-known/')]

# ── Logging ────────────────────────────────────────────────────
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
        'sync': {
            'handlers': ['console'],
            'level': 'DEBUG' if DEBUG else 'INFO',
            'propagate': False,
        },
        # Affiche la stacktrace des 500 dans les logs Render (sinon silence).
        'django.request': {
            'handlers': ['console'],
            'level': 'ERROR',
            'propagate': False,
        },
        'django.security': {
            'handlers': ['console'],
            'level': 'WARNING',
            'propagate': False,
        },
    },
}

# ── Sécurité HTTPS (production uniquement) ────────────────────
if not DEBUG:
    SECURE_PROXY_SSL_HEADER        = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_SSL_REDIRECT            = True
    SESSION_COOKIE_SECURE          = True
    CSRF_COOKIE_SECURE             = True
    SECURE_HSTS_SECONDS            = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True

# ── KoBoToolbox API ───────────────────────────────────────────
KOBO_API_TOKEN          = config('KOBO_API_TOKEN',          default='')
KOBO_BASE_URL           = config('KOBO_BASE_URL',           default='https://kf.kobotoolbox.org')
KOBO_MARCHAND_ASSET_UID = config('KOBO_MARCHAND_ASSET_UID', default='')
KOBO_OPENER_ASSET_UID   = config('KOBO_OPENER_ASSET_UID',   default='')

# ── Cache (DatabaseCache → Neon PostgreSQL) ───────────────────
# Les données KoboToolbox sont mises en cache pour éviter les appels API
# répétés (10 000+ soumissions = ~90 secondes sans cache).
# Le cache est invalidé automatiquement après chaque sync (webhook/manuel).
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
        'LOCATION': 'django_cache_table',
        'TIMEOUT': 60 * 30,  # 30 minutes par défaut
        'OPTIONS': {
            'MAX_ENTRIES': 50,
        }
    }
}
# Durée du cache en secondes (surchargeable via .env)
KOBO_CACHE_TIMEOUT = config('KOBO_CACHE_TIMEOUT', default=4 * 60 * 60, cast=int)  # 4h

# ── APScheduler (sync automatique de secours toutes les N min) ─
SCHEDULER_ENABLED          = config('SCHEDULER_ENABLED',          default=False, cast=bool)
PULL_CSV_SYNC_INTERVAL_MIN = config('PULL_CSV_SYNC_INTERVAL_MIN', default=30,    cast=int)

# ── Endpoint public CSV (token dans l'URL pour sécuriser) ──────
# URL à mettre dans KoboToolbox Médias : /api/pull-marchand-csv/?token=XXXXX
# Laisser vide désactive la protection (déconseillé en prod)
CSV_API_TOKEN = config('CSV_API_TOKEN', default='')

# ── Webhook KoBoToolbox (secret partagé pour valider les appels)
# Dans KoboToolbox → REST Services → header personnalisé :
#   Nom    : X-Webhook-Secret
#   Valeur : (même valeur que KOBO_WEBHOOK_SECRET ci-dessous)
KOBO_WEBHOOK_SECRET = config('KOBO_WEBHOOK_SECRET', default='')
