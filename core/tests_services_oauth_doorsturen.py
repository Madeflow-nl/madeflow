"""OAuth-callback naar de juiste installatie (PLAN_KLANTENLAAG_SCHEIDING, COMMIT_2)."""

from __future__ import annotations

from django.apps import apps
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from core.services.oauth_doorsturen import doorstuur_url
from core.services.oauth_state import store_oauth_state

KLANTEN = {"OAUTH_STATE_PREFIX": "c.", "OAUTH_DOORSTUUR_HOSTS": {"p.": "prod.example.com"}}
CALLBACKS: tuple[str, ...] = (
    "/oauth/callback/moneybird/",
    "/oauth/callback/exact/",
    "/oauth/callback/google/",
    "/oauth/callback/mollie/",
    "/oauth/callback/linkedin/",
)
# LinkedIn hoort bij een private app; de open versie heeft die route niet.
if not apps.is_installed("linkedin"):
    CALLBACKS = tuple(pad for pad in CALLBACKS if "linkedin" not in pad)


@override_settings(**KLANTEN)
class DoorstuurUrlTests(SimpleTestCase):
    def _url(self, query: str, host: str = "") -> str | None:
        request = RequestFactory().get(f"/oauth/callback/exact/?{query}")
        if host:
            request.META["HTTP_HOST"] = host
            request.META["HTTP_X_FORWARDED_HOST"] = host
        return doorstuur_url(request)

    def test_eigen_voorvoegsel_blijft_hier(self) -> None:
        self.assertIsNone(self._url("code=x&state=c.abc"))

    def test_vreemd_voorvoegsel_gaat_met_identieke_query_door(self) -> None:
        self.assertEqual(
            self._url("code=x%2By&state=p.abc&error="),
            "https://prod.example.com/oauth/callback/exact/?code=x%2By&state=p.abc&error=",
        )

    def test_onbekend_of_ontbrekend_voorvoegsel_gaat_naar_de_view(self) -> None:
        for query in ("code=x&state=abc", "code=x&state=z.abc", "code=x", ""):
            with self.subTest(query=query):
                self.assertIsNone(self._url(query))

    def test_host_uit_het_verzoek_telt_nooit(self) -> None:
        url = self._url("state=p.abc", host="kwaad.example.org")
        self.assertEqual(url, "https://prod.example.com/oauth/callback/exact/?state=p.abc")

    @override_settings(OAUTH_STATE_PREFIX="", OAUTH_DOORSTUUR_HOSTS={})
    def test_zonder_instelling_huidig_gedrag(self) -> None:
        self.assertIsNone(self._url("state=p.abc"))


@override_settings(ALLOWED_HOSTS=["*"], MADEFLOW_DOMAIN="madeflow.nl", **KLANTEN)
class CallbackRoutesTests(TestCase):
    def test_elke_callback_stuurt_vreemde_state_door(self) -> None:
        for pad in CALLBACKS:
            with self.subTest(pad=pad):
                resp = self.client.get(f"{pad}?code=x&state=p.abc", HTTP_HOST="madeflow.nl")
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(
                    resp["Location"], f"https://prod.example.com{pad}?code=x&state=p.abc"
                )

    def test_onbekende_eigen_state_blijft_400(self) -> None:
        resp = self.client.get(
            "/oauth/callback/exact/?code=x&state=c.onbekend", HTTP_HOST="madeflow.nl"
        )
        self.assertEqual(resp.status_code, 400)


class StateVoorvoegselTests(TestCase):
    @override_settings(OAUTH_STATE_PREFIX="c.")
    def test_state_draagt_het_voorvoegsel(self) -> None:
        self.assertTrue(store_oauth_state(1, "exact", user_id=1).startswith("c."))

    @override_settings(OAUTH_STATE_PREFIX="")
    def test_zonder_voorvoegsel_ongewijzigd(self) -> None:
        state = store_oauth_state(1, "exact", user_id=1)
        self.assertNotIn(".", state)


@override_settings(**KLANTEN)
class DecoratorTests(SimpleTestCase):
    def test_decorator_stuurt_door_of_roept_de_view_aan(self) -> None:
        from django.http import HttpResponse

        from core.services.oauth_doorsturen import stuur_door_naar_installatie

        view = stuur_door_naar_installatie(lambda request: HttpResponse("view"))
        door = view(RequestFactory().get("/oauth/callback/exact/?state=p.abc"))
        self.assertEqual(door.status_code, 302)
        self.assertEqual(
            door["Location"], "https://prod.example.com/oauth/callback/exact/?state=p.abc"
        )
        hier = view(RequestFactory().get("/oauth/callback/exact/?state=c.abc"))
        self.assertEqual(hier.content, b"view")

    def test_te_lange_vreemde_state_wordt_niet_doorgestuurd(self) -> None:
        request = RequestFactory().get("/oauth/callback/exact/?state=p." + "a" * 300)
        self.assertIsNone(doorstuur_url(request))
