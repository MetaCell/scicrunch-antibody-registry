import re
import typing

from keycloak import KeycloakOpenID
from keycloak.exceptions import KeycloakError, KeycloakGetError

from cloudharness import log
from cloudharness.applications import get_configuration
from cloudharness.auth import AuthClient, get_auth_realm, get_server_url
from cloudharness.auth.exceptions import UserNotFound as KeycloakUserNotFound

from accounts_api.schemas import User


class UserNotFound(Exception):
    pass


class UserNotAuthorized(Exception):
    pass


class ValidationError(Exception):
    pass


PROFILE_PREFIX = 'profile--'

# The realm role the portal treats as administrator (portal/constants.py)
ADMIN_ROLE = 'administrator'


def is_admin(user_id: str) -> bool:
    """Whether the user holds the administrator realm role, asked of Keycloak
    (not read from the token), as the portal does, so a revoked role counts at once"""
    try:
        return AuthClient().user_has_realm_role(user_id, ADMIN_ROLE)
    except KeycloakError as e:
        raise Exception("Unhandled Keycloak exception") from e


def get_user(userid: str) -> User:
    try:
        client = AuthClient()
        kc_user = client.get_user(userid)
    except KeycloakUserNotFound as e:
        # AuthClient.get_user reports a missing user with its own exception
        raise UserNotFound(userid) from e
    except KeycloakGetError as e:
        if e.response_code == 404:
            raise UserNotFound(userid)
        raise Exception("Unhandled Keycloak exception") from e
    except KeycloakError as e:
        raise Exception("Unhandled Keycloak exception") from e

    user = map_user(kc_user)
    try:
        current_user = client.get_current_user()
        if not current_user or current_user['id'] != userid:
            user.email = None
    except:  # user not provided
        log.error("Error checking user", exc_info=True)
        user.email = None
    return user


def get_users(query=None) -> typing.List[User]:
    try:
        client = AuthClient()
        kc_users = client.get_users(query or {})
    except KeycloakError as e:
        raise Exception("Unhandled Keycloak exception") from e
    all_users = []
    for kc_user in kc_users:
        auser = map_user(kc_user)
        auser.email = None  # strip out the e-mail address
        all_users.append(auser)

    return all_users


def _first(values):
    """First value of a Keycloak attribute (attributes are lists), or None"""
    try:
        return values[0]
    except (IndexError, TypeError):
        return None


def map_user(kc_user) -> User:
    kc_user = kc_user if isinstance(kc_user, dict) else kc_user.to_dict()
    user = User.model_validate(kc_user)

    attributes = kc_user.get('attributes') or {}
    user.profiles = {k[len(PROFILE_PREFIX):]: attributes[k][0]
                     for k in attributes if attributes[k] and len(k) > len(PROFILE_PREFIX) and k.startswith(PROFILE_PREFIX)}
    user.avatar = _first(attributes.get('avatar'))
    user.website = _first(attributes.get('website'))
    user.orcid = _first(attributes.get('orcid'))
    # Group memberships are not exposed. The connexion version meant to, but
    # its `'userGroups' in kc_user` test never matched on a cloudharness User
    # model, so no response ever carried them.
    return user


def update_user(userid, user: User):
    client = AuthClient()

    try:
        current_user = client.get_current_user()
        # Only your own user. (The connexion version chained `!=` here, which
        # let anyone through who also put the target's id in the body.)
        if current_user['id'] != userid:
            raise UserNotAuthorized
        admin_client = client.get_admin_client()
        updated_user = {
            'firstName': user.first_name or current_user.first_name,
            'lastName': user.last_name or current_user.last_name,
            'username': user.username or current_user.username,
            'attributes': {
                **(current_user.get('attributes') or {}),
                **({(PROFILE_PREFIX + k): user.profiles[k] for k in user.profiles} if user.profiles else {}),
                'avatar': user.avatar,
                'website': user.website,
                'orcid': user.orcid
            }
        }

        admin_client.update_user(userid, updated_user)
        return get_user(userid)
    except KeycloakError as e:
        if e.response_code == 404:
            raise UserNotFound(userid)
        raise Exception("Unhandled Keycloak exception") from e


def validate_password(username: str, old_password: str):
    accounts_app = get_configuration('accounts')
    keycloak_openid = KeycloakOpenID(server_url=get_server_url(),
                                     client_id=accounts_app.webclient.id,
                                     realm_name=get_auth_realm(),
                                     client_secret_key=accounts_app.webclient.secret)
    try:
        keycloak_openid.token(username, old_password)
    except KeycloakError as e:
        if e.response_code == 401:
            raise UserNotAuthorized()
        raise Exception("Unhandled Keycloak exception") from e


def update_password(username: str, new_password: str):
    client = AuthClient()
    admin_client = client.get_admin_client()
    try:
        admin_client.set_user_password(
            admin_client.get_user_id(username=username),
            new_password, temporary=False
        )
    except KeycloakError as e:
        raise Exception(
            "Unhandled Keycloak exception while updating user") from e


def associate_orcid_id(userid: str, orcid: str):
    client = AuthClient()
    admin_client = client.get_admin_client()
    try:
        orcid_no_prefix = orcid.replace("https://orcid.org/", "")

        admin_client.update_user(userid, {"attributes": {"orcid": orcid}})
        admin_client.add_user_social_login(userid, "orcid", orcid_no_prefix, orcid_no_prefix)
    except KeycloakError as e:
        try:
            admin_client.delete_user_social_login(userid, "orcid")
            admin_client.add_user_social_login(userid, "orcid", orcid_no_prefix, orcid_no_prefix)
        except KeycloakError as e:
            raise Exception(
                "Unhandled Keycloak exception while updating user") from e


def validate_orcid_id(orcid: str) -> bool:
    return bool(re.match(r'^https://orcid.org/\d{4}-\d{4}-\d{4}-\d{3}[0-9X]$', orcid))
