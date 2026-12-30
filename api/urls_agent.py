"""Routes van de agent-ingang, alleen op de backoffice-host (ADR-0018 Regel 3).

Elke route hier staat met ``AgentTokenAuthentication`` in ``tests/auth_entrypoints.json``.
"""

from django.urls import path

from api.views.agent import (
    AgentBestellingenView,
    AgentBestellingView,
    AgentPingView,
    AgentProductenView,
    AgentVoorstelUitvoerenView,
    AgentVoorstelView,
)
from api.views.agent_beheer import (
    AgentBeheerActieView,
    AgentBeheerLeesView,
    AgentBeheerUitvoerenView,
)
from api.views.agent_boekingsdag import AgentBoekingsdagDichtView, AgentBoekingsdagenView
from api.views.agent_inkoop import (
    AgentAnnuleerView,
    AgentBevestigView,
    AgentBonView,
    AgentHandmatigView,
    AgentHerleesView,
    AgentIngredientenView,
    AgentLeveringenView,
    AgentLeveringView,
    AgentRegelKoppelView,
)
from api.views.agent_ontgrendel import AgentOntgrendelView

app_name = "agent"

urlpatterns = [
    path("ping/", AgentPingView.as_view(), name="ping"),
    path("ontgrendel/", AgentOntgrendelView.as_view(), name="ontgrendel"),
    path("beheer/lees/", AgentBeheerLeesView.as_view(), name="beheer-lees"),
    path("beheer/actie/", AgentBeheerActieView.as_view(), name="beheer-actie"),
    path(
        "beheer/voorstellen/<int:voorstel_id>/uitvoeren/",
        AgentBeheerUitvoerenView.as_view(),
        name="beheer-uitvoeren",
    ),
    path("bestellingen/", AgentBestellingenView.as_view(), name="bestellingen"),
    path("bestellingen/<str:bestelnummer>/", AgentBestellingView.as_view(), name="bestelling"),
    path("producten/", AgentProductenView.as_view(), name="producten"),
    path("boekingsdagen/", AgentBoekingsdagenView.as_view(), name="boekingsdagen"),
    path("boekingsdagen/dicht/", AgentBoekingsdagDichtView.as_view(), name="boekingsdag-dicht"),
    path("inkoop/leveringen/", AgentLeveringenView.as_view(), name="inkoop-leveringen"),
    path(
        "inkoop/leveringen/<int:levering_id>/",
        AgentLeveringView.as_view(),
        name="inkoop-levering",
    ),
    path("inkoop/ingredienten/", AgentIngredientenView.as_view(), name="inkoop-ingredienten"),
    path("inkoop/bonnen/", AgentBonView.as_view(), name="inkoop-bon"),
    path(
        "inkoop/leveringen/<int:levering_id>/herlezen/",
        AgentHerleesView.as_view(),
        name="inkoop-herlezen",
    ),
    path(
        "inkoop/leveringen/<int:levering_id>/annuleren/",
        AgentAnnuleerView.as_view(),
        name="inkoop-annuleren",
    ),
    path(
        "inkoop/leveringen/<int:levering_id>/regels/<int:regel_id>/koppelen/",
        AgentRegelKoppelView.as_view(),
        name="inkoop-koppelen",
    ),
    path("inkoop/handmatig/", AgentHandmatigView.as_view(), name="inkoop-handmatig"),
    path(
        "inkoop/leveringen/<int:levering_id>/bevestigen/",
        AgentBevestigView.as_view(),
        name="inkoop-bevestigen",
    ),
    path("voorstellen/", AgentVoorstelView.as_view(), name="voorstel"),
    path(
        "voorstellen/<int:voorstel_id>/uitvoeren/",
        AgentVoorstelUitvoerenView.as_view(),
        name="voorstel-uitvoeren",
    ),
]
