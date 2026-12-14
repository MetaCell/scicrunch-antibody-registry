"""
An in-memory stand-in for cloudharness.auth.AuthClient and token validation.

Users are returned as real cloudharness User models, like the real client
does, so the service's handling of those models is exercised for real.
"""
import copy
from unittest import mock

from keycloak.exceptions import KeycloakGetError, KeycloakPutError

from cloudharness.auth.exceptions import UserNotFound as KeycloakUserNotFound
from cloudharness.middleware import _authentication_token, get_authentication_token
from cloudharness.models import User as KcUser

ALICE_ID = "6f1c2a52-6a8e-4b1e-9d2a-0f6f3c1d1a01"
BOB_ID = "0b6c9a7e-2f4d-4a51-8c3b-5e7d9f1a2b02"
CAROL_ID = "4d2e8f60-1c3b-4e7a-9f5d-2a6b8c0e1f03"

ORCID = "https://orcid.org/0000-0002-1825-0097"

# Keycloak user representations
KC_USERS = {
    # a user with every attribute the API maps
    ALICE_ID: {
        "id": ALICE_ID,
        "username": "alice",
        "email": "alice@example.org",
        "firstName": "Alice",
        "lastName": "Liddell",
        "enabled": True,
        "emailVerified": True,
        "createdTimestamp": 1700000000000,
        "attributes": {
            "orcid": [ORCID],
            "avatar": [],
            "website": ["https://alice.example.org"],
            "profile--github": ["https://github.com/alice"],
            "profile--": ["ignored: no profile name"],
            "locale": ["en"],
        },
        "userGroups": [{"id": "g1", "name": "curators", "path": "/curators"}],
    },
    # a user without attributes, like the accounts seen on the dev deployment
    BOB_ID: {
        "id": BOB_ID,
        "username": "bob@example.org",
        "email": "bob@example.org",
        "firstName": "Bob",
        "lastName": "Builder",
    },
    CAROL_ID: {
        "id": CAROL_ID,
        "username": "carol",
        "email": "carol@example.org",
        "firstName": "Carol",
        "lastName": "Danvers",
        "attributes": {"orcid": ["https://orcid.org/0000-0001-5109-3700"]},
    },
}

# Required by the dev realm's user profile (read 2026-12-14). Keycloak
# validates an admin update against the whole profile, so leaving one of these
# out of the payload is an error even when the user has a value.
REQUIRED_PROFILE_FIELDS = ("email", "firstName", "lastName")


def admin_get_user(user_id):
    """KeycloakAdmin.get_user: the raw user representation"""
    if user_id not in KC_USERS:
        raise KeycloakGetError(b'{"error":"User not found"}', response_code=404)
    representation = copy.deepcopy(KC_USERS[user_id])
    representation.pop("userGroups", None)  # added by cloudharness, not Keycloak
    return representation


def admin_update_user(user_id, payload):
    """KeycloakAdmin.update_user, failing as Keycloak 26 did on dev for a partial payload"""
    for field in REQUIRED_PROFILE_FIELDS:
        if not payload.get(field):
            raise KeycloakPutError(
                ('{"field":"%s","errorMessage":"error-user-attribute-required","params":["%s"]}'
                 % (field, field)).encode(), response_code=400)
    return {}


# directly assigned realm roles; carol is the administrator
REALM_ROLES = {
    CAROL_ID: ["administrator", "default-roles-areg"],
    ALICE_ID: ["default-roles-areg", "user"],
}

# bearer token -> decoded claims
TOKENS = {
    "alice-token": {"sub": ALICE_ID, "preferred_username": "alice"},
    "bob-token": {"sub": BOB_ID, "preferred_username": "bob@example.org"},
    "carol-token": {"sub": CAROL_ID, "preferred_username": "carol"},
}


def fake_decode_token(token, **kwargs):
    return TOKENS.get(token)


class FakeAuthClient:
    """Class-level state, reset by reset(): the service creates a new client per call"""
    admin = None
    last_query = None
    role_checks = []  # (user id, role) asked through user_has_realm_role
    fail_with = None  # exception raised by every user lookup

    @classmethod
    def reset(cls):
        cls.admin = mock.MagicMock(name="KeycloakAdmin")
        cls.admin.get_user.side_effect = admin_get_user
        cls.admin.update_user.side_effect = admin_update_user
        cls.last_query = None
        cls.role_checks = []
        cls.fail_with = None

    def get_user(self, user_id, with_details=False):
        if FakeAuthClient.fail_with:
            raise FakeAuthClient.fail_with
        # by id, or by exact username like the real client
        rep = KC_USERS.get(user_id) or next(
            (u for u in KC_USERS.values() if u["username"] == user_id), None)
        if rep is None:
            raise KeycloakUserNotFound(user_id)
        user = KcUser.from_dict(rep)
        # AuthClient always attaches the user's groups
        user.user_groups = user.user_groups or []
        return user

    def get_users(self, query=None, with_details=False):
        if FakeAuthClient.fail_with:
            raise FakeAuthClient.fail_with
        FakeAuthClient.last_query = query
        return [self.get_user(user_id) for user_id in KC_USERS]

    def get_current_user(self):
        # what AuthClient does: decode the token CloudharnessMiddleware stored;
        # without one it looks up user "-1", which does not exist
        claims = TOKENS.get(get_authentication_token())
        return self.get_user(claims["sub"] if claims else "-1")

    def user_has_realm_role(self, user_id, role):
        if FakeAuthClient.fail_with:
            raise FakeAuthClient.fail_with
        FakeAuthClient.role_checks.append((user_id, role))
        return role in REALM_ROLES.get(user_id, [])

    def get_admin_client(self):
        return FakeAuthClient.admin


def set_current_token(token):
    """What CloudharnessMiddleware does for each request"""
    _authentication_token.set(token)


def patch_keycloak(test_case):
    """Install the fakes for the duration of a test"""
    FakeAuthClient.reset()
    set_current_token(None)
    for patch in (
        mock.patch("accounts_api.services.user_service.AuthClient", FakeAuthClient),
        mock.patch("accounts_api.api.decode_token", fake_decode_token),
    ):
        patch.start()
        test_case.addCleanup(patch.stop)
