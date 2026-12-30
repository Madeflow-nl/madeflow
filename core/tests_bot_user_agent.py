"""is_script_of_crawler: scripts, crawlers en mail-scanners, geen gewone browsers."""

from __future__ import annotations

from django.test import SimpleTestCase

from core.bot_user_agent import is_script_of_crawler

SAFARI = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)


class BotUserAgentTests(SimpleTestCase):
    def test_browser_is_geen_bot(self) -> None:
        self.assertFalse(is_script_of_crawler(SAFARI))
        self.assertFalse(is_script_of_crawler("Mozilla/5.0 (Linux; Android 12; CUBOT X30)"))

    def test_scripts_crawlers_en_leeg_zijn_bot(self) -> None:
        for ua in ("", "curl/8.0", "python-requests/2.31", "Googlebot/2.1", "Proofpoint URL"):
            with self.subTest(ua=ua):
                self.assertTrue(is_script_of_crawler(ua))
