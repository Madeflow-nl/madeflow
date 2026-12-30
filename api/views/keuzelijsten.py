"""Backoffice-API voor keuzelijsten, keuzes en koppelingen (ADR-0025).

Alleen HTTP: elke schrijfactie gaat via ``products/services/keuzes_beheer.py``. Alles wordt
binnen de zaak van het verzoek opgezocht; iets van een andere zaak geeft 404.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from api.serializers.keuzelijst import KeuzelijstSerializer, KeuzeSerializer, KoppelingSerializer
from api.views.product_options import OptionCategoryPriceView
from core.models import TenantStaff
from core.permissions import RolePermission
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption
from products.services import keuzes_beheer


def _fout(exc: ValidationError) -> Response:
    return Response({"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST)


class _Beheer(APIView):  # type: ignore[misc]
    permission_classes = [IsAuthenticated, RolePermission]
    required_role = TenantStaff.ROLE_BAKER

    def _lijst(self, pk: int) -> Keuzelijst:
        lijst: Keuzelijst = get_object_or_404(
            Keuzelijst.objects.for_tenant(self.request.tenant), pk=pk
        )
        return lijst

    def _product(self, pk: int) -> Product:
        product: Product = get_object_or_404(Product.objects.for_tenant(self.request.tenant), pk=pk)
        return product

    def _keuze(self, lijst: Keuzelijst, pk: int) -> ProductOption:
        return get_object_or_404(ProductOption, pk=pk, lijst=lijst)


class KeuzelijstenView(_Beheer):
    """GET alle lijsten van de zaak met keuzes; POST een nieuwe lijst."""

    def get(self, request: Request) -> Response:
        lijsten = (
            Keuzelijst.objects.for_tenant(request.tenant)
            .prefetch_related("keuzes", "koppelingen__product")
            .order_by("volgorde", "naam", "id")
        )
        return Response(KeuzelijstSerializer(lijsten, many=True).data)

    def post(self, request: Request) -> Response:
        data = KeuzelijstSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            lijst = keuzes_beheer.bewaar_lijst(
                tenant=request.tenant,
                actor=request.user,
                naam=data.validated_data["naam"],
                volgorde=data.validated_data.get("volgorde", 0),
            )
        except ValidationError as exc:
            return _fout(exc)
        return Response(KeuzelijstSerializer(lijst).data, status=status.HTTP_201_CREATED)


class KeuzelijstView(_Beheer):
    """PATCH naam/volgorde; DELETE alleen als de lijst nergens aan hangt."""

    def patch(self, request: Request, pk: int) -> Response:
        lijst = self._lijst(pk)
        data = KeuzelijstSerializer(lijst, data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        try:
            keuzes_beheer.bewaar_lijst(
                tenant=request.tenant,
                actor=request.user,
                lijst=lijst,
                naam=data.validated_data.get("naam", lijst.naam),
                volgorde=data.validated_data.get("volgorde", lijst.volgorde),
            )
        except ValidationError as exc:
            return _fout(exc)
        return Response(KeuzelijstSerializer(lijst).data)

    def delete(self, request: Request, pk: int) -> Response:
        try:
            keuzes_beheer.verwijder_lijst(
                tenant=request.tenant, actor=request.user, lijst=self._lijst(pk)
            )
        except ValidationError as exc:
            return _fout(exc)
        return Response(status=status.HTTP_204_NO_CONTENT)


class KeuzesView(_Beheer):
    """POST een keuze in een lijst."""

    def post(self, request: Request, lijst_pk: int) -> Response:
        lijst = self._lijst(lijst_pk)
        data = KeuzeSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            keuze = keuzes_beheer.bewaar_keuze(
                tenant=request.tenant, actor=request.user, lijst=lijst, velden=data.validated_data
            )
        except ValidationError as exc:
            return _fout(exc)
        return Response(KeuzeSerializer(keuze).data, status=status.HTTP_201_CREATED)


class KeuzeView(_Beheer):
    """PATCH of DELETE één keuze."""

    def patch(self, request: Request, lijst_pk: int, pk: int) -> Response:
        lijst = self._lijst(lijst_pk)
        keuze = self._keuze(lijst, pk)
        data = KeuzeSerializer(keuze, data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        try:
            keuzes_beheer.bewaar_keuze(
                tenant=request.tenant,
                actor=request.user,
                lijst=lijst,
                keuze=keuze,
                velden=data.validated_data,
            )
        except ValidationError as exc:
            return _fout(exc)
        return Response(KeuzeSerializer(keuze).data)

    def delete(self, request: Request, lijst_pk: int, pk: int) -> Response:
        lijst = self._lijst(lijst_pk)
        keuzes_beheer.verwijder_keuze(
            tenant=request.tenant, actor=request.user, keuze=self._keuze(lijst, pk)
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class KeuzePrijzenView(OptionCategoryPriceView):
    """Meerprijs per prijscategorie van een keuze in een lijst (zelfde matrix als de opties)."""

    def _get_option(self) -> ProductOption:
        lijst = get_object_or_404(
            Keuzelijst.objects.for_tenant(self.request.tenant), pk=self.kwargs["lijst_pk"]
        )
        return get_object_or_404(ProductOption, pk=self.kwargs["option_pk"], lijst=lijst)

    def get(self, request: Request, lijst_pk: int, option_pk: int) -> Response:
        return super().get(request, 0, option_pk)

    def put(self, request: Request, lijst_pk: int, option_pk: int) -> Response:
        return super().put(request, 0, option_pk)


class KoppelingenView(_Beheer):
    """GET de lijsten aan een product; POST een lijst koppelen."""

    def get(self, request: Request, product_pk: int) -> Response:
        product = self._product(product_pk)
        koppelingen = ProductKeuzelijst.objects.for_tenant(request.tenant).filter(product=product)
        return Response(KoppelingSerializer(koppelingen.select_related("lijst"), many=True).data)

    def post(self, request: Request, product_pk: int) -> Response:
        product = self._product(product_pk)
        data = KoppelingSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        velden: dict[str, Any] = dict(data.validated_data)
        lijst = self._lijst(int(velden.pop("lijst_id")))
        try:
            koppeling = keuzes_beheer.bewaar_koppeling(
                tenant=request.tenant,
                actor=request.user,
                product=product,
                lijst=lijst,
                velden=velden,
            )
        except ValidationError as exc:
            return _fout(exc)
        return Response(KoppelingSerializer(koppeling).data, status=status.HTTP_201_CREATED)


class KoppelingView(_Beheer):
    """PATCH hoeveel keuzes er moeten; DELETE de lijst van het product halen."""

    def _koppeling(self, product_pk: int, pk: int) -> ProductKeuzelijst:
        koppeling: ProductKeuzelijst = get_object_or_404(
            ProductKeuzelijst.objects.for_tenant(self.request.tenant),
            pk=pk,
            product=self._product(product_pk),
        )
        return koppeling

    def patch(self, request: Request, product_pk: int, pk: int) -> Response:
        koppeling = self._koppeling(product_pk, pk)
        data = KoppelingSerializer(koppeling, data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        velden: dict[str, Any] = dict(data.validated_data)
        velden.pop("lijst_id", None)
        try:
            keuzes_beheer.bewaar_koppeling(
                tenant=request.tenant,
                actor=request.user,
                product=koppeling.product,
                lijst=koppeling.lijst,
                koppeling=koppeling,
                velden=velden,
            )
        except ValidationError as exc:
            return _fout(exc)
        return Response(KoppelingSerializer(koppeling).data)

    def delete(self, request: Request, product_pk: int, pk: int) -> Response:
        keuzes_beheer.ontkoppel(
            tenant=request.tenant, actor=request.user, koppeling=self._koppeling(product_pk, pk)
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
