import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from classroom import (
    add_announcement_text_time,
    build_announcement_attachments,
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
        seen_text_times = {}
        notice = {
            "id": "announcement-a",
            "text": "Routine for tomorrow is uploaded",
            "creationTime": "2026-12-15T08:00:00Z",
        }

        self.assertFalse(is_duplicate_announcement(notice, "course-a", seen_text_times))
        add_announcement_text_time(notice, "course-a", seen_text_times)

        notice_b = {
            **notice,
            "id": "announcement-b",
            "creationTime": "2026-12-15T08:30:00Z",
        }
        self.assertTrue(
            is_duplicate_announcement(
                notice_b,
                "course-b",
                seen_text_times,
            )
        )
        add_announcement_text_time(notice_b, "course-b", seen_text_times)

        self.assertTrue(
            is_duplicate_announcement(
                {
                    **notice,
                    "id": "announcement-c",
                    "creationTime": "2026-12-15T08:45:00Z",
                },
                "course-c",
                seen_text_times,
            )
        )
        self.assertFalse(
            is_duplicate_announcement(
                {
                    "id": "different-notice",
                    "text": "The class will start at 10 AM",
                    "creationTime": "2026-12-15T08:30:00Z",
                },
                "course-b",
                seen_text_times,
            )
        )

    def test_text_posted_one_hour_later_is_not_duplicate(self):
        seen_text_times = {
            get_announcement_text_key("Routine"): [
                (
                    "course-a",
                    "previous-id",
                    datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc),
                )
            ]
        }

        for timestamp in ("2026-12-15T09:00:00Z", "2026-12-15T09:00:01Z"):
            with self.subTest(timestamp=timestamp):
                self.assertFalse(
                    is_duplicate_announcement(
                        {
                            "id": "new-id",
                            "text": "Routine",
                            "creationTime": timestamp,
                        },
                        "course-b",
                        seen_text_times,
                    )
                )

    def test_same_text_in_same_course_is_not_duplicate(self):
        seen_text_times = {
            get_announcement_text_key("Routine"): [
                (
                    "course-a",
                    "previous-id",
                    datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc),
                )
            ]
        }

        self.assertFalse(
            is_duplicate_announcement(
                {
                    "id": "new-id",
                    "text": "Routine",
                    "creationTime": "2026-12-15T08:30:00Z",
                },
                "course-a",
                seen_text_times,
            )
        )

    def test_same_announcement_id_is_not_blocked_as_duplicate(self):
        seen_text_times = {
            get_announcement_text_key("Routine"): [
                (
                    "course-a",
                    "same-id",
                    datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc),
                )
            ]
        }

        self.assertFalse(
            is_duplicate_announcement(
                {
                    "id": "same-id",
                    "text": "Routine",
                    "creationTime": "2026-12-15T08:30:00Z",
                },
                "course-a",
                seen_text_times,
            )
        )


class ClassroomAttachmentTests(unittest.TestCase):
    def test_xlsx_attachment_is_included_for_discord_upload(self):
        class FakeRequest:
            def execute(self):
                return {
                    "name": "routine.xlsx",
                    "mimeType": (
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                }

        class FakeFiles:
            def get(self, **kwargs):
                return FakeRequest()

        class FakeDriveService:
            def files(self):
                return FakeFiles()

        announcement = {
            "materials": [
                {"driveFile": {"driveFile": {"id": "spreadsheet-id"}}}
            ]
        }

        with patch("classroom.download_drive_file", return_value=b"xlsx-data"):
            attachments = build_announcement_attachments(
                FakeDriveService(),
                announcement,
            )

        self.assertEqual(
            attachments,
            [
                (
                    "routine.xlsx",
                    b"xlsx-data",
                    "application/vnd.openxmlformats-officedocument."
                    "spreadsheetml.sheet",
                )
            ],
        )


if __name__ == "__main__":
    unittest.main()
