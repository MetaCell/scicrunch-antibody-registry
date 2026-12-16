"""
Unit tests of the Keycloak-facing user service, against the fake AuthClient.
"""
from unittest import mock

from django.test import SimpleTestCase
from keycloak.exceptions import KeycloakAuthenticationError, KeycloakError, KeycloakGetError

from accounts_api.schemas import User
from accounts_api.services import user_service
from accounts_api.tests.keycloak_fake import (
    ALICE_ID, BOB_ID, CAROL_ID, KC_USERS, ORCID, FakeAuthClient, patch_keycloak, set_current_token,
)


class ServiceTestCase(SimpleTestCase):
    def setUp(self):
        patch_keycloak(self)

    @property
    def admin(self):
        return FakeAuthClient.admin


class MapUserTest(ServiceTestCase):
    def test_from_a_cloudharness_user(self):
        user = user_service.map_user(FakeAuthClient().get_user(ALICE_ID))
        self.assertEqual(user.id, ALICE_ID)
        self.assertEqual(user.first_name, "Alice")
        self.assertEqual(user.profiles, {"github": "https://github.com/alice"})
        self.assertEqual(user.website, "https://alice.example.org")
        self.assertEqual(user.orcid, ORCID)
        self.assertIsNone(user.avatar)  # empty attribute list

    def test_from_a_dict(self):
        user = user_service.map_user(KC_USERS[ALICE_ID])
        self.assertEqual((user.id, user.username, user.orcid), (ALICE_ID, "alice", ORCID))

    def test_without_attributes(self):
        for attributes in (None, {}, {"avatar": None}):
            with self.subTest(attributes=attributes):
                user = user_service.map_user({"id": BOB_ID, "username": "bob", "attributes": attributes})
                self.assertEqual(user.profiles, {})
                self.assertIsNone(user.avatar)
                self.assertIsNone(user.website)
                self.assertIsNone(user.orcid)

    def test_multi_valued_attributes_take_the_first_value(self):
        user = user_service.map_user({"id": BOB_ID, "attributes": {
            "website": ["https://one.example.org", "https://two.example.org"],
            "profile--x": ["https://x.example.org/one", "https://x.example.org/two"],
        }})
        self.assertEqual(user.website, "https://one.example.org")
        self.assertEqual(user.profiles, {"x": "https://x.example.org/one"})

    def test_empty_profile_attributes_are_skipped(self):
        user = user_service.map_user({"id": BOB_ID, "attributes": {"profile--x": [], "profile--y": None}})
        self.assertEqual(user.profiles, {})

    def test_unknown_keycloak_fields_are_dropped(self):
        dumped = user_service.map_user(KC_USERS[ALICE_ID]).model_dump(by_alias=True, exclude_none=True)
        for field in ("enabled", "emailVerified", "createdTimestamp", "attributes", "userGroups", "groups"):
            self.assertNotIn(field, dumped)


class GetUserTest(ServiceTestCase):
    def test_own_user_keeps_email(self):
        set_current_token("alice-token")
        self.assertEqual(user_service.get_user(ALICE_ID).email, "alice@example.org")

    def test_other_user_loses_email(self):
        set_current_token("bob-token")
        self.assertIsNone(user_service.get_user(ALICE_ID).email)

    def test_by_username_loses_email(self):
        set_current_token("alice-token")
        user = user_service.get_user("alice")
        self.assertEqual(user.id, ALICE_ID)
        self.assertIsNone(user.email)

    def test_without_a_current_user_email_is_dropped(self):
        set_current_token(None)
        with self.assertLogs(level="ERROR"):
            self.assertIsNone(user_service.get_user(ALICE_ID).email)

    def test_not_found(self):
        for error in (None, KeycloakGetError("not found", response_code=404)):
            with self.subTest(error=error):
                FakeAuthClient.fail_with = error
                with self.assertRaises(user_service.UserNotFound):
                    user_service.get_user("3b0c5c1e-0000-4000-8000-000000000001")

    def test_other_keycloak_errors(self):
        for error in (KeycloakGetError("down", response_code=503), KeycloakError("broken")):
            with self.subTest(error=error):
                FakeAuthClient.fail_with = error
                with self.assertRaisesMessage(Exception, "Unhandled Keycloak exception"):
                    user_service.get_user(ALICE_ID)


class GetUsersTest(ServiceTestCase):
    def test_all_users_without_emails(self):
        users = user_service.get_users()
        self.assertEqual(len(users), len(KC_USERS))
        self.assertTrue(all(u.email is None for u in users))
        self.assertEqual(FakeAuthClient.last_query, {})

    def test_keycloak_error(self):
        FakeAuthClient.fail_with = KeycloakError("down")
        with self.assertRaisesMessage(Exception, "Unhandled Keycloak exception"):
            user_service.get_users()


class IsAdminTest(ServiceTestCase):
    def test_administrator_realm_role(self):
        self.assertTrue(user_service.is_admin(CAROL_ID))
        self.assertFalse(user_service.is_admin(ALICE_ID))
        self.assertFalse(user_service.is_admin(BOB_ID))  # no roles at all
        self.assertEqual({role for _, role in FakeAuthClient.role_checks}, {"administrator"})

    def test_keycloak_error(self):
        FakeAuthClient.fail_with = KeycloakError("down")
        with self.assertRaisesMessage(Exception, "Unhandled Keycloak exception"):
            user_service.is_admin(CAROL_ID)


class UpdateUserTest(ServiceTestCase):
    def setUp(self):
        super().setUp()
        set_current_token("alice-token")

    def payload(self):
        user_id, payload = self.admin.update_user.call_args.args
        self.assertEqual(user_id, ALICE_ID)
        return payload

    def test_sends_the_whole_representation(self):
        # Keycloak validates an update against the whole user profile
        user_service.update_user(ALICE_ID, User(first_name="Alicia"))
        self.admin.get_user.assert_called_once_with(ALICE_ID)
        expected = {key: value for key, value in KC_USERS[ALICE_ID].items() if key != "userGroups"}
        expected["firstName"] = "Alicia"
        self.assertEqual(self.payload(), expected)

    def test_attributes(self):
        user_service.update_user(ALICE_ID, User(
            profiles={"twitter": "https://x.com/alice"},
            avatar="https://img.example.org/a.png", website="https://new.example.org", orcid=ORCID))
        attributes = self.payload()["attributes"]
        # Keycloak attribute values are lists of strings
        self.assertEqual(attributes["profile--twitter"], ["https://x.com/alice"])
        self.assertEqual(attributes["avatar"], ["https://img.example.org/a.png"])
        self.assertEqual(attributes["website"], ["https://new.example.org"])
        self.assertEqual(attributes["orcid"], [ORCID])
        # the others are kept
        self.assertEqual(attributes["locale"], ["en"])
        self.assertEqual(attributes["profile--github"], ["https://github.com/alice"])

    def test_attributes_not_sent_are_kept(self):
        # the portal never sends avatar, website or profiles
        user_service.update_user(ALICE_ID, User.model_validate({"firstName": "Alicia", "email": "x@example.org"}))
        self.assertEqual(self.payload()["attributes"], KC_USERS[ALICE_ID]["attributes"])

    def test_null_clears_an_attribute(self):
        user_service.update_user(ALICE_ID, User.model_validate({"website": None, "orcid": ""}))
        attributes = self.payload()["attributes"]
        self.assertEqual((attributes["website"], attributes["orcid"]), ([], []))

    def test_user_without_attributes(self):
        set_current_token("bob-token")
        user_service.update_user(BOB_ID, User(last_name="Builder-Smith"))
        _, payload = self.admin.update_user.call_args.args
        self.assertEqual(payload["attributes"], {})
        self.assertEqual(payload["lastName"], "Builder-Smith")

    def test_empty_names_keep_the_current_ones(self):
        user_service.update_user(ALICE_ID, User(first_name="", last_name=None, username=""))
        payload = self.payload()
        self.assertEqual((payload["firstName"], payload["lastName"], payload["username"]),
                         ("Alice", "Liddell", "alice"))

    def test_returns_the_saved_user(self):
        user = user_service.update_user(ALICE_ID, User(first_name="Alicia"))
        self.assertEqual(user.id, ALICE_ID)
        self.assertEqual(user.email, "alice@example.org")

    def test_only_your_own_user(self):
        for body in (User(first_name="Mallory"), User(id=BOB_ID, first_name="Mallory")):
            with self.subTest(body=body):
                with self.assertRaises(user_service.UserNotAuthorized):
                    user_service.update_user(BOB_ID, body)
        self.admin.update_user.assert_not_called()

    def test_keycloak_errors(self):
        self.admin.get_user.side_effect = KeycloakGetError("gone", response_code=404)
        with self.assertRaises(user_service.UserNotFound):
            user_service.update_user(ALICE_ID, User(first_name="Alicia"))
        self.admin.get_user.side_effect = None
        self.admin.get_user.return_value = {"id": ALICE_ID, "firstName": "Alice", "lastName": "Liddell"}
        # no e-mail on the user: Keycloak refuses, as it does for a partial payload
        with self.assertRaisesMessage(Exception, "Unhandled Keycloak exception"):
            user_service.update_user(ALICE_ID, User(first_name="Alicia"))


class PasswordTest(ServiceTestCase):
    def setUp(self):
        super().setUp()
        self.openid = mock.MagicMock(name="KeycloakOpenID")
        self.configuration = mock.MagicMock(name="accounts configuration")
        self.configuration.webclient.id = "web-client"
        self.configuration.webclient.secret = "web-client-secret"
        for patch in (
            mock.patch("accounts_api.services.user_service.KeycloakOpenID", return_value=self.openid),
            mock.patch("accounts_api.services.user_service.get_configuration", return_value=self.configuration),
            mock.patch("accounts_api.services.user_service.get_server_url", return_value="http://kc"),
            mock.patch("accounts_api.services.user_service.get_auth_realm", return_value="areg"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_validate_password_logs_in_with_the_web_client(self):
        user_service.validate_password("alice", "secret")
        user_service.KeycloakOpenID.assert_called_once_with(
            server_url="http://kc", client_id="web-client", realm_name="areg",
            client_secret_key="web-client-secret")
        self.openid.token.assert_called_once_with("alice", "secret")

    def test_wrong_password(self):
        self.openid.token.side_effect = KeycloakAuthenticationError("invalid_grant", response_code=401)
        with self.assertRaises(user_service.UserNotAuthorized):
            user_service.validate_password("alice", "wrong")

    def test_login_failing_otherwise(self):
        self.openid.token.side_effect = KeycloakError("down", response_code=503)
        with self.assertRaisesMessage(Exception, "Unhandled Keycloak exception"):
            user_service.validate_password("alice", "secret")

    def test_update_password(self):
        self.admin.get_user_id.return_value = ALICE_ID
        user_service.update_password("alice", "new-secret")
        self.admin.get_user_id.assert_called_once_with(username="alice")
        self.admin.set_user_password.assert_called_once_with(ALICE_ID, "new-secret", temporary=False)

    def test_update_password_failing(self):
        self.admin.set_user_password.side_effect = KeycloakError("policy", response_code=400)
        with self.assertRaisesMessage(Exception, "Unhandled Keycloak exception while updating user"):
            user_service.update_password("alice", "short")


class OrcidTest(ServiceTestCase):
    def test_associate(self):
        user_service.associate_orcid_id(BOB_ID, ORCID)
        user_id, payload = self.admin.update_user.call_args.args
        self.assertEqual(user_id, BOB_ID)
        self.assertEqual(payload["attributes"], {"orcid": [ORCID]})
        self.assertEqual(payload["email"], "bob@example.org")  # the whole representation
        self.admin.add_user_social_login.assert_called_once_with(
            BOB_ID, "orcid", "0000-0002-1825-0097", "0000-0002-1825-0097")
        self.admin.delete_user_social_login.assert_not_called()

    def test_keeps_other_attributes(self):
        user_service.associate_orcid_id(ALICE_ID, "https://orcid.org/0000-0002-1694-233X")
        attributes = self.admin.update_user.call_args.args[1]["attributes"]
        self.assertEqual(attributes["orcid"], ["https://orcid.org/0000-0002-1694-233X"])
        self.assertEqual(attributes["website"], ["https://alice.example.org"])

    def test_attribute_update_failing(self):
        # was swallowed by the login-replacement fallback: 204, nothing saved
        self.admin.update_user.side_effect = KeycloakGetError("invalid", response_code=400)
        with self.assertRaisesMessage(Exception, "Unhandled Keycloak exception while updating user"):
            user_service.associate_orcid_id(ALICE_ID, ORCID)
        self.admin.add_user_social_login.assert_not_called()
        self.admin.delete_user_social_login.assert_not_called()

    def test_replaces_an_existing_orcid_login(self):
        self.admin.add_user_social_login.side_effect = [KeycloakGetError("exists", response_code=409), None]
        user_service.associate_orcid_id(ALICE_ID, ORCID)
        self.admin.delete_user_social_login.assert_called_once_with(ALICE_ID, "orcid")
        self.assertEqual(self.admin.add_user_social_login.call_count, 2)

    def test_failing_twice(self):
        self.admin.add_user_social_login.side_effect = KeycloakGetError("exists", response_code=409)
        with self.assertRaisesMessage(Exception, "Unhandled Keycloak exception while updating user"):
            user_service.associate_orcid_id(ALICE_ID, ORCID)

    def test_validate_orcid_id(self):
        valid = [ORCID, "https://orcid.org/0000-0002-1694-233X", "https://orcid.org/0009-0000-0000-0001"]
        invalid = ["0000-0002-1825-0097", "http://orcid.org/0000-0002-1825-0097",
                   "https://orcid.org/0000-0002-1825-009", "https://orcid.org/0000-0002-1825-00977",
                   "https://orcid.org/0000-0002-1825-009x", ORCID + "/", " " + ORCID,
                   "https://orcid.org/0000000218250097", "https://www.orcid.org/0000-0002-1825-0097", ""]
        for orcid in valid:
            with self.subTest(orcid=orcid):
                self.assertTrue(user_service.validate_orcid_id(orcid))
        for orcid in invalid:
            with self.subTest(orcid=orcid):
                self.assertFalse(user_service.validate_orcid_id(orcid))
