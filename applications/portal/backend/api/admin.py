from functools import cache

from django.conf import settings
from django.contrib import admin
from django.contrib.admin.models import ADDITION, CHANGE, DELETION, LogEntry
from django.contrib.admin.views.main import ChangeList
from django.contrib.admin.widgets import ManyToManyRawIdWidget, FilteredSelectMultiple
from django.contrib.postgres.search import SearchQuery
from django.forms import CheckboxSelectMultiple
from django.db.models import Q
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.forms import TextInput, Textarea, URLInput
from django.db import models
from django.db.models.functions import Length
from django.urls import reverse
from django.utils.encoding import smart_str
from django.utils.html import escape, format_html_join, mark_safe
from django.utils.text import format_lazy
from import_export.admin import ImportExportModelAdmin
from import_export.results import RowResult
from simple_history.admin import SimpleHistoryAdmin
from keycloak.exceptions import KeycloakGetError

from api.forms.AntibodyImportForm import AntibodyImportForm
from api.models import (
    STATUS,
    Antibody,
    AntibodyStats,
    Application,
    Vendor,
    Specie,
    VendorDomain,
    VendorSynonym, AntibodyFiles, CommercialType,
    Partner,
)
from api.import_export import AntibodyResource
from cloudharness import log
from portal.settings import FOR_NEW_KEY, FOR_EXTANT_KEY, METHOD_KEY


@admin.display(description="ab_id")
def id_with_ab(obj: Antibody):
    return f"AB_{obj.ab_id}"


def _strip_antibody_id_prefixes(term: str) -> str:
    """
    "RRID:AB_1234", "AB_1234" and "1234" all name antibody 1234.

    Unlike utilities.strip_ab_from_id this is case-insensitive and also drops
    the RRID prefix, because the value being pasted in was copied out of a
    paper or out of the changelist's own AB_ column.
    """
    candidate = term.strip()
    for prefix in ("RRID:", "AB_"):
        if candidate.upper().startswith(prefix):
            candidate = candidate[len(prefix):].strip()
    return candidate


RESULT_LIMIT_VAR = "result_limit"
NO_RESULT_LIMIT = "all"


class ResultLimitChangeList(ChangeList):
    """
    ChangeList that tolerates the result-limit control in the query string.

    The limit bounds the search, it does not filter the data, so it is not a
    ListFilter: in the sidebar it renders as "By result limit", which reads as
    a facet over a field the antibodies do not have. It is a dropdown by the
    search box instead (templates/admin/antibody_change_list.html).

    A changelist rejects query-string parameters that no filter claims and
    bounces to ?e=1, so the parameter is dropped from the lookups here;
    AntibodyAdmin.result_limit reads it straight off the request.
    """

    def get_filters_params(self, params=None):
        lookup_params = super().get_filters_params(params)
        lookup_params.pop(RESULT_LIMIT_VAR, None)
        return lookup_params


class VerboseManyToManyRawIdWidget(ManyToManyRawIdWidget):
    """
    A Widget for displaying ManyToMany ids in the "raw_id" interface rather
    than in a <select multiple> box. Display user-friendly value like the ForeignKeyRawId widget
    """

    def label_and_url_for_value(self, value):
        values = value
        str_values = []
        field = self.rel.get_related_field()
        key = field.name
        fk_model = self.rel.model
        app_label = fk_model._meta.app_label
        class_name = fk_model._meta.object_name.lower()
        for the_value in values:
            try:
                obj = fk_model._default_manager.using(
                    self.db).get(**{key: the_value})
                url = reverse(
                    "admin:{0}_{1}_change".format(app_label, class_name), args=[obj.id]
                )
                label = escape(smart_str(obj))
                elt = '<a href="{0}" {1}>{2}</a>'.format(
                    url,
                    'onclick="return showAddAnotherPopup(this);" target="_blank"',
                    label,
                )
                str_values.append(elt)
            except fk_model.DoesNotExist:
                str_values.append("???")
        return mark_safe(", ".join(str_values)), ""

    def format_value(self, value):
        return ",".join(str(v) for v in value) if value else ""


class ApplicationsInlineAdmin(admin.TabularInline):
    model = Antibody.applications.through
    extra = 1


class TargetSpeciesInlineAdmin(admin.TabularInline):
    model = Antibody.species.through
    extra = 1
    autocomplete_fields = ("specie",)
    classes = ("collapse",)
    verbose_name = "Target Specie"


class AntibodyFilesAdmin(admin.TabularInline):
    model = AntibodyFiles
    fields = ("file", "type", "antibody")
    exclude = ("uploader_uid", "uploader", 'filehash', 'timestamp', 'display_name')
    extra = 1


# not in fields - catalog_num_search
antibody_fields_shown = (
    "ab_name", "ab_id", "accession", "commercial_type", "catalog_num", "cat_alt", "citation", "vendor",
    "url", "ab_target", "entrez_id", "uniprot_id", "target_species_raw", "subregion",
    "modifications", "epitope", "source_organism", "clonality", "clone_id", "product_isotype",
    "product_conjugate", "defining_citation", "product_form", "comments",
    "kit_contents", "feedback", "curator_comment", "disc_date", "status", "show_link",
    "owner",
    # also in the read-only fields
    "uid", "uid_legacy", "insert_time", "lastedit_time", "curate_time",
)


@admin.register(Antibody)
class AntibodyAdmin(ImportExportModelAdmin, SimpleHistoryAdmin):

    change_form_template = "admin/antibody_change_form.html"
    # adds the result-limit dropdown to the search toolbar; import_export
    # picks this up as its base template, so IMPORT/EXPORT survive
    change_list_template = "admin/antibody_change_list.html"

    # Import/Export module settings
    import_template_name = "admin/import_export/custom_import_form.html"
    import_form_class = AntibodyImportForm
    resource_classes = [AntibodyResource]

    # list display settings
    list_filter = ("status",)
    list_display = (id_with_ab, "accession", "ab_name", "submitter_name", "citation", "status", "vendor", "catalog_num", "insert_time")
    # only turns the search box on and documents what is searched: the matching
    # itself is routed by get_search_results below, not by django's default
    # __icontains over these names
    search_fields = ("ab_id", "accession", "catalog_num", "owner__email", "vendor__name")
    search_help_text = (
        "Exact match on AB id, accession, catalog number, submitter email or vendor name. "
        "Anything else falls back to a full-text search of the antibody record."
    )
    # drops the "(N total)" figure next to the result count, and with it a
    # COUNT(*) over all 3.5M rows issued on every changelist view
    show_full_result_count = False

    # the following - maintains the order of the fields
    fields = antibody_fields_shown

    inlines = [TargetSpeciesInlineAdmin, AntibodyFilesAdmin, ApplicationsInlineAdmin]

    readonly_fields = (
        "submitter_name",
        "submitter_email",
        "accession",
        "insert_time",
        "lastedit_time",
        "curate_time",
        "uid",
        "uid_legacy"
    )
    autocomplete_fields = ("vendor", "source_organism")
    raw_id_fields = ("owner",)
    list_select_related = ("owner", "vendor")
    save_on_top = True
    show_save = False

    formfield_overrides = {
        models.CharField: {'widget': TextInput(attrs={'size': '120'})},
        models.TextField: {'widget': Textarea(attrs={'rows': 2, 'cols': 120})}
    }

    @property
    def keycloak_admin(self):
        from cloudharness.auth import AuthClient
        return AuthClient().get_admin_client()

    @cache
    def get_user(self, user_id):
        return self.keycloak_admin.get_user(user_id=user_id)

    @admin.display(description="Submitter name")
    def submitter_name(self, obj: Antibody):
        if obj.owner:
            return f"{obj.owner.get_full_name()} ({obj.owner.username})"
        if not obj.uid:
            return "Unknown"
        # pre-FK rows whose submitter never synced to a Django user
        try:
            submitter = self.get_user(user_id=obj.uid)
            return f"{submitter.get('firstName', '')} {submitter.get('lastName', '')} ({submitter['email']})"
        except KeycloakGetError:
            log.error(f"User {obj.uid} lookup error", exc_info=True)
            return f"{obj.uid} (not found)"
        except Exception:
            log.error(f"User {obj.uid} definition error", exc_info=True)
            return f"{obj.uid} (error)"

    @admin.display(description="Submitter email")
    def submitter_email(self, obj: Antibody):
        if obj.owner:
            return obj.owner.email
        if not obj.uid:
            return "Unknown"
        # pre-FK rows whose submitter never synced to a Django user
        try:
            submitter = self.get_user(user_id=obj.uid)
            return f"{submitter['email']}"
        except:
            log.error(f"User {obj.uid} lookup error", exc_info=True)
            return "Error"

    def get_search_results(self, request, queryset, search_term):
        """
        Try the identifying fields by exact match first, in order, and only
        fall back to full text when none of them hits.

        Django's default search runs __icontains over every entry in
        search_fields, which PostgreSQL renders as
        UPPER(col::text) LIKE UPPER('%term%'). The leading wildcard rules out
        every btree, so each search sequentially scanned all 6GB of
        api_antibody -- twice, since the paginator counts as well (5.3s per
        scan on production-sized data). Nearly every admin lookup is for one
        antibody the curator can already name, so an exact hit on an indexed
        identifier answers it in about 2ms, and the fallback rides the same
        antibody_search GIN index the public search uses.
        """
        term = search_term.strip()
        if not term:
            return queryset, False

        for candidate in self._exact_match_searches(queryset, term):
            if candidate.exists():
                return self.bound_to_result_limit(request, candidate), False

        return self.bound_to_result_limit(
            request, queryset.filter(antibodysearch__search_vector=SearchQuery(term))), False

    def get_changelist(self, request, **kwargs):
        return ResultLimitChangeList

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {
            **(extra_context or {}),
            "result_limit_var": RESULT_LIMIT_VAR,
            "result_limit_options": self.result_limit_options(request),
        })

    def result_limit_options(self, request):
        """The result-limit dropdown, rendered next to the search box."""
        current = self.result_limit(request)
        selected = NO_RESULT_LIMIT if current is None else str(current)
        options = [(str(n), f"{n:,}") for n in self.result_limit_choices(request)]
        options.append((NO_RESULT_LIMIT, "No limit (slow)"))
        return [{"value": value, "label": label, "selected": value == selected}
                for value, label in options]

    def result_limit_choices(self, request):
        """Row limits offered in the dropdown."""
        return settings.ADMIN_SEARCH_RESULT_LIMIT_CHOICES

    def result_limit(self, request):
        """
        Rows this search may return: the curator's choice, else the configured
        default, or None for an unbounded (slow, exact) search.
        """
        default = (settings.ADMIN_SEARCH_RESULT_LIMIT
                   if settings.ADMIN_SEARCH_RESULT_LIMIT_ENABLED else None)
        chosen = request.GET.get(RESULT_LIMIT_VAR)
        if chosen is None:
            return default
        if chosen == NO_RESULT_LIMIT:
            return None
        try:
            chosen = int(chosen)
        except ValueError:
            return default
        # only honour values actually offered: anything else is an arbitrarily
        # expensive query asked for through the query string
        return chosen if chosen in self.result_limit_choices(request) else default

    def bound_to_result_limit(self, request, queryset):
        """
        Restrict a search to at most result_limit() rows.

        Bounding the queryset rather than only the paginator's count keeps the
        reported total, the page links and the "select all N" bulk action
        agreeing on one set. Capping just the count would leave select-across
        running over every match while the page claimed there were `limit` --
        with delete_selected registered, that is not a cosmetic difference.

        The LIMIT inside the subquery also stops Postgres flattening it into a
        semi-join, so a term matching ~1.6M antibodies costs about 220ms
        instead of the 18s an exact count of them takes.
        """
        limit = self.result_limit(request)
        if limit is None:
            return queryset
        return queryset.filter(pk__in=queryset.values("pk")[:limit])

    def _exact_match_searches(self, queryset, term):
        """
        The exact-match routes, in priority order, each an equality on an
        indexed column of api_antibody.

        ab_id and accession hold digits, so a plain __exact rides their btrees;
        __iexact would wrap them in UPPER() and miss. catalog_num does use
        __iexact, which matches the existing antibody_catalog_num_upper_idx.

        Vendor and submitter are resolved against their own (small) tables
        first and passed in as ids. Handing the ORM a join or a subquery
        instead lets Postgres drive it from api_antibody, which degenerates
        into a scan of all 3.5M rows precisely when the name matches nothing
        -- 13s measured, on the miss that precedes every fallback to full text.
        """
        ab_id = _strip_antibody_id_prefixes(term)
        if ab_id.isdigit():
            yield queryset.filter(ab_id=ab_id)
            yield queryset.filter(accession=ab_id)

        yield queryset.filter(catalog_num__iexact=term)

        owner_ids = list(User.objects.filter(email__iexact=term)
                         .values_list("pk", flat=True))
        if owner_ids:
            yield queryset.filter(owner_id__in=owner_ids)

        vendor_ids = list(Vendor.objects.filter(name__iexact=term)
                          .values_list("pk", flat=True))
        if vendor_ids:
            yield queryset.filter(vendor_id__in=vendor_ids)

    def get_resource_kwargs(self, request, *args, **kwargs):
        rk = super().get_resource_kwargs(request, *args, **kwargs)
        rk["request"] = request
        return rk

    def get_import_data_kwargs(self, request, *args, **kwargs):
        kwargs[FOR_NEW_KEY] = request.POST.get(FOR_NEW_KEY, None)
        kwargs[FOR_EXTANT_KEY] = request.POST.get(FOR_EXTANT_KEY, None)
        kwargs[METHOD_KEY] = request.POST.get(METHOD_KEY, None)
        return super().get_import_data_kwargs(request, *args, **kwargs)

    def generate_log_entries(self, result, request):
        # django-import-export 3.3.9 writes these through
        # LogEntry.objects.log_action, which Django 6.0 removed, so every
        # confirmed import ended in a 500 *after* its rows had committed.
        # Same entries, written directly. Drop this override with the move to
        # import-export 4.x (see pyproject.toml), which calls log_actions
        # instead.
        if self.get_skip_admin_log():
            return
        action_flags = {
            RowResult.IMPORT_TYPE_NEW: ADDITION,
            RowResult.IMPORT_TYPE_UPDATE: CHANGE,
            RowResult.IMPORT_TYPE_DELETE: DELETION,
        }
        content_type_id = ContentType.objects.get_for_model(self.model).pk
        LogEntry.objects.bulk_create(
            (
                LogEntry(
                    user_id=request.user.pk,
                    content_type_id=content_type_id,
                    object_id=str(row.object_id),
                    # object_repr is varchar(200): the removed log_action
                    # truncated it, postgres would raise instead
                    object_repr=str(row.object_repr)[:200],
                    action_flag=action_flags[row.import_type],
                    change_message=f"{row.import_type} through import_export",
                )
                for row in result
                if row.import_type in action_flags
            ),
            batch_size=1000,
        )

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name not in ("species", "applications"):
            return super().formfield_for_manytomany(db_field, request, **kwargs)
        if db_field.name == "applications":
            kwargs["widget"] = CheckboxSelectMultiple(

            )
            if "queryset" not in kwargs:
                queryset = db_field.related_model.objects.all()
                if queryset is not None:
                    kwargs["queryset"] = queryset
            form_field = db_field.formfield(**kwargs)
            # msg = "Hold down “Control”, or “Command” on a Mac, to select more than one."
            # help_text = form_field.help_text
            # form_field.help_text = (
            #     format_lazy("{} {}", help_text, msg) if help_text else msg
            # )
            return form_field
        if db_field.name == "species":
            kwargs["widget"] = VerboseManyToManyRawIdWidget(
                db_field.remote_field, self.admin_site
            )
            return ""

    def save_formset(self, request, form, formset, change):
        instances = formset.save(commit=False)
        for obj in formset.deleted_objects:
            obj.delete()
        for instance in instances:
            if formset.fk.model == AntibodyFiles:
                instance.uploader = request.user
            instance.save()
        formset.save_m2m()


# @admin.register(Antigen)
# class GeneAdmin(admin.ModelAdmin):
#     search_fields = ("symbol",)
#     list_display = ("symbol",)
#     formfield_overrides = {
#         models.CharField: {'widget': TextInput(attrs={'size':'150'})},
#     }

@admin.register(Specie)
class SpecieAdmin(admin.ModelAdmin):
    search_fields = ("name",)

    def get_search_results(self, request, queryset, search_term):
        queryset, may_have_duplicates = super().get_search_results(
            request,
            queryset,
            search_term,
        )
        search_term = search_term.strip()
        if search_term:
            queryset = queryset.filter(name__icontains=search_term).order_by(
                Length("name").asc()
            )
        return queryset, may_have_duplicates


@admin.register(Application)
class ApplicationAdmin(admin.ModelAdmin):
    search_fields = ("name",)


class NonCuratedDomains(admin.SimpleListFilter):
    title = "Vendor Domain Status"

    # Parameter for the filter that will be used in the URL query.
    parameter_name = "curated_domain"

    def lookups(self, request, model_admin):
        return (
            ("Non-curated", ("Vendors with non-curated domains")),
            ("Curated", ("Vendors with curated domains")),
            ("No-domain", ("Vendors with no domains")),
        )

    def queryset(self, request, queryset):
        if self.value() == "Non-curated":
            return queryset.exclude(vendordomain__status=STATUS.CURATED).exclude(vendordomain__base_url__isnull=True)
        if self.value() == "Curated":
            return queryset.filter(vendordomain__status=STATUS.CURATED)
        if self.value() == "No-domain":
            return queryset.filter(vendordomain__base_url__isnull=True)


class VendorSynonymInline(admin.TabularInline):
    model = VendorSynonym
    show_change_link = True
    extra = 0


class VendorDomainInline(admin.TabularInline):
    model = VendorDomain
    fields = ("base_url", "status")
    # readonly_fields = ("base_url", "status")
    show_change_link = True
    extra = 0


class CommercialTypeFilter(admin.SimpleListFilter):
    title = "Commercial Type"
    parameter_name = "commercial_type"

    def lookups(self, request, model_admin):
        return [
            (CommercialType.COMMERCIAL, ("Commercial vendors")),
            (CommercialType.PERSONAL, ("Personal vendors")),
            (CommercialType.NON_PROFIT, ("Non-profit vendors")),
            (CommercialType.OTHER, ("Other vendors")),
        ]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(vendor__commercial_type=self.value())
        return queryset


@admin.register(VendorDomain)
class VendorDomainAdmin(SimpleHistoryAdmin):
    list_display = (
        "base_url",
        "vendor",
        "status",
        "is_domain_visible",
    )
    list_editable = ("is_domain_visible",)
    list_filter = [CommercialTypeFilter]


@admin.register(Vendor)
class VendorAdmin(SimpleHistoryAdmin):
    delete_confirmation_template = "admin/vendor/delete_confirmation.html"
    search_fields = ("name",)
    list_display = ("id", "name", "commercial_type", "nif_id", "eu_id")
    ordering = ("-id",)
    list_filter = (NonCuratedDomains, "commercial_type",)
    fields = (
        "nb_antibodies",
        "recent_antibodies",
        "name",
        "nif_id",
        "eu_id",
        "commercial_type",
        "show_link"
    )
    readonly_fields = ("nb_antibodies", "recent_antibodies")
    inlines = [
        VendorSynonymInline,
        VendorDomainInline,
    ]

    @admin.display(description="Number of antibodies")
    def nb_antibodies(self, obj):
        return Antibody.objects.filter(vendor=obj).count()

    @admin.display(description=mark_safe("Recent antibodies<br/>(in queue)"))
    def recent_antibodies(self, obj, limit=10):
        antibodies = Antibody.objects.filter(vendor=obj, status=STATUS.QUEUE)
        # size = len(antibodies)
        if not antibodies.exists():
            return "None"
        return format_html_join(
            "\n", "<li>{}</li>", ((id_with_ab(a),) for a in antibodies)
        )

    def delete_view(self, request, object_id, extra_context=None):
        extra_context = extra_context or {}
        extra_context["vendors"] = list(
            self.model.objects.filter(~Q(id=object_id)))
        extra_context["nb_antibodies"] = list(
            Antibody.objects.filter(vendor=object_id))
        return super().delete_view(
            request,
            object_id,
            extra_context,
        )

    def _force_delete(self, src_vendor: Vendor):
        # We make copies of the iterables, just in case
        to_delete = [a for a in src_vendor.antibody_set.all()]
        to_delete.extend(d for d in src_vendor.vendordomain_set.all())
        for entity in to_delete:
            entity.delete()

    def _swap_ownership(self, src_vendor, target_vendor):
        # We transfer the antibodies to the new vendor
        for ab in src_vendor.antibody_set.all():
            target_vendor.antibody_set.add(ab)
        for domain in src_vendor.vendordomain_set.all():
            target_vendor.vendordomain_set.add(domain)
        for synonym in src_vendor.vendorsynonym_set.all():
            target_vendor.vendorsynonym_set.add(synonym)
        VendorSynonym.objects.create(name=src_vendor.name, vendor=target_vendor)
        src_vendor.antibody_set.remove()
        src_vendor.vendordomain_set.remove()

        # We save the updated model
        src_vendor.save()
        target_vendor.save()

    def get_deleted_objects(self, objs, request):
        if request.method == "POST":
            if not objs:
                return super().get_deleted_objects(objs, request)
            src_vendor = objs[0]
            # This case is only for deleting single vendor
            if "_swap_ownership" in request.POST:
                target_vendor = self.model.objects.filter(
                    id=request._post["vendors"]
                ).first()
                self._swap_ownership(src_vendor, target_vendor)
                return super().get_deleted_objects(objs, request)
            # This case if for deleting a vendor, forcing antibody deletion also
            if "_force_delete" in request.POST:
                self._force_delete(src_vendor)
                return super().get_deleted_objects(objs, request)
        return super().get_deleted_objects(objs, request)


@admin.register(Partner)
class PartnerAdmin(admin.ModelAdmin):
    pass


@admin.register(AntibodyStats)
class AntibodyStatsAdmin(admin.ModelAdmin):
    """Read-only admin for monitoring cached antibody statistics"""
    list_display = ('status', 'count', 'last_updated')
    readonly_fields = ('status', 'count', 'last_updated')
    
    def has_add_permission(self, request):
        # Prevent manual additions - managed by trigger
        return False
    
    def has_delete_permission(self, request, obj=None):
        # Allow deletion for manual refresh
        return True
