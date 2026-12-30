# Email Teksten - MadeFlow Platform

**Datum**: 23 februari 2026
**Bron**: `notifications/context.py` + `templates/emails/`

---

## 1. Bestelbevestiging (afhaal)

- **Subject**: Je bestelling is gelukt, {voornaam}!
- **Preheader**: Bedankt voor je bestelling {order_number}!
- **Banner**: ✓ Je bestelling is gelukt!
- **Body**: Hoi {voornaam}, Bedankt voor je bestelling bij {bakkerij_naam}! We gaan direct voor je aan de slag.
- **Cutoff hint**: **Bestelling wijzigen?** dat kan xx dagen(cut off days) voor je afhaaldag voor xx uur(cutoff time). Neem gerust contact met ons op!
- **Blokken**: Afhaalgegevens, Jouw gegevens, Order card
- **CTA**: Bekijk je bestelling
- **Contact**: Vragen over je bestelling?

---

## 2. Bestelbevestiging (bakkerij - intern)

- **Subject**: Nieuwe bestelling ontvangen: {order_number}
- **Preheader**: {customer_name} - {fulfilment_type} - €{total}
- **Body**: Nieuwe bestelling #{order_number}
- **Blokken**: Klanttabel (naam, email, telefoon, type, aantal), Producten, Prijsopbouw met transactiekosten, Afhaalinfo
- **CTA**: Bekijk in backoffice

---

## 3. Betaling mislukt

- **Subject**: Je betaling is niet gelukt 😕
- **Preheader**: Je bestelling is wel voor je bewaard - probeer het opnieuw
- **Banner**: ✗ De betaling is helaas niet gelukt!
- **Body**: Hoi {voornaam}, De betaling voor je bestelling bij {bakkerij_naam} is helaas niet gelukt. Je bestelling is wel voor je bewaard. Probeer het direct opnieuw via onderstaande knop.
- **Blokken**: Order card
- **CTA**: Opnieuw betalen
- **Contact**: Vragen over je bestelling?

---

## 4. Checkout reminder (1u)

- **Subject**: Je bestelling staat nog open!
- **Preheader**: Je was er bijna!
- **Banner**: geen
- **Body**: Hoi {voornaam}, Je bestelling staat nog open. Rond je bestelling af, dan gaan wij direct voor je aan de slag!
- **Blokken**: Order card
- **CTA**: Bestelling afronden
- **Contact**: Vragen over je bestelling?

---

## 5. Betaalherinnering (24u)

- **Subject**: Herinnering: Je bestelling staat nog open! 😊
- **Preheader**: Rond je bestelling af, dan gaan wij er direct mee aan de slag!
- **Banner**: ⏳ Rond je bestelling af!
- **Body**: Hoi {voornaam}, Je bestelling bij {bakkerij_naam} is nog niet afgerond. Als je hem niet afrondt, wordt deze bestelling automatisch geannuleerd.
- **Blokken**: Order card
- **CTA**: Bestelling afronden
- **Contact**: Vragen over je bestelling?

---

## 6. Bestelling geannuleerd

- **Subject**: Je bestelling is geannuleerd
- **Preheader**: Je bestelling bij {bakkerij} is helaas geannuleerd
- **Banner**: ✗ Bestelling geannuleerd
- **Body**: Hoi {voornaam}, Je bestelling #{order_number} is helaas geannuleerd. **Reden:** {cancellation_reason}. Je betaling wordt automatisch teruggestort. Dit kan enkele werkdagen duren.
- **Blokken**: Order card (doorgestreept)
- **CTA**: Naar de webshop
- **Contact**: Vragen over je bestelling?

---

## 7. Bakdag herinnering

- **Subject**: Vannacht gaan we voor je bakken!
- **Preheader**: Vannacht gaan we met je bestelling aan de slag.
- **Banner**: geen
- **Body**: Hoi {voornaam}, Vannacht bakken we speciaal voor jou:
- **Blokken**: Productlijst (simple card), Afhaalgegevens
- **Afsluiting**:
- **CTA**: Bekijk je bestelling

---

## 8. Bestelling klaar

- **Subject**: Je bestelling ligt klaar! 🍞🔥😊
- **Preheader**: Ophalen bij {location_name} - Tot straks!
- **Banner**: ✓ Je bestelling ligt voor je klaar!
- **Body**: Hoi {voornaam}, Je bestelling bij {bakkerij_naam} ligt voor je klaar!
- **Blokken**: Productlijst (simple card), Afhaalgegevens
- **CTA**: Route plannen
- **FAQ**: Kan ik mijn bestelling nog wijzigen? Neem zo snel mogelijk contact met ons op. Tot 24 uur voor de bakdag kunnen we je bestelling nog aanpassen.
- **Contact**: Vragen over je bestelling?

---

## 9. Review - Google

- **Subject**: Was het een cadeautje? 🎁
- **Preheader**: Was het lekker? Heeft het je gesmaakt? Ben je blij?
- **Banner**: geen
- **Body**: Hoi {voornaam}, We hopen dat je hebt genoten van je bestelling!
- **Blokken**: Productlijst (simple card)
- **Afsluiting**: Je doet ons een groot plezier door anderen te vertellen hoe blij je van ons wordt! 😊
- **CTA**: Review achterlaten op Google
- **Contact**: Niet helemaal tevreden? We lossen het graag op!

---

## 10. Review - Sterren (emoji)

- **Subject**: Werd je 😍 van je {first_product}?
- **Preheader**: We hebben ons best voor je gedaan!
- **Banner**: geen
- **Body**: Hoi {voornaam}, Werd je 😍 van je {product_name}?
- **Blokken**: Emoji rating card (😞😕😐🙂😍) met "Een klik, klaar!"
- **Contact**: Niet helemaal tevreden? We lossen het graag op!
