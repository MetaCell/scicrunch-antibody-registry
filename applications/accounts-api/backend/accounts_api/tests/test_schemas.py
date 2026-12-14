"""
The JSON form of the request and response bodies.
"""
from datetime import date

from django.test import SimpleTestCase
from pydantic import ValidationError

from accounts_api.schemas import GetUsers200Response, UpdatePassword, User


class UserSchemaTest(SimpleTestCase):
    def test_reads_json_names_and_python_names(self):
        for data in ({"firstName": "Alice", "lastName": "Liddell", "registrationDate": "2026-01-31"},
                     {"first_name": "Alice", "last_name": "Liddell", "registration_date": "2026-01-31"}):
            with self.subTest(data=data):
                user = User.model_validate(data)
                self.assertEqual((user.first_name, user.last_name), ("Alice", "Liddell"))
                self.assertEqual(user.registration_date, date(2026, 1, 31))

    def test_ignores_unknown_properties(self):
        user = User.model_validate({"firstName": "Alice", "preferredUsername": "alice", "groups": ["admins"]})
        self.assertEqual(user.first_name, "Alice")
        self.assertNotIn("groups", user.model_dump())

    def test_writes_json_names_without_nulls(self):
        user = User(id="1", first_name="Alice", registration_date=date(2026, 1, 31), profiles={})
        self.assertEqual(user.model_dump(mode="json", by_alias=True, exclude_none=True), {
            "id": "1", "firstName": "Alice", "registrationDate": "2026-01-31", "profiles": {},
        })

    def test_rejects_wrong_types(self):
        for data in ({"firstName": ["Alice"]}, {"profiles": "github"}, {"registrationDate": "yesterday"},
                     ["not", "an", "object"], "Alice", 42, None):
            with self.subTest(data=data):
                with self.assertRaises(ValidationError):
                    User.model_validate(data)

    def test_users_list(self):
        response = GetUsers200Response(users=[User(id="1"), User(id="2", email=None)])
        self.assertEqual(response.model_dump(by_alias=True, exclude_none=True),
                         {"users": [{"id": "1"}, {"id": "2"}]})


class UpdatePasswordSchemaTest(SimpleTestCase):
    def test_both_passwords_required(self):
        UpdatePassword(old_password="a", new_password="b")
        for data in ({"old_password": "a"}, {"new_password": "b"}, {"oldPassword": "a", "newPassword": "b"}):
            with self.subTest(data=data):
                with self.assertRaises(ValidationError):
                    UpdatePassword.model_validate(data)
