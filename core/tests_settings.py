from __future__ import annotations

from django.conf import settings
from django.test import TestCase


class MediaUrlTest(TestCase):
    def test_media_url_starts_with_slash(self) -> None:
        self.assertTrue(
            settings.MEDIA_URL.startswith("/"),
            f"MEDIA_URL must start with '/' but is '{settings.MEDIA_URL}'",
        )
