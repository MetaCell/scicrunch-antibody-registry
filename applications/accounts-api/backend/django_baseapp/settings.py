"""
Django settings for accounts-api.

accounts-api is a stateless proxy in front of the Keycloak admin API: it has
no database, no sessions, no admin site and no static files. That is why these
settings do NOT import cloudharness_django.settings the way the portal does.
That module configures a database from harness.database (accounts-api has
none, so it fails at import time in the cluster) and installs
BearerTokenMiddleware, which mirrors every caller into Django's user tables.
"""

import os
import secrets
import tempfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Nothing in this service signs data (no sessions, no CSRF, no messages), so
# the key does not need to be shared between workers or kept across restarts.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or secrets.token_urlsafe(50)

# The cloudharness-django base image sets PRODUCTION=true.
DEBUG = not os.environ.get("PRODUCTION")

# Requests arrive with the public api.accounts host, the portal's
# /proxy/accounts-api host, and the bare service name from probes.
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    # ninja: export_openapi_schema (used by harness-generate) and the docs page
    "ninja",
    "accounts_api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    # Stores the caller's bearer token for cloudharness.auth.AuthClient, which
    # the user service uses to resolve the current user.
    "cloudharness.middleware.django.CloudharnessMiddleware",
]

ROOT_URLCONF = "django_baseapp.urls"

# Only for the API docs page (/api/docs). Its Swagger UI assets are ninja's
# bundled copies, served from the package by django_baseapp.urls.
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
    },
]
STATIC_URL = "/static/"
ASGI_APPLICATION = "django_baseapp.asgi.application"

DATABASES = {}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

# cloudharness.auth caches the Keycloak realm public key under
# PERSISTENT_ROOT. Keep it in the container's temporary directory so a rotated
# realm key is picked up again on the next restart.
PERSISTENT_ROOT = os.path.join(tempfile.gettempdir(), "accounts-api")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
