from django.contrib import admin
from django.contrib.auth.decorators import login_not_required
from django.db import connection
from django.http import HttpResponse
from django.urls import include, path

admin.site.site_header = "UGS RD Matching: data"
admin.site.site_title = "UGS data"


@login_not_required
def health(request):
    """For the heartbeat (deploy/service_alerts.py): 200 "ok" while the site runs and can read its database. No
    login and nothing about the data."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return HttpResponse("ok", content_type="text/plain")


urlpatterns = [
    path("health/", health, name="health"),
    path("admin/", admin.site.urls),
    path("", include("colleges.urls")),
]
