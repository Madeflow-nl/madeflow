"""Meldingenbel, PDF-venster en vaste knoppen van de backofficeschil in vier talen (BO01T012)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase

SCHIL = {
    "nl": (
        'aria-label="Meldingen"',
        ">Meldingen</span>",
        ">Alles gelezen</button>",
        ">Laden...</div>",
        ">Geen meldingen</div>",
        ">Sync nu</button>",
        ">Bekijk</button>",
        ">Ongedaan maken</button>",
        "PDF niet zichtbaar?",
        ">Download het bestand</a>",
        ">Afdrukken</button>",
        'aria-label="Sluiten"',
    ),
    "en": (
        'aria-label="Notifications"',
        ">Notifications</span>",
        ">Mark all as read</button>",
        ">Loading...</div>",
        ">No notifications</div>",
        ">Sync now</button>",
        ">View</button>",
        ">Undo</button>",
        "Can’t see the PDF?",
        ">Download the file</a>",
        ">Print</button>",
        'aria-label="Close"',
    ),
    "de": (
        'aria-label="Benachrichtigungen"',
        ">Benachrichtigungen</span>",
        ">Alle als gelesen markieren</button>",
        ">Wird geladen...</div>",
        ">Keine Benachrichtigungen</div>",
        ">Jetzt synchronisieren</button>",
        ">Ansehen</button>",
        ">Rückgängig machen</button>",
        "PDF nicht sichtbar?",
        ">Datei herunterladen</a>",
        ">Drucken</button>",
        'aria-label="Schließen"',
    ),
    "fr": (
        'aria-label="Notifications"',
        ">Notifications</span>",
        ">Tout marquer comme lu</button>",
        ">Chargement...</div>",
        ">Aucune notification</div>",
        ">Synchroniser maintenant</button>",
        ">Voir</button>",
        ">Annuler</button>",
        "Le PDF ne s’affiche pas ?",
        ">Télécharger le fichier</a>",
        ">Imprimer</button>",
        'aria-label="Fermer"',
    ),
}
ALLEEN_NL = (
    ">Meldingen</span>",
    ">Alles gelezen<",
    ">Laden...<",
    ">Geen meldingen<",
    ">Sync nu<",
    ">Bekijk<",
    ">Ongedaan maken<",
    "PDF niet zichtbaar?",
    ">Download het bestand<",
    ">Afdrukken<",
)


@override_settings(ALLOWED_HOSTS=["*"])
class SchilLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def _pagina(self, taal: str) -> str:
        user = User.objects.create_user(
            username=f"eigenaar_{taal}", password="testpass"
        )  # noqa: S106
        TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
            language_preference=taal,
        )
        client = Client()
        client.force_login(user)
        response = client.get(reverse("kastelling:tellen"))
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_schil(self) -> None:
        for taal, regels in SCHIL.items():
            html = self._pagina(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)

    def test_uitklapknop_meldingenbel(self) -> None:
        verwacht = {
            "nl": "expanded ? 'Toon minder' : 'Toon meer'",
            "en": "expanded ? 'Show less' : 'Show more'",
            "de": "expanded ? 'Weniger anzeigen' : 'Mehr anzeigen'",
            "fr": "expanded ? 'Afficher moins' : 'Afficher plus'",
        }
        for taal, uitdrukking in verwacht.items():
            html = self._pagina(taal)
            with self.subTest(taal=taal):
                self.assertIn(uitdrukking, html)
                if taal != "nl":
                    self.assertNotIn("Toon m", html)
