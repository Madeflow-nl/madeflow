"""
URL configuration for branding app.
"""

from django.urls import path

from . import views

app_name = "branding"

urlpatterns = [
    path("brandkit.css", views.brandkit_css, name="brandkit_css"),
    path("thema.css", views.thema_css, name="thema_css"),
]
