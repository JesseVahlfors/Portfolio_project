"""
URL configuration for portfolio_project project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.contrib import admin
from django.urls import path, include

from home.admin_permissions import permitted_shortcut
from sorting_api import SORT_URL_PATH
from sorting_api.views import sort

urlpatterns = [
    path('', include("home.urls")),
    # Keep Django's named view_on_site URL while protecting its object lookup.
    path(
        'admin/r/<path:content_type_id>/<path:object_id>/',
        admin.site.admin_view(permitted_shortcut),
    ),
    path('admin/', admin.site.urls),
    path('JSON_parser/', include("json_parser.urls")),
    path('compression_demo/', include("compression_demo.urls")),
    path(SORT_URL_PATH, sort, name='sorting-sort'),
]

if settings.DEBUG:
    urlpatterns += [
        path("__debug__/", include("debug_toolbar.urls")),
        path("__reload__/", include("django_browser_reload.urls")),
    ]
