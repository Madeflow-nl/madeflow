# Orderregel-invoervalidatie

De backoffice accepteert uitsluitend een JSON-array van objecten. Productregels hebben
positieve gehele product-IDs en aantallen (maximaal de bestaande 999). Vrije regels hebben
een positief eindig bedrag en optionele gehele tarief-IDs; ontbrekend aantal blijft 1.
Optiekeuzes zijn een lijst van positieve gehele IDs; persoonlijke tekst en omschrijving
zijn tekst. Geen booleans, fracties of ongeldige typen stil omzetten naar andere waarden.
Lege winkelwagens houden de bestaande foutmelding. Product/vrij-bedrag-XOR en tenant-/
tariefvalidatie blijven in de service. Bedragen hebben geen nieuw commercieel plafond.

De Form weigert vóór klantaanmaak; de view toont de veldfout in het bestaande messages-blok
van templates/orders/order_create.html. Geen template, browserinteractie of layoutwijziging.
De service bewaakt positieve gehele aantallen en eindige bedragen ook zonder formulier.

Code: orders/forms.py, orders/views/order_create.py, orders/services/order_create_prepare.py,
orders/services/free_line.py. Tests: orders/tests_order_line_validation.py en bestaande
order-create-, formulier-, custom-text-, vrije-regel- en capaciteitsregressies.
Geen nieuwe gebruikersactie of externe aanroep; bestaande auditlogging blijft gelden.
Publicatie: synthetische testinvoer; alle gewijzigde geselecteerde blobs opnieuw pending.
