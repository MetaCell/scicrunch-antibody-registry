from pathlib import Path

import ninja
from django.urls import path, re_path
from django.views.static import serve

from accounts_api.api import api

urlpatterns = [
    path("api/", api.urls),
    # Swagger UI assets of the /api/docs page, straight from the ninja package
    re_path(r"^static/(?P<path>ninja/.+)$", serve,
            {"document_root": Path(ninja.__file__).parent / "static"}),
]
