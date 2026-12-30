"""Laat de kassasessie meelopen met het gebruik. Zie ``kassa/services/sessie.py``."""

from __future__ import annotations

from collections.abc import Callable

from django.http import HttpRequest, HttpResponse

from kassa.services.sessie import ververs_kassa_sessie


class KassaSessieMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        ververs_kassa_sessie(request)
        return self.get_response(request)
