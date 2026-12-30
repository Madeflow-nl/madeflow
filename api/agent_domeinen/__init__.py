"""Domeinen van de brede agent-sleutel (ADR-0019).

Elk domein-module registreert zijn tools bij ``api.services.agent_actie`` (schrijven) en
``api.services.agent_lezen_beheer`` (lezen). Een domein roept alleen de bestaande services van
zijn app aan en importeert nooit iets van de rode lijst (``tests/test_agent_rode_lijst.py``).
"""

DOMEINEN: tuple[str, ...] = (
    "recepten",
    "producten",
    "planning",
    "bestelstatus",
    "klantmail",
    "inhoud",
)


def laad() -> None:
    """Importeer alle domeinen zodat hun tools geregistreerd zijn."""
    from importlib import import_module

    for naam in DOMEINEN:
        import_module(f"api.agent_domeinen.{naam}")
