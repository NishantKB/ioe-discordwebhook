import unittest
from unittest.mock import Mock, patch

import scraper


class DiscordNotificationTests(unittest.TestCase):
    def notify(self, title):
        response = Mock(status_code=204)
        with patch("scraper.DISCORD_WEBHOOK_URL", "https://example.com/webhook"), patch(
            "scraper.fetch_notice_ck_table_assets",
            return_value=("", ""),
        ), patch("scraper.requests.post", return_value=response) as post:
            scraper.notify_discord(
                {
                    "id": "123",
                    "title": title,
                    "url": "https://example.com/notice/123",
                }
            )

        return post.call_args.kwargs["json"]

    def test_info_result_notice_mentions_everyone(self):
        titles = (
            "Result BE/BAR: ARCH, CIVL, COMP, INFO, MECH I/II 2083 Bhadra",
            "Result BE/BAR: INFO I Year I Part 2082 Chaitra (New Course)",
        )

        for title in titles:
            with self.subTest(title=title):
                payload = self.notify(title)
                self.assertEqual(payload["content"], "@everyone")
                self.assertEqual(
                    payload["allowed_mentions"],
                    {"parse": ["everyone"]},
                )

    def test_other_result_notice_does_not_mention_everyone(self):
        payload = self.notify("Result of I Year I Part New Course")

        self.assertNotIn("content", payload)
        self.assertNotIn("allowed_mentions", payload)


if __name__ == "__main__":
    unittest.main()
