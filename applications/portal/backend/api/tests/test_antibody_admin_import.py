"""
Confirming an antibody import in the admin, end to end.

django-import-export 3.3.9 records each imported row with
LogEntry.objects.log_action, which Django 6.0 removed: the rows committed and
the confirm step then died with an AttributeError, so curators got a 500 for
an import that had in fact gone through. AntibodyAdmin.generate_log_entries
writes the entries itself; this drives the real two-step admin flow (dry run,
then confirm) so it fails again if that override is lost before the move to
import-export 4.x.
"""
from django.contrib import admin
from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from import_export.formats import base_formats

from cloudharness.middleware import _authentication_token

from portal.settings import FILL_KEY, FOR_EXTANT_KEY, FOR_NEW_KEY, INSERT_KEY, METHOD_KEY, UPDATE_KEY
from ..models import Antibody, Vendor


class AntibodyAdminImportTests(TestCase):

    def setUp(self):
        # see AntibodyAdminChangelistTests.setUp: a bearer token left in this
        # ContextVar by earlier tests makes the auth middleware call keycloak
        _authentication_token.set(None)
        self.curator = User.objects.create_superuser("admin", "a@example.com", "pw")
        self.client.force_login(self.curator)
        vendor = Vendor.objects.create(name="Abcam")
        self.existing = Antibody.objects.create(
            vendor=vendor, catalog_num="ab1", ab_name="old name", url="https://example.com")

    def csv_format_index(self):
        formats = admin.site._registry[Antibody].get_import_formats()
        return formats.index(base_formats.CSV)

    def test_confirmed_import_logs_each_row_and_redirects(self):
        csv = "vendor,catalog_num,ab_name\nAbcam,ab1,new name\nAbcam,ab2,brand new\n"
        response = self.client.post("/admin/api/antibody/import/", {
            "import_file": SimpleUploadedFile("antibodies.csv", csv.encode(), content_type="text/csv"),
            "input_format": self.csv_format_index(),
            FOR_NEW_KEY: INSERT_KEY,
            FOR_EXTANT_KEY: UPDATE_KEY,
            METHOD_KEY: FILL_KEY,
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["result"].has_errors())
        self.assertFalse(response.context["result"].has_validation_errors())

        # the confirm form only carries the temp file and format; the
        # for_new/for_extant/method choices ride along in the session
        response = self.client.post(
            "/admin/api/antibody/process_import/", response.context["confirm_form"].initial)

        self.assertRedirects(response, "/admin/api/antibody/", fetch_redirect_response=False)
        created = Antibody.objects.get(catalog_num="ab2")
        self.existing.refresh_from_db()
        self.assertEqual(self.existing.ab_name, "new name")
        self.assertEqual(
            set(LogEntry.objects.values_list("action_flag", "object_id", "user_id")),
            {
                (CHANGE, str(self.existing.pk), self.curator.pk),
                (ADDITION, str(created.pk), self.curator.pk),
            },
        )
