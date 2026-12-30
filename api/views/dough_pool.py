"""Backoffice-API voor pot-beheer.

Alleen HTTP en binding: de invoer komt via de serializers uit
``api/serializers/dough_pool.py``, het schrijven gebeurt in
``products/services/dough_pool_admin.py`` (dat het logboek en het vangnet
verzorgt), en het leden-voorstel komt uit ``dough_pool_suggest``.

**De vlag is de voordeur.** Staat ``dough_pool_enabled`` uit, dan bestaan deze
endpoints voor die bakkerij niet: een lege lijst en een 404 op alles wat een
pot aanwijst. Zo kan een half ingerichte pot nooit stilletjes de verkoop
beinvloeden bij een bakkerij die de feature niet aan heeft staan.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from rest_framework import status as http_status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ViewSet

from api.serializers.dough_pool import (
    DoughPoolDayKilosSerializer,
    DoughPoolMembersSerializer,
    DoughPoolSerializer,
)
from core.models import TenantStaff
from core.permissions import RolePermission
from products.models import DoughPool, DoughPoolMember, Product
from products.services.dough_pool_admin import (
    delete_pool,
    save_pool,
    set_day_kilos,
    set_members,
)
from products.services.dough_pool_suggest import suggested_members

if TYPE_CHECKING:
    from django.db.models import QuerySet
    from rest_framework.request import Request


def _pool_payload(pool: DoughPool) -> dict[str, Any]:
    """De pot zoals de backoffice hem toont, inclusief zijn leden."""
    return {
        "id": pool.pk,
        "name": pool.name,
        "is_active": pool.is_active,
        "recipe_id": pool.recipe_id,
        "bake_schedule": pool.bake_schedule,
        "members": [
            {
                "product_id": lid.product_id,
                "product_name": lid.product.name,
                "manual_dough_grams": (
                    str(lid.manual_dough_grams) if lid.manual_dough_grams is not None else None
                ),
            }
            for lid in pool.members.all()
        ],
    }


class DoughPoolViewSet(ViewSet):  # type: ignore[misc]
    """Potten bekijken, aanmaken, bijstellen en hun leden zetten."""

    permission_classes = [IsAuthenticated, RolePermission]
    required_role = TenantStaff.ROLE_BAKER

    def _queryset(self) -> QuerySet[DoughPool]:
        """Leeg zolang de vlag uit staat; de pot bestaat dan niet voor deze bakkerij."""
        tenant = self.request.tenant
        if not tenant.dough_pool_enabled:
            return DoughPool.objects.none()
        potten: QuerySet[DoughPool] = DoughPool.objects.for_tenant(tenant).prefetch_related(
            "members__product"
        )
        return potten

    def _get_pool(self, pk: str) -> DoughPool:
        return get_object_or_404(self._queryset(), pk=pk)

    def list(self, request: Request) -> Response:
        return Response([_pool_payload(pool) for pool in self._queryset().order_by("name")])

    def retrieve(self, request: Request, pk: str) -> Response:
        return Response(_pool_payload(self._get_pool(pk)))

    def create(self, request: Request) -> Response:
        if not request.tenant.dough_pool_enabled:
            return Response(status=http_status.HTTP_404_NOT_FOUND)
        serializer = DoughPoolSerializer(data=request.data, context={"tenant": request.tenant})
        serializer.is_valid(raise_exception=True)
        pool = save_pool(
            request.tenant,
            request.user,
            request=request,
            **serializer.validated_data,
        )
        return Response(_pool_payload(pool), status=http_status.HTTP_201_CREATED)

    def update(self, request: Request, pk: str) -> Response:
        pool = self._get_pool(pk)
        serializer = DoughPoolSerializer(data=request.data, context={"tenant": request.tenant})
        serializer.is_valid(raise_exception=True)
        pool = save_pool(
            request.tenant,
            request.user,
            pool=pool,
            request=request,
            **serializer.validated_data,
        )
        return Response(_pool_payload(pool))

    def destroy(self, request: Request, pk: str) -> Response:
        delete_pool(request.tenant, request.user, self._get_pool(pk), request=request)
        return Response(status=http_status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])  # type: ignore[untyped-decorator]
    def members(self, request: Request, pk: str) -> Response:
        """Zet de ledenlijst op precies wat er wordt meegestuurd."""
        pool = self._get_pool(pk)
        serializer = DoughPoolMembersSerializer(
            data=request.data, context={"tenant": request.tenant}
        )
        serializer.is_valid(raise_exception=True)
        leden = serializer.validated_data["members"]
        producten = list(
            Product.objects.for_tenant(request.tenant).filter(
                pk__in=[lid["product_id"] for lid in leden]
            )
        )
        grammen = {
            lid["product_id"]: lid["manual_dough_grams"]
            for lid in leden
            if lid.get("manual_dough_grams") is not None
        }
        try:
            set_members(
                request.tenant,
                request.user,
                pool,
                producten,
                manual_grams=grammen,
                request=request,
            )
        except DjangoValidationError as exc:
            return Response({"detail": exc.messages}, status=http_status.HTTP_400_BAD_REQUEST)
        pool.refresh_from_db()
        return Response(_pool_payload(pool))

    @action(detail=True, methods=["post"], url_path="day-kilos")  # type: ignore[untyped-decorator]
    def day_kilos(self, request: Request, pk: str) -> Response:
        """Zet of wis de uitzondering op de kilo's van een losse bakdag."""
        pool = self._get_pool(pk)
        serializer = DoughPoolDayKilosSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            set_day_kilos(
                request.tenant,
                request.user,
                pool,
                serializer.validated_data["date"],
                serializer.validated_data.get("kilos"),
                request=request,
            )
        except DjangoValidationError as exc:
            return Response({"detail": exc.messages}, status=http_status.HTTP_400_BAD_REQUEST)
        return Response(_pool_payload(pool))

    @action(detail=True, methods=["get"], url_path="suggested-members")  # type: ignore[untyped-decorator]
    def suggested_members(self, request: Request, pk: str) -> Response:
        """Producten die volgens de recepten uit deze pot komen; schrijft niets."""
        pool = self._get_pool(pk)
        huidige = set(
            DoughPoolMember.objects.for_tenant(request.tenant)
            .filter(pool=pool)
            .values_list("product_id", flat=True)
        )
        return Response(
            [
                {"product_id": product.pk, "name": product.name, "is_member": product.pk in huidige}
                for product in suggested_members(pool, request.tenant)
            ]
        )
