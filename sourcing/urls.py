"""URL-routes voor de pakbon-intake (sourcing)."""

from __future__ import annotations

from django.urls import path

from sourcing import (
    views,
    views_certificaat,
    views_factuur,
    views_massabalans,
    views_profiel,
    views_review,
    views_trace,
)

app_name = "sourcing"

urlpatterns = [
    path("api/upload/", views.pakbon_upload, name="pakbon_upload"),
    path("api/factuur/upload/", views.factuur_upload, name="factuur_upload"),
    path(
        "api/handmatig/",
        views.levering_handmatig_aanmaken,
        name="levering_handmatig_aanmaken",
    ),
    path(
        "api/handmatig/opties/",
        views.levering_handmatig_opties,
        name="levering_handmatig_opties",
    ),
    path(
        "api/handmatig/vorige/<int:supplier_id>/",
        views.levering_handmatig_vorige,
        name="levering_handmatig_vorige",
    ),
    path("overzicht/", views_review.pakbon_leveringen_page, name="pakbon_leveringen_page"),
    path("invoeren/", views.levering_invoeren_page, name="levering_invoeren_page"),
    path("facturen/", views_factuur.facturen_page, name="facturen_page"),
    path(
        "facturen/<int:factuur_id>/",
        views_factuur.factuur_afstemmen_page,
        name="factuur_afstemmen_page",
    ),
    path(
        "facturen/<int:factuur_id>/leverancier/",
        views_factuur.factuur_leverancier_zetten,
        name="factuur_leverancier_zetten",
    ),
    path(
        "facturen/<int:factuur_id>/prijzen/",
        views_factuur.factuur_prijzen_overnemen,
        name="factuur_prijzen_overnemen",
    ),
    path(
        "facturen/<int:factuur_id>/regel/<int:regel_id>/levering/",
        views_factuur.factuurregel_levering_maken,
        name="factuurregel_levering_maken",
    ),
    path("wachtrij/", views_review.pakbon_wachtrij_page, name="pakbon_wachtrij_page"),
    path("massabalans/", views_massabalans.massabalans_page, name="massabalans_page"),
    path("certificaten/", views_certificaat.certificaten_page, name="certificaten_page"),
    path("leveranciers/", views_profiel.leveranciers_page, name="leveranciers_page"),
    path(
        "leveranciers/<int:supplier_id>/profiel/",
        views_profiel.leveranciersprofiel_bewerken,
        name="leveranciersprofiel_bewerken",
    ),
    path(
        "certificaten/<int:certificaat_id>/",
        views_certificaat.certificaat_bewerken,
        name="certificaat_bewerken",
    ),
    path(
        "massabalans/export.csv",
        views_massabalans.massabalans_export_csv,
        name="massabalans_export_csv",
    ),
    path(
        "massabalans/export.pdf",
        views_massabalans.massabalans_export_pdf,
        name="massabalans_export_pdf",
    ),
    path(
        "massabalans/archiveer/",
        views_massabalans.massabalans_archiveer,
        name="massabalans_archiveer",
    ),
    path(
        "massabalans/archief/<int:archief_id>/download/",
        views_massabalans.massabalans_archief_download,
        name="massabalans_archief_download",
    ),
    path("trace/", views_trace.trace_page, name="trace_page"),
    path("trace/export.pdf", views_trace.trace_export_pdf, name="trace_export_pdf"),
    path("api/wachtrij/", views_review.pakbon_wachtrij, name="pakbon_wachtrij"),
    path(
        "api/<int:levering_id>/regel/<int:regel_id>/koppel/",
        views_review.pakbon_regel_koppel,
        name="pakbon_regel_koppel",
    ),
    path(
        "api/<int:levering_id>/regel/<int:regel_id>/nieuw-ingredient/",
        views_review.pakbon_regel_nieuw_ingredient,
        name="pakbon_regel_nieuw_ingredient",
    ),
    path(
        "api/<int:levering_id>/regel/<int:regel_id>/klopt/",
        views_review.pakbon_regel_klopt,
        name="pakbon_regel_klopt",
    ),
    path(
        "api/<int:levering_id>/regel/<int:regel_id>/inhoud/",
        views_review.pakbon_regel_inhoud,
        name="pakbon_regel_inhoud",
    ),
    path(
        "api/<int:levering_id>/regel/<int:regel_id>/bio/",
        views_review.pakbon_regel_bio,
        name="pakbon_regel_bio",
    ),
    path(
        "api/<int:levering_id>/regel/<int:regel_id>/correctie/",
        views_review.pakbon_regel_correctie,
        name="pakbon_regel_correctie",
    ),
    path(
        "api/<int:levering_id>/regel/<int:regel_id>/soort/",
        views_review.pakbon_regel_soort,
        name="pakbon_regel_soort",
    ),
    path(
        "api/<int:levering_id>/regel/<int:regel_id>/verwijder/",
        views_review.pakbon_regel_verwijder,
        name="pakbon_regel_verwijder",
    ),
    path("api/<int:levering_id>/bevestig/", views_review.pakbon_bevestig, name="pakbon_bevestig"),
    path(
        "api/<int:levering_id>/annuleer/",
        views_review.pakbon_annuleren,
        name="pakbon_annuleren",
    ),
    path(
        "api/<int:levering_id>/herlees/",
        views_review.pakbon_herlezen,
        name="pakbon_herlezen",
    ),
    path(
        "api/voorraadtelling/",
        views_review.voorraad_telling_invoeren,
        name="voorraad_telling_invoeren",
    ),
    path(
        "api/voorraadtellingen/",
        views_review.voorraad_tellingen_bulk_invoeren,
        name="voorraad_tellingen_bulk_invoeren",
    ),
]
