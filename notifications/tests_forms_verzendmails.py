"""VerzendmailsForm: invulvelden, foto en leeg = standaard (verzendkoppeling.md)."""

from __future__ import annotations

from django.core.files.uploadedfile import SimpleUploadedFile

from core.test_base import MadeFlowTestCase
from notifications.forms import VerzendmailsForm
from notifications.models import Verzendmails


def _data(**velden: str) -> dict[str, str]:
    basis = {"vm-kaart": "1", "vm-ingepakt_aan": "on"}
    basis.update({f"vm-{k}": v for k, v in velden.items()})
    return basis


def _kanaal(beeld: object, x: int, y: int, kanaal: int) -> int:
    pixel = beeld.getpixel((x, y))  # type: ignore[attr-defined]
    return int(pixel[kanaal])


class VerzendmailsFormTests(MadeFlowTestCase):
    def test_geldige_tekst_wordt_opgeslagen_voor_de_eigen_bakkerij(self) -> None:
        form = VerzendmailsForm(
            _data(ingepakt_tekst="Hoi {voornaam}, {inhoud} zit erin.", ondertekening="Marit"),
            tenant=self.tenant,
            prefix="vm",
        )
        self.assertTrue(form.is_valid(), form.errors)
        opgeslagen = form.save()
        self.assertEqual(opgeslagen.tenant, self.tenant)
        self.assertEqual(opgeslagen.ondertekening, "Marit")

    def test_onbekend_invulveld_geeft_fout_met_de_lijst(self) -> None:
        form = VerzendmailsForm(
            _data(onderweg_tekst="Je {ordernummer}"), tenant=self.tenant, prefix="vm"
        )
        self.assertFalse(form.is_valid())
        fout = form.errors["onderweg_tekst"][0]
        self.assertIn("{ordernummer} kennen we niet", fout)
        self.assertIn("{bestelnummer}", fout)

    def test_leeg_veld_blijft_leeg_dus_standaard(self) -> None:
        form = VerzendmailsForm(_data(ingepakt_tekst="   "), tenant=self.tenant, prefix="vm")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().ingepakt_tekst, "")

    def test_te_lange_ondertekening_wordt_geweigerd(self) -> None:
        form = VerzendmailsForm(_data(ondertekening="x" * 61), tenant=self.tenant, prefix="vm")
        self.assertFalse(form.is_valid())

    def test_geen_afbeelding_als_foto_wordt_geweigerd(self) -> None:
        nep = SimpleUploadedFile("foto.svg", b"<svg></svg>", content_type="image/svg+xml")
        form = VerzendmailsForm(_data(), {"vm-foto": nep}, tenant=self.tenant, prefix="vm")
        self.assertFalse(form.is_valid())
        self.assertIn("foto", form.errors)

    def test_foto_weg_wist_de_foto(self) -> None:
        instelling = Verzendmails.objects.create(tenant=self.tenant, foto="verzendmails/x.jpg")
        form = VerzendmailsForm(
            _data(foto_weg="on"), instance=instelling, tenant=self.tenant, prefix="vm"
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.save().foto)

    def test_nieuwe_foto_rechtgezet_bijgesneden_tot_strook_en_vierkant(self) -> None:
        from io import BytesIO

        from PIL import Image

        # Links rood, rechts blauw; EXIF zegt 90 graden gedraaid, dus rechtgezet: boven rood.
        bron = Image.new("RGB", (2000, 1000), "red")
        bron.paste(Image.new("RGB", (1000, 1000), "blue"), (1000, 0))
        exif = Image.Exif()
        exif[0x0112] = 6
        exif[0x010F] = "Telefoonmerk"
        buffer = BytesIO()
        bron.save(buffer, format="JPEG", exif=exif)
        upload = SimpleUploadedFile("tafel.jpg", buffer.getvalue(), content_type="image/jpeg")
        form = VerzendmailsForm(_data(), {"vm-foto": upload}, tenant=self.tenant, prefix="vm")
        self.assertTrue(form.is_valid(), form.errors)
        strook = Image.open(form.cleaned_data["foto"]).convert("RGB")
        self.assertEqual(strook.size, (1072, 536))
        self.assertGreater(_kanaal(strook, 536, 20, 0), 200)  # boven rood: rechtgezet
        self.assertGreater(_kanaal(strook, 536, 515, 2), 200)  # onder blauw
        self.assertNotIn(0x010F, strook.getexif())
        instelling = form.save()
        self.assertEqual(Image.open(instelling.foto_rond).size, (176, 176))

    def test_png_upload_wordt_lichte_jpeg(self) -> None:
        from io import BytesIO

        from PIL import Image

        buffer = BytesIO()
        Image.new("RGBA", (1600, 900), (200, 120, 40, 128)).save(buffer, format="PNG")
        upload = SimpleUploadedFile("foto.png", buffer.getvalue(), content_type="image/png")
        form = VerzendmailsForm(_data(), {"vm-foto": upload}, tenant=self.tenant, prefix="vm")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(Image.open(form.cleaned_data["foto"]).format, "JPEG")
        self.assertTrue(form.cleaned_data["foto"].name.endswith(".jpg"))

    def test_foto_weg_wist_ook_het_vierkantje(self) -> None:
        instelling = Verzendmails.objects.create(
            tenant=self.tenant, foto="verzendmails/x.jpg", foto_rond="verzendmails/r.jpg"
        )
        form = VerzendmailsForm(
            _data(foto_weg="on"), instance=instelling, tenant=self.tenant, prefix="vm"
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.save().foto_rond)
