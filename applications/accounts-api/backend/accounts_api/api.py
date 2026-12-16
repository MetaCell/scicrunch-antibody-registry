"""
accounts-api: the user account endpoints behind the portal's account page.

The paths, operation ids, JSON property names and success responses are the
ones the connexion version had, so the portal frontend's generated client
(frontend/src/rest/accounts-api) keeps working unchanged.

Differences from the connexion version, on purpose:
- a caller can only change their own account (profile, password, ORCID iD);
  the connexion version let any signed-in user link their ORCID login to
  someone else's account
- only administrators can list all users
- a profile save changes only what the request carries (the connexion version
  cleared avatar and website on every save, as the portal never sends them),
  and sends Keycloak the whole user, which Keycloak 26 requires
- an unknown user is a 404 (it was a 500 carrying the Python traceback)
- handled errors are {"description": ...} objects, which is what the portal
  shows to the user, rather than bare JSON strings
"""
import json
from typing import Optional

from django.http import HttpRequest
from ninja import NinjaAPI, Router
from ninja.errors import ValidationError
from ninja.security import HttpBearer

from cloudharness import log
from cloudharness.auth import decode_token

from accounts_api.schemas import Error, GetUsers200Response, UpdatePassword, User
from accounts_api.services import user_service


class BearerAuth(HttpBearer):
    """
    A Keycloak access token for the web client: signature, audience and expiry
    checked by cloudharness, as connexion did with
    x-bearerInfoFunc: cloudharness.auth.decode_token. The decoded claims end up
    in request.auth.
    """

    def authenticate(self, request: HttpRequest, token: str) -> Optional[dict]:
        return decode_token(token)


api = NinjaAPI(
    title="accounts_api",
    version="0.1.0",
    description="Accounts rest api",
    urls_namespace="accounts_api",
    docs_url="/docs",
)


def _error(request: HttpRequest, status: int, description: str):
    return api.create_response(request, {"description": description}, status=status)


@api.exception_handler(ValidationError)
def validation_error(request: HttpRequest, exc: ValidationError):
    # connexion answered malformed requests with 400; ninja's default is 422
    return api.create_response(
        request, {"description": "Invalid request", "detail": exc.errors}, status=400
    )


@api.exception_handler(user_service.UserNotFound)
def user_not_found(request: HttpRequest, exc: user_service.UserNotFound):
    return _error(request, 404, "User not found")


@api.exception_handler(user_service.UserNotAuthorized)
def user_not_authorized(request: HttpRequest, exc: user_service.UserNotAuthorized):
    return _error(request, 403, "User not authorized")


@api.exception_handler(Exception)
def unhandled_error(request: HttpRequest, exc: Exception):
    log.error(str(exc), exc_info=True)
    return api.create_response(
        request, {"description": str(exc), "type": type(exc).__name__}, status=500
    )


def _require_own_id(request: HttpRequest, user_id: str):
    """The path names the caller's own Keycloak user id"""
    if request.auth.get("sub") != user_id:
        raise user_service.UserNotAuthorized()


def _require_own_username(request: HttpRequest, username: str):
    """The path names the caller's own username (Keycloak stores usernames lowercased)"""
    if (request.auth.get("preferred_username") or "").lower() != username.lower():
        raise user_service.UserNotAuthorized()


# --- infrastructure ---------------------------------------------------------

@api.get("/live", response=str, tags=["infrastructure"], operation_id="live",
         summary="Test if application is healthy")
def live(request: HttpRequest):
    return "OK"


@api.get("/ready", response=str, tags=["infrastructure"], operation_id="ready",
         summary="Test if application is ready to take requests")
def ready(request: HttpRequest):
    return "OK"


# --- users ------------------------------------------------------------------

users = Router(auth=BearerAuth(), tags=["users"])


@users.get("/users", response={200: GetUsers200Response, 403: Error}, operation_id="get_users",
           summary="Get the list of users (administrators only)", by_alias=True, exclude_none=True)
def get_users(request: HttpRequest):
    """
    Public information of all users, e-mail addresses left out. Administrators
    only: usernames are often e-mail addresses themselves.
    """
    # The connexion version declared a query_string filter but never passed it
    # on, so this always listed every user. Forwarding it as a Keycloak search
    # would also match e-mail addresses, so it is left out.
    if not user_service.is_admin(request.auth["sub"]):
        raise user_service.UserNotAuthorized()
    return {"users": user_service.get_users()}


@users.get("/users/{userid}", response={200: User, 404: Error}, operation_id="getUser",
           summary="Get a user's public information", by_alias=True, exclude_none=True)
def get_user(request: HttpRequest, userid: str):
    """userid: a user id or username. The e-mail address is only returned to the user themselves, by id."""
    return user_service.get_user(userid)


@users.put("/users/{userid}", response={200: User, 403: Error, 404: Error}, operation_id="updateUser",
           summary="Update your own user", by_alias=True, exclude_none=True)
def update_user(request: HttpRequest, userid: str, user: User):
    """userid: your own user id"""
    _require_own_id(request, userid)
    return user_service.update_user(userid, user)


@users.put("/users/{username}/password", response={204: None, 400: Error, 403: Error},
           operation_id="users_username_password_put", summary="Change your own password")
def change_password(request: HttpRequest, username: str, passwords: UpdatePassword):
    """username: your own username. 400 when old_password is not the current password."""
    _require_own_username(request, username)
    try:
        user_service.validate_password(username, passwords.old_password)
    except user_service.UserNotAuthorized:
        return 400, {"description": "Wrong password"}

    user_service.update_password(username, passwords.new_password)
    return 204, None


def _json_string_body(request: HttpRequest) -> Optional[str]:
    """The request body if it is a JSON string, else None"""
    try:
        value = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return value if isinstance(value, str) else None


@users.put("/users/{username}/orcid", response={204: None, 400: Error, 403: Error},
           operation_id="users_username_orcid_put", summary="Associate an ORCID iD with your own user",
           openapi_extra={"requestBody": {
               "content": {"application/json": {"schema": {"type": "string"}}},
               "required": True,
           }})
def associate_orcid(request: HttpRequest, username: str):
    """
    username: your own user id (the parameter keeps its historical name).
    The body is the ORCID iD as a JSON string: "https://orcid.org/XXXX-XXXX-XXXX-XXXX".
    It also becomes an ORCID login for the account.
    """
    _require_own_id(request, username)
    orcid = _json_string_body(request)
    if orcid is None or not user_service.validate_orcid_id(orcid):
        return 400, {"description": "Invalid ORCID ID"}
    user_service.associate_orcid_id(username, orcid)
    return 204, None


api.add_router("", users)
