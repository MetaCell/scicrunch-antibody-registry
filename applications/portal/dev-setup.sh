#!/usr/bin/env bash

CURRENT_PATH=$(pwd)
CH_DIRECTORY="../../cloud-harness"
INSTALL_PYTEST=false
CURRENT_DIRECTORY="$(pwd)"
APP_NAME="portal"

pip_upgrade_error() {
    echo "Unable to upgrade pip"
    exit 1
}

install_error () {
    echo "Unable to install $1" 1>&2
    exit 1
}

while getopts ch_directory:pytest arg;
do
    case "$arg" in
        ch_directory) CH_DIRECTORY=${OPTARG};;
        pytest) INSTALL_PYTEST=true;;
    esac
done

pip install --upgrade pip || pip_upgrade_error
# Same uv as the Dockerfile; older ones can't read backend/pyproject.toml's
# relative exclude-newer.
pip install "uv==0.13.13" || pip_upgrade_error

# Install pip dependencies from cloudharness-base-debian image

if $INSTALL_PYTEST; then
    uv pip install pytest || install_error pytest
fi

uv pip install -r "$CH_DIRECTORY/libraries/models/requirements.txt" || install_error "models requirements"
uv pip install -r "$CH_DIRECTORY/libraries/cloudharness-common/requirements.txt" || install_error "cloudharness-common requirements"
uv pip install -r "$CH_DIRECTORY/libraries/client/cloudharness_cli/requirements.txt" || install_error "cloudharness_cli requirements"

uv pip install -e "$CH_DIRECTORY/libraries/models" || install_error models
uv pip install -e "$CH_DIRECTORY/libraries/cloudharness-common" || install_error cloudharness-common
uv pip install -e "$CH_DIRECTORY/libraries/client/cloudharness_cli" || install_error cloudharness_cli

# Install pip dependencies from cloudharness-django image

uv pip install -e "$CH_DIRECTORY/infrastructure/common-images/cloudharness-django/libraries/cloudharness-django" || install_error cloudharness-django

# Install application dependencies from the lock file, then the app itself.
# "uv pip install" rather than "uv sync": sync would remove the cloudharness
# packages installed above.

LOCKED_REQUIREMENTS="$(mktemp)"
trap 'rm -f "$LOCKED_REQUIREMENTS"' EXIT
(cd "$CURRENT_DIRECTORY/backend" && uv export --frozen --no-dev --no-emit-project --format requirements-txt --output-file "$LOCKED_REQUIREMENTS" > /dev/null) || install_error "$APP_NAME dependencies (uv export)"
uv pip install -r "$LOCKED_REQUIREMENTS" || install_error "$APP_NAME dependencies"
uv pip install -e "$CURRENT_DIRECTORY/backend" || install_error "$APP_NAME"
