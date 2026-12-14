#!/usr/bin/env bash
# Installs the cloudharness libraries (what the cloudharness-base and
# cloudharness-django images provide) and accounts-api's locked dependencies
# into the active Python environment.

CH_DIRECTORY="../../cloud-harness"
CURRENT_DIRECTORY="$(pwd)"
APP_NAME="accounts-api"

install_error () {
    echo "Unable to install $1" 1>&2
    exit 1
}

pip install --upgrade pip || install_error pip
# Same uv as the Dockerfile; older ones can't read backend/pyproject.toml's
# relative exclude-newer.
pip install "uv==0.13.13" || install_error uv

uv pip install -r "$CH_DIRECTORY/libraries/models/requirements.txt" || install_error "models requirements"
uv pip install -r "$CH_DIRECTORY/libraries/cloudharness-common/requirements.txt" || install_error "cloudharness-common requirements"
uv pip install -r "$CH_DIRECTORY/libraries/client/cloudharness_cli/requirements.txt" || install_error "cloudharness_cli requirements"

uv pip install -e "$CH_DIRECTORY/libraries/models" || install_error models
uv pip install -e "$CH_DIRECTORY/libraries/cloudharness-common" || install_error cloudharness-common
uv pip install -e "$CH_DIRECTORY/libraries/client/cloudharness_cli" || install_error cloudharness_cli

uv pip install -r "$CH_DIRECTORY/infrastructure/common-images/cloudharness-django/libraries/cloudharness-django/requirements.txt" || install_error "cloudharness-django requirements"

# Application dependencies from the lock file, then the app itself.
# "uv pip install" rather than "uv sync": sync would remove the cloudharness
# packages installed above. The export goes to a file rather than a process
# substitution, which would hide a failed export and install nothing.
LOCKED_REQUIREMENTS="$(mktemp)"
trap 'rm -f "$LOCKED_REQUIREMENTS"' EXIT
(cd "$CURRENT_DIRECTORY/backend" && uv export --frozen --no-dev --no-emit-project --format requirements-txt --output-file "$LOCKED_REQUIREMENTS" > /dev/null) || install_error "$APP_NAME dependencies (uv export)"
uv pip install -r "$LOCKED_REQUIREMENTS" || install_error "$APP_NAME dependencies"
uv pip install -e "$CURRENT_DIRECTORY/backend" || install_error "$APP_NAME"
