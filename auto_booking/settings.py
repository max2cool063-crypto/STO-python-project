from pathlib import Path
import ipaddress
import os

BASE_DIR = Path(__file__).resolve().parent.parent

# SECRET_KEY только из переменной окружения
SECRET_KEY = os.environ["SECRET_KEY"]

# Безопасный дефолт для production
DEBUG = os.getenv("DEBUG", "False") == "True"
ALLOWED_HOSTS = [host.strip() for host in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if host.strip()]

LANGUAGE_CODE = "ru"
TIME_ZONE = "Europe/Moscow"
USE_I18N = True
USE_TZ = True

YANDEX_MAPS_API_KEY = os.getenv("YANDEX_MAPS_API_KEY", "")

INSTALLED_APPS = [
    "jazzmin",
    "auto_booking.apps.SuperuserOnlyAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "booking",
]

# Apply Django's standard password quality checks to flows that call
# django.contrib.auth.password_validation.validate_password().
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

JAZZMIN_SETTINGS = {
    "custom_css": "booking/css/password-visibility.css",
    "custom_js": "booking/js/password-visibility.js",
    "site_title": "СТО Бронирование",
    "site_header": "Администрирование СТО",
    "site_brand": "СТО Booking",
    "welcome_sign": "Добро пожаловать в систему",
    "language_chooser": False,
    "icons": {
        "booking.station": "fas fa-warehouse",
        "booking.appointment": "fas fa-calendar-check",
    },
    "show_sidebar": True,
    "navigation_expanded": True,
    "custom_links": {
        "booking": [{
            "name": "Импорт из РСА",
            "url": "/admin/booking/station/import-rsa/",
            "icon": "fas fa-file-import",
            "permissions": ["booking.view_station"],
        }]
    },
}

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "booking.middleware.StationAccountAccessMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "auto_booking.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "booking.context_processors.yandex_key",
            ],
        },
    }
]

WSGI_APPLICATION = "auto_booking.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("POSTGRES_DB"),
        "USER": os.getenv("POSTGRES_USER"),
        "PASSWORD": os.getenv("POSTGRES_PASSWORD"),
        "HOST": os.getenv("POSTGRES_HOST", "db"),
        "PORT": int(os.getenv("POSTGRES_PORT", 5432)),
    }
}

# Authentication rate limiting must use a cache shared by all Gunicorn workers.
# Docker Compose provides REDIS_URL=redis://redis:6379/1. Local non-Docker
# development can leave it unset and use Django's default local cache.
REDIS_URL = os.getenv("REDIS_URL", "")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
        }
    }

# X-Forwarded-For is ignored by default. If a reverse proxy is configured,
# explicitly enable trust and list only the proxy networks that are allowed
# to provide the header.
RATE_LIMIT_TRUST_X_FORWARDED_FOR = os.getenv("RATE_LIMIT_TRUST_X_FORWARDED_FOR", "False") == "True"
RATE_LIMIT_TRUSTED_PROXIES = tuple(
    ipaddress.ip_network(value.strip(), strict=False)
    for value in os.getenv("RATE_LIMIT_TRUSTED_PROXIES", "").split(",")
    if value.strip()
)

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Django 5.1 removed STATICFILES_STORAGE. Configure the WhiteNoise backend via
# the STORAGES alias so collectstatic really creates hashed/compressed assets.
# Jazzmin uses one directory path as a JavaScript theme prefix, so the project
# storage keeps strict manifest lookups for files while allowing that exact base.
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "auto_booking.storage.JazzminCompatibleCompressedManifestStaticFilesStorage",
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_REDIRECT_URL = "/accounts/post-login/"
LOGOUT_REDIRECT_URL = "/"
LOGIN_URL = "/accounts/login/"

EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", 587))
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True") == "True"
EMAIL_USE_SSL = os.getenv("EMAIL_USE_SSL", "False") == "True"
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = EMAIL_HOST_USER
DEFAULT_CHARSET = "utf-8"
EMAIL_TIMEOUT = 20

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "application": {"format": "{asctime} {levelname} {name} {message}", "style": "{"},
    },
    "handlers": {
        "application_console": {"class": "logging.StreamHandler", "formatter": "application"},
    },
    "loggers": {
        "booking": {"handlers": ["application_console"], "level": "INFO", "propagate": False},
    },
}

_trusted = os.getenv("CSRF_TRUSTED_ORIGINS", "http://localhost:8000")
CSRF_TRUSTED_ORIGINS = [o.strip() for o in _trusted.split(",") if o.strip()]

# Production HTTPS hardening is controlled by env so local HTTP development remains possible.
SECURE_SSL_REDIRECT = os.getenv("SECURE_SSL_REDIRECT", "False") == "True"
# Docker probes this exact endpoint over the container's internal HTTP socket.
# Keep the exemption narrow so user-facing traffic is still redirected to HTTPS.
SECURE_REDIRECT_EXEMPT = [r"^healthz/$"]
SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "False") == "True"
CSRF_COOKIE_SECURE = os.getenv("CSRF_COOKIE_SECURE", "False") == "True"
SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = os.getenv("SECURE_HSTS_INCLUDE_SUBDOMAINS", "False") == "True"
SECURE_HSTS_PRELOAD = os.getenv("SECURE_HSTS_PRELOAD", "False") == "True"
SECURE_REFERRER_POLICY = os.getenv("SECURE_REFERRER_POLICY", "same-origin")
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https")
    if os.getenv("SECURE_PROXY_SSL_HEADER", "False") == "True"
    else None
)

SMS_BACKEND = os.getenv("SMS_BACKEND", "disabled").strip().lower()
SMS_RU_API_ID = os.getenv("SMS_RU_API_ID", "").strip()
SMS_RU_SENDER = os.getenv("SMS_RU_SENDER", "").strip()
