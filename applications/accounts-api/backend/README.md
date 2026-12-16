# accounts-api

REST API behind the portal's account page: user profiles, password changes and
ORCID iDs, stored in Keycloak. A stateless [Django Ninja](https://django-ninja.dev/)
app (no database), served by uvicorn on the cloudharness-django image.

The portal frontend reaches it at `/proxy/accounts-api/api/...` through its generated
client (`portal/frontend/src/rest/accounts-api`).

| Method | Path | Auth | |
|---|---|---|---|
| GET | `/api/live`, `/api/ready` | — | probes |
| GET | `/api/users` | bearer, administrator | all users, without e-mails (usernames can be e-mails) |
| GET | `/api/users/{userid}` | bearer | a user by id or username; the e-mail only for yourself, by id |
| PUT | `/api/users/{userid}` | bearer, own id | update your profile |
| PUT | `/api/users/{username}/password` | bearer, own username | change your password, given the old one |
| PUT | `/api/users/{username}/orcid` | bearer, own **id** | associate an ORCID iD (body: a JSON string); it also becomes an ORCID login |

Bearer tokens are Keycloak access tokens for the web client, validated with
`cloudharness.auth.decode_token`. Changes are only allowed to your own account: the path
must match the token's `sub` (or `preferred_username` for the password), otherwise 403.
Administrators are users with the `administrator` realm role, checked with Keycloak as the portal does.
Interactive docs: `/api/docs`; schema: `/api/openapi.json`.

Tests: `python manage.py test` (Keycloak is faked; see `accounts_api/tests/keycloak_fake.py`). The dev
pipeline runs them on the built image (`harness.test.unit` in `../deploy/values-dev.yaml`).
Their expected responses follow what the previous (connexion) version returned on the dev
deployment, except for the deliberate changes listed at the top of `accounts_api/api.py`.

## Layout

* `django_baseapp/`: Django settings, URLs and the ASGI entry point
* `accounts_api/api.py`: the API (`NinjaAPI` instance `accounts_api.api.api`)
* `accounts_api/schemas.py`: request and response bodies
* `accounts_api/services/user_service.py`: the Keycloak calls

These names follow the cloud-harness django-ninja template, which
`harness-generate` relies on to export the schema.

## Develop

From `applications/accounts-api`, in a Python 3.12 environment:

```bash
bash dev-setup.sh          # cloudharness libraries + the locked dependencies
cd backend
python manage.py test      # Keycloak is faked, nothing else needed
```

To run it against a deployment, give it the deployment's values and the Keycloak
admin credentials:

```bash
CH_VALUES_PATH=../../../deployment/helm/values.yaml CH_CURRENT_APP_NAME=accounts-api \
ACCOUNTS_ADMIN_USERNAME=admin ACCOUNTS_ADMIN_PASSWORD=... \
uvicorn --port 8080 django_baseapp.asgi:application
```

After changing endpoints or schemas, refresh `../api/openapi.json` and `../api/openapi.yaml`
with `../genapi.sh`.

## Dependencies

Managed with [uv](https://docs.astral.sh/uv/) 0.13.13, as in the portal (see
[portal/README.md](../../portal/README.md#backend-dependencies) for the details).
`dependencies` in [pyproject.toml](pyproject.toml) is the single source of truth;
[uv.lock](uv.lock) pins the whole tree with hashes and is never edited by hand.

1. Edit `dependencies` in `pyproject.toml`.
2. `uv lock` in this directory.
3. Reinstall (`bash ../dev-setup.sh`) and run the tests.
4. Commit `pyproject.toml` and `uv.lock` together.

Don't use `uv sync`/`uv run`: they would remove the cloudharness libraries, which come
from the base image (locally, from `dev-setup.sh`) and are deliberately not listed.
