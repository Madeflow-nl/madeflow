"""Backoffice CRUD voor `ProductOption` (genest onder product)."""

from __future__ import annotations

from django.db.models import QuerySet
from django.shortcuts import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet

from api.serializers import ProductOptionSerializer
from api.serializers.product_option_price import (
    OptionCategoryPriceMatrixSerializer,
    OptionCategoryPriceWriteSerializer,
)
from core.models import TenantStaff
from core.permissions import RolePermission
from products.models import PriceCategory, Product, ProductOption


class ProductOptionViewSet(ModelViewSet):  # type: ignore[misc]
    """CRUD for product options (nested under product)."""

    serializer_class = ProductOptionSerializer
    permission_classes = [IsAuthenticated, RolePermission]
    required_role = TenantStaff.ROLE_BAKER

    def get_queryset(self) -> QuerySet[ProductOption]:
        tenant = self.request.tenant
        return ProductOption.objects.filter(
            product_id=self.kwargs["product_pk"],
            product__tenant=tenant,
        ).order_by("display_order")

    def perform_create(self, serializer: ProductOptionSerializer) -> None:
        tenant = self.request.tenant
        product = get_object_or_404(Product, pk=self.kwargs["product_pk"], tenant=tenant)
        serializer.save(product=product)


class OptionCategoryPriceView(APIView):  # type: ignore[misc]
    """Lees en schrijf de optie-prijzen-matrix (per prijscategorie) van één optie.

    GET geeft de matrix (excl/incl + beschikbaarheid + B1-terugval-markering),
    PUT slaat de meegestuurde rijen op en geeft de verse matrix terug.
    """

    permission_classes = [IsAuthenticated, RolePermission]
    required_role = TenantStaff.ROLE_BAKER

    def _get_option(self) -> ProductOption:
        return get_object_or_404(
            ProductOption,
            pk=self.kwargs["option_pk"],
            product_id=self.kwargs["product_pk"],
            product__tenant=self.request.tenant,
        )

    def _active_categories(self) -> list[PriceCategory]:
        return list(
            PriceCategory.objects.for_tenant(self.request.tenant)
            .filter(is_active=True)
            .order_by("display_order")
        )

    def _matrix(self, option: ProductOption) -> dict[str, object]:
        serializer = OptionCategoryPriceMatrixSerializer(
            option,
            context={"request": self.request, "active_categories": self._active_categories()},
        )
        data: dict[str, object] = serializer.data
        return data

    def get(self, request: Request, product_pk: int, option_pk: int) -> Response:
        return Response(self._matrix(self._get_option()))

    def put(self, request: Request, product_pk: int, option_pk: int) -> Response:
        option = self._get_option()
        write = OptionCategoryPriceWriteSerializer(
            data=request.data, context={"request": request, "option": option}
        )
        write.is_valid(raise_exception=True)
        write.save()
        return Response(self._matrix(option))
