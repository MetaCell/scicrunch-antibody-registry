# coding: utf-8

import sys

from setuptools import find_packages, setup

NAME = "portal"
VERSION = "1.0.0"

# ---------------------------------------------------------------------------
# REQUIRES is the single source of truth for the backend's Python dependencies.
# requirements.txt is COMPILED from it and must never be edited by hand.
#
# After changing this list, regenerate the lockfile from this directory:
#
#     uv pip compile setup.py -o requirements.txt \
#         --generate-hashes --universal --python-version 3.12
#
# then reinstall and run the tests. See ../README.md#backend-dependencies.
# ---------------------------------------------------------------------------
REQUIRES = [
    # Pinned exactly: the portal is a deployed application rather than a
    # redistributable library, so there is no reason to run against anything
    # other than the versions it was tested with.
    #
    # Django itself is installed by the cloudharness-django base image as an
    # unpinned `Django>=5`. Pinning it here means the portal runs a known
    # version rather than whatever happened to be current when that image was
    # last built. 6.1 is not reachable yet: django-prometheus still declares
    # `Django<6.1`.
    "Django==6.0.11",
    # 3.x hard-pins tablib==3.5.0, which carries a stored-XSS advisory in its
    # HTML export (fixed in tablib 3.10, reachable only through
    # django-import-export 4.x). Until that migration is done, HTML is left
    # out of IMPORT_EXPORT_FORMATS in portal/settings.py.
    "django-import-export==3.3.9",
    "django-ninja==1.6.5",
    "django-prometheus==2.5.0",  # 2.4.1 caps at Django<6.0
    "django-simple-history==3.13.0",
    "gdown==5.2.2",
    "pandas==2.3.3",
    "pillow==13.0.0",
    # Django's PostgreSQL driver, with the connection pool configured in
    # portal/settings.py. Django picks psycopg 3 over psycopg2 when both are
    # installed.
    "psycopg[binary,pool]==3.3.10",
    # Not used by Django any more, but cloudharness_django.middleware imports
    # psycopg2.errors at load time.
    "psycopg2-binary==2.9.13",
    "sentry-sdk[django]==2.78.0",
    # Security floors for packages the portal never imports itself but pulls
    # in transitively. Each one keeps the resolver away from releases with a
    # known advisory; drop an entry once its parent requires a patched
    # release on its own.
    "certifi>=2026.10.18",  # via requests, sentry-sdk
    "filelock>=4.3.0",  # via gdown
    "idna>=3.15",  # via requests
    "requests>=2.33.0",  # via gdown
    "soupsieve>=4.0.0",  # via beautifulsoup4 -> gdown
    "sqlparse>=0.6.0",  # via django
    "urllib3>=2.8.0",  # via requests, sentry-sdk
]

setup(
    name=NAME,
    version=VERSION,
    description="portal",
    author_email="developers@metacell.us",
    url="",
    keywords=["OpenAPI", "portal"],
    install_requires=REQUIRES,
    packages=find_packages(),
    include_package_data=True,
    long_description="Antibody Registry web application",
)
