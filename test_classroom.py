import unittest

from classroom import (
    get_announcement_text_key,
    is_duplicate_announcement,
)


class ClassroomAnnouncementDeduplicationTests(unittest.TestCase):
    def test_text_key_ignores_case_and_whitespace_differences(self):
        self.assertEqual(
            get_announcement_text_key(" Tomorrow's routine \n is uploaded "),
            get_announcement_text_key("tomorrow's   routine is uploaded"),
        )

    def test_duplicate_announcement_matches_seen_text(self):
        seen_text_keys = {
            get_announcement_text_key("Routine for tomorrow is uploaded")
        }

        self.assertTrue(
            is_duplicate_announcement(
                {"text": "Routine for tomorrow is uploaded"},
                seen_text_keys,
            )
        )
        self.assertFalse(
            is_duplicate_announcement(
                {"text": "The class will start at 10 AM"},
                seen_text_keys,
            )
        )


if __name__ == "__main__":
    unittest.main()
