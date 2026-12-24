from django.conf import settings
from django.conf.urls.static import static
from django.contrib.sitemaps.views import sitemap
from django.urls import path

from .sitemaps import MainViewSitemap, ProjectsViewSitemap
from .views import ContactView, MainView, ProjectDetailView, ProjectsView, WorkflowsView, robots_txt

sitemaps = {
    "main": MainViewSitemap,
    "projects": ProjectsViewSitemap,
}

urlpatterns = [
    path("", MainView.as_view(), name="home/main_page"),
    path("contact/", ContactView.as_view(), name="contact"),
    path("ai-workflows/", WorkflowsView.as_view(), name="home/ai_workflows"),
    path("projects/", ProjectsView.as_view(), name="home/projects"),
    path(
        "projects/<slug:slug>/", ProjectDetailView.as_view(), name="home/project_detail"
    ),
    path("sitemap.xml", sitemap, {"sitemaps": sitemaps}, name="sitemap"),
    path("robots.txt", robots_txt, name="robots_txt"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
