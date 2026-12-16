"""
Endpoint tests, through Django's full middleware stack (unlike ninja's
TestClient), so CloudharnessMiddleware has to hand the caller's token to the
user service for "who is the current user" to work.

Expected responses follow what the connexion version returned on the dev
deployment (recorded 2026-12-14), except where the module docstring of
accounts_api.api says otherwise.

Run from the backend directory: python manage.py test
"""
import json
from unittest import mock

from django.test import AsyncClient, Client, SimpleTestCase
from keycloak.exceptions import KeycloakAuthenticationError, KeycloakGetError

from accounts_api.tests.keycloak_fake import (
    ALICE_ID, BOB_ID, CAROL_ID, ORCID, FakeAuthClient, patch_keycloak,
)


def auth(token):
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


class ApiTestCase(SimpleTestCase):
    def setUp(self):
        patch_keycloak(self)
        self.client = Client()

    @property
    def admin(self):
        return FakeAuthClient.admin

    def put_json(self, path, body, token="alice-token"):
        return self.client.put(path, json.dumps(body), content_type="application/json", **auth(token))

    def assert_no_keycloak_writes(self):
        for method in ("update_user", "set_user_password", "add_user_social_login",
                       "delete_user_social_login"):
            getattr(self.admin, method).assert_not_called()


class InfrastructureTest(ApiTestCase):
    def test_probes_need_no_token(self):
        for path in ("/api/live", "/api/ready"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), "OK")

    def test_openapi_operation_ids(self):
        schema = self.client.get("/api/openapi.json").json()
        operation_ids = {
            op["operationId"] for path in schema["paths"].values() for op in path.values()
        }
        # the method names of the portal's generated client derive from these
        self.assertEqual(operation_ids, {
            "live", "ready", "get_users", "getUser", "updateUser",
            "users_username_password_put", "users_username_orcid_put",
        })

    def test_users_endpoints_are_documented_as_secured(self):
        schema = self.client.get("/api/openapi.json").json()
        for path, operations in schema["paths"].items():
            for method, operation in operations.items():
                with self.subTest(path=path, method=method):
                    secured = path.startswith("/api/users")
                    self.assertEqual(bool(operation.get("security")), secured)

    def test_docs_page_and_its_assets(self):
        self.assertEqual(self.client.get("/api/docs").status_code, 200)
        for asset in ("swagger-ui.css", "swagger-ui-bundle.js", "swagger-ui-init.js"):
            with self.subTest(asset=asset):
                self.assertEqual(self.client.get(f"/static/ninja/{asset}").status_code, 200)

    def test_static_route_serves_only_ninja_assets(self):
        with self.assertLogs("django.security", level="ERROR"):
            response = self.client.get("/static/ninja/../../django_baseapp/settings.py")
        self.assertEqual(response.status_code, 400)  # SuspiciousFileOperation
        self.assertEqual(self.client.get("/static/other/file.js").status_code, 404)

    def test_removed_create_user_stub(self):
        # POST /users was an unimplemented stub (a 500 on dev)
        response = self.client.post("/api/users", "{}", content_type="application/json",
                                    **auth("alice-token"))
        self.assertEqual(response.status_code, 405)


class AuthenticationTest(ApiTestCase):
    ENDPOINTS = [
        ("get", "/api/users", None),
        ("get", f"/api/users/{ALICE_ID}", None),
        ("put", f"/api/users/{ALICE_ID}", {"firstName": "Mallory"}),
        ("put", "/api/users/alice/password", {"old_password": "a", "new_password": "b"}),
        ("put", f"/api/users/{ALICE_ID}/orcid", ORCID),
    ]

    def _call(self, method, path, body, **headers):
        if body is None:
            return getattr(self.client, method)(path, **headers)
        return getattr(self.client, method)(
            path, json.dumps(body), content_type="application/json", **headers
        )

    def test_users_endpoints_need_a_token(self):
        for method, path, body in self.ENDPOINTS:
            with self.subTest(method=method, path=path):
                response = self._call(method, path, body)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json(), {"detail": "Unauthorized"})
        self.assert_no_keycloak_writes()

    def test_users_endpoints_reject_an_invalid_token(self):
        for method, path, body in self.ENDPOINTS:
            for header in ("Bearer forged-token", "Bearer ", "Basic YWxpY2U6c2VjcmV0", "alice-token"):
                with self.subTest(method=method, path=path, header=header):
                    response = self._call(method, path, body, HTTP_AUTHORIZATION=header)
                    self.assertEqual(response.status_code, 401)
        self.assert_no_keycloak_writes()

    def test_token_cookie_alone_is_not_enough(self):
        # CloudharnessMiddleware also reads the kc-access cookie, but the API
        # requires the Authorization header, as connexion's bearerAuth did
        self.client.cookies["kc-access"] = "alice-token"
        self.assertEqual(self.client.get(f"/api/users/{ALICE_ID}").status_code, 401)


class GetUserTest(ApiTestCase):
    def test_own_user_by_id(self):
        # the shape the dev deployment returns for a user without attributes
        response = self.client.get(f"/api/users/{BOB_ID}", **auth("bob-token"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "id": BOB_ID,
            "username": "bob@example.org",
            "email": "bob@example.org",
            "firstName": "Bob",
            "lastName": "Builder",
            "profiles": {},
        })

    def test_own_user_by_username_hides_email(self):
        # as on dev: the email is only returned when asking by id
        response = self.client.get("/api/users/bob@example.org", **auth("bob-token"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], BOB_ID)
        self.assertNotIn("email", response.json())

    def test_other_user_hides_email(self):
        response = self.client.get(f"/api/users/{ALICE_ID}", **auth("bob-token"))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("email", response.json())
        self.assertEqual(response.json()["firstName"], "Alice")

    def test_attributes(self):
        response = self.client.get(f"/api/users/{ALICE_ID}", **auth("alice-token"))
        self.assertEqual(response.json(), {
            "id": ALICE_ID,
            "username": "alice",
            "email": "alice@example.org",
            "firstName": "Alice",
            "lastName": "Liddell",
            "profiles": {"github": "https://github.com/alice"},
            "website": "https://alice.example.org",
            "orcid": ORCID,
        })

    def test_group_memberships_are_not_exposed(self):
        response = self.client.get(f"/api/users/{ALICE_ID}", **auth("bob-token"))
        self.assertNotIn("groups", response.json())

    def test_unknown_user(self):
        # was a 500 with the Python traceback in the body
        for user in ("3b0c5c1e-0000-4000-8000-000000000001", "no-such-user"):
            with self.subTest(user=user):
                response = self.client.get(f"/api/users/{user}", **auth("alice-token"))
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json(), {"description": "User not found"})

    def test_keycloak_failure(self):
        FakeAuthClient.fail_with = KeycloakGetError("boom", response_code=503)
        with self.assertLogs(level="ERROR"):
            response = self.client.get(f"/api/users/{ALICE_ID}", **auth("alice-token"))
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {"description": "Unhandled Keycloak exception", "type": "Exception"})


class AsgiTest(ApiTestCase):
    async def test_own_user_includes_email_under_asgi(self):
        # production runs under uvicorn: the token has to reach the service
        # through the ASGI handler's thread hops as well
        response = await AsyncClient().get(
            f"/api/users/{ALICE_ID}", headers={"Authorization": "Bearer alice-token"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["email"], "alice@example.org")

    async def test_ownership_check_under_asgi(self):
        response = await AsyncClient().put(
            f"/api/users/{ALICE_ID}/orcid", json.dumps(ORCID), content_type="application/json",
            headers={"Authorization": "Bearer bob-token"},
        )
        self.assertEqual(response.status_code, 403)


class GetUsersTest(ApiTestCase):
    def test_administrators_get_all_users_without_emails(self):
        response = self.client.get("/api/users", **auth("carol-token"))
        self.assertEqual(response.status_code, 200)
        users = response.json()["users"]
        self.assertEqual([u["username"] for u in users], ["alice", "bob@example.org", "carol"])
        for user in users:
            self.assertNotIn("email", user)
            self.assertNotIn("groups", user)
        self.assertEqual(FakeAuthClient.last_query, {})
        # the role is asked of Keycloak for the caller
        self.assertEqual(FakeAuthClient.role_checks, [(CAROL_ID, "administrator")])

    def test_other_users_are_refused(self):
        # usernames are often e-mail addresses (bob's is)
        for token in ("alice-token", "bob-token"):
            with self.subTest(token=token):
                response = self.client.get("/api/users", **auth(token))
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json(), {"description": "User not authorized"})
        self.assertIsNone(FakeAuthClient.last_query)  # Keycloak never listed

    def test_query_string_is_not_a_keycloak_search(self):
        # a Keycloak search would match e-mail addresses too
        response = self.client.get("/api/users?query_string=alice@example.org", **auth("carol-token"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(FakeAuthClient.last_query, {})

    def test_keycloak_failure_while_checking_the_role(self):
        FakeAuthClient.fail_with = KeycloakGetError("down", response_code=503)
        with self.assertLogs(level="ERROR"):
            response = self.client.get("/api/users", **auth("carol-token"))
        self.assertEqual(response.status_code, 500)
        self.assertIsNone(FakeAuthClient.last_query)


class UpdateUserTest(ApiTestCase):
    def test_update_own_user(self):
        # what the portal sends: its user object, unknown properties included
        body = {"firstName": "Alicia", "lastName": "", "email": "alice@example.org",
                "orcid": ORCID, "preferredUsername": "alice", "realmAccess": {"roles": ["user"]}}
        response = self.put_json(f"/api/users/{ALICE_ID}", body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], ALICE_ID)
        self.assertEqual(response.json()["email"], "alice@example.org")

        user_id, payload = self.admin.update_user.call_args.args
        self.assertEqual(user_id, ALICE_ID)
        self.assertEqual(payload["firstName"], "Alicia")
        self.assertEqual(payload["lastName"], "Liddell")  # empty keeps the current one
        self.assertEqual(payload["attributes"]["orcid"], [ORCID])
        self.assertEqual(payload["attributes"]["website"], ["https://alice.example.org"])  # not sent: kept

    def test_portal_save_request(self):
        # the request the account page sent on dev, which Keycloak refused
        # with error-user-attribute-required for email
        response = self.put_json(f"/api/users/{BOB_ID}",
                                 {"firstName": "Bob", "lastName": "Builder-Smith", "email": "bob@example.org"},
                                 token="bob-token")
        self.assertEqual(response.status_code, 200)
        user_id, payload = self.admin.update_user.call_args.args
        self.assertEqual((payload["email"], payload["firstName"], payload["lastName"]),
                         ("bob@example.org", "Bob", "Builder-Smith"))

    def test_email_is_not_changed_here(self):
        response = self.put_json(f"/api/users/{ALICE_ID}", {"email": "mallory@example.org"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.admin.update_user.call_args.args[1]["email"], "alice@example.org")

    def test_update_another_user(self):
        response = self.put_json(f"/api/users/{ALICE_ID}", {"firstName": "Mallory"}, token="bob-token")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"description": "User not authorized"})
        self.assert_no_keycloak_writes()

    def test_update_another_user_naming_them_in_the_body(self):
        # let through by the connexion version's chained comparison
        response = self.put_json(f"/api/users/{ALICE_ID}", {"id": ALICE_ID, "firstName": "Mallory"},
                                 token="bob-token")
        self.assertEqual(response.status_code, 403)
        self.assert_no_keycloak_writes()

    def test_update_own_user_with_another_id_in_the_body(self):
        # the path decides which user is updated
        response = self.put_json(f"/api/users/{ALICE_ID}", {"id": BOB_ID, "firstName": "Alicia"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.admin.update_user.call_args.args[0], ALICE_ID)

    def test_malformed_body(self):
        for body in ({"profiles": "github"}, {"firstName": ["Alice"]}, ["not", "an", "object"]):
            with self.subTest(body=body):
                response = self.put_json(f"/api/users/{ALICE_ID}", body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["description"], "Invalid request")
        self.assert_no_keycloak_writes()

    def test_keycloak_rejects_the_update(self):
        self.admin.update_user.side_effect = KeycloakGetError("conflict", response_code=409)
        with self.assertLogs(level="ERROR"):
            response = self.put_json(f"/api/users/{ALICE_ID}", {"firstName": "Alicia"})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["description"], "Unhandled Keycloak exception")


class PasswordTest(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.openid = mock.MagicMock(name="KeycloakOpenID")
        for patch in (
            mock.patch("accounts_api.services.user_service.KeycloakOpenID", return_value=self.openid),
            mock.patch("accounts_api.services.user_service.get_configuration"),
            mock.patch("accounts_api.services.user_service.get_server_url", return_value="http://kc"),
            mock.patch("accounts_api.services.user_service.get_auth_realm", return_value="areg"),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.admin.get_user_id.return_value = ALICE_ID

    def put_password(self, body, username="alice", token="alice-token"):
        return self.put_json(f"/api/users/{username}/password", body, token=token)

    def test_change_own_password(self):
        response = self.put_password({"old_password": "old", "new_password": "new"})
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        self.openid.token.assert_called_once_with("alice", "old")
        self.admin.get_user_id.assert_called_once_with(username="alice")
        self.admin.set_user_password.assert_called_once_with(ALICE_ID, "new", temporary=False)

    def test_username_is_case_insensitive(self):
        response = self.put_password({"old_password": "old", "new_password": "new"}, username="Alice")
        self.assertEqual(response.status_code, 204)

    def test_wrong_old_password(self):
        self.openid.token.side_effect = KeycloakAuthenticationError("invalid_grant", response_code=401)
        response = self.put_password({"old_password": "wrong", "new_password": "new"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"description": "Wrong password"})
        self.admin.set_user_password.assert_not_called()

    def test_another_users_password(self):
        # not even tried against Keycloak: no password guessing through here
        response = self.put_password({"old_password": "guess", "new_password": "new"}, token="bob-token")
        self.assertEqual(response.status_code, 403)
        self.openid.token.assert_not_called()
        self.assert_no_keycloak_writes()

    def test_own_email_is_not_the_username(self):
        # bob's username happens to be his email; alice's is not
        response = self.put_password({"old_password": "old", "new_password": "new"},
                                     username="alice@example.org")
        self.assertEqual(response.status_code, 403)

    def test_missing_field(self):
        for body in ({"new_password": "new"}, {"old_password": "old"}, {}):
            with self.subTest(body=body):
                self.assertEqual(self.put_password(body).status_code, 400)
        self.openid.token.assert_not_called()


class OrcidTest(ApiTestCase):
    def put_orcid(self, raw_body, user_id=ALICE_ID, token="alice-token"):
        return self.client.put(f"/api/users/{user_id}/orcid", raw_body,
                               content_type="application/json", **auth(token))

    def test_associate_own_orcid(self):
        # the portal's axios client sends the ORCID iD as a JSON string
        response = self.put_orcid(json.dumps(ORCID))
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        user_id, payload = self.admin.update_user.call_args.args
        self.assertEqual((user_id, payload["attributes"]["orcid"], payload["email"]),
                         (ALICE_ID, [ORCID], "alice@example.org"))
        self.admin.add_user_social_login.assert_called_once_with(
            ALICE_ID, "orcid", "0000-0002-1825-0097", "0000-0002-1825-0097")

    def test_orcid_of_another_user(self):
        # the connexion version allowed this: linking your own ORCID login to
        # someone else's account let you sign in as them
        response = self.put_orcid(json.dumps(ORCID), user_id=CAROL_ID, token="bob-token")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"description": "User not authorized"})
        self.assert_no_keycloak_writes()

    def test_orcid_of_another_user_by_username(self):
        response = self.put_orcid(json.dumps(ORCID), user_id="alice", token="alice-token")
        self.assertEqual(response.status_code, 403)
        self.assert_no_keycloak_writes()

    def test_checksum_digit_x(self):
        self.assertEqual(self.put_orcid(json.dumps("https://orcid.org/0000-0002-1694-233X")).status_code, 204)

    def test_invalid_bodies(self):
        bodies = {
            "unquoted (not JSON), as on dev": ORCID,
            "bare iD without the URL": json.dumps("0000-0002-1825-0097"),
            "too short": json.dumps("https://orcid.org/123"),
            "http": json.dumps("http://orcid.org/0000-0002-1825-0097"),
            "trailing text": json.dumps(ORCID + "/works"),
            "object": json.dumps({"orcid": ORCID}),
            "null": "null",
            "empty": "",
        }
        for name, body in bodies.items():
            with self.subTest(name):
                response = self.put_orcid(body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {"description": "Invalid ORCID ID"})
        self.assert_no_keycloak_writes()

    def test_replaces_an_existing_orcid_login(self):
        self.admin.add_user_social_login.side_effect = [KeycloakGetError("exists", response_code=409), None]
        response = self.put_orcid(json.dumps(ORCID))
        self.assertEqual(response.status_code, 204)
        self.admin.delete_user_social_login.assert_called_once_with(ALICE_ID, "orcid")
        self.assertEqual(self.admin.add_user_social_login.call_count, 2)
