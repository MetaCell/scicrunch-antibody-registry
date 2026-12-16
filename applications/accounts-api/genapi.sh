#!/usr/bin/env bash
# Regenerates api/openapi.json and api/openapi.yaml from the Django Ninja code:
# the same export `harness-generate clients` runs for django-ninja apps. Run it
# in the backend's Python environment (see dev-setup.sh).
#
# The portal's client for this API (portal/frontend/src/rest/accounts-api) is
# generated from api/openapi.yaml. Ninja writes OpenAPI 3.1, which needs
# openapi-generator 7.x (the portal frontend's version), and its paths carry the
# /api prefix, so a regenerated client takes basePath "/proxy/accounts-api" in
# portal/frontend/src/services/UserService.ts instead of "/proxy/accounts-api/api".
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

python backend/manage.py export_openapi_schema \
    --settings django_baseapp.settings \
    --api accounts_api.api.api \
    --output api/openapi.json \
    --indent 2

python -c 'import json, yaml; yaml.dump(json.load(open("api/openapi.json")), open("api/openapi.yaml", "w"))'

echo "Updated api/openapi.json and api/openapi.yaml"
