import json
import unittest
from datetime import datetime, timezone
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from classroom import (
    add_announcement_text_time,
    build_announcement_attachments,
    get_coursework,
    get_coursework_materials,
    get_credentials,
    get_announcement_text_key,
    is_duplicate_announcement,
    normalize_classroom_item,
)


class ClassroomCredentialsTests(unittest.TestCase):
    def test_accepts_google_granted_student_coursework_scope(self):
        granted_scopes = [
            "https://www.googleapis.com/auth/classroom.courses.readonly",
            "https://www.googleapis.com/auth/classroom.rosters.readonly",
            "https://www.googleapis.com/auth/classroom.announcements.readonly",
            "https://www.googleapis.com/auth/classroom.student-submissions.me.readonly",
            "https://www.googleapis.com/auth/classroom.courseworkmaterials.readonly",
            "https://www.googleapis.com/auth/drive.readonly",
        ]

        with TemporaryDirectory() as temporary_directory:
            token_file = Path(temporary_directory) / "token.json"
            token_file.write_text(
                json.dumps({"scopes": granted_scopes}),
                encoding="utf-8",
            )
            credentials = Mock(valid=True)
            credentials.has_scopes.return_value = True

            with patch("classroom.TOKEN_FILE", token_file), patch.dict(
                os.environ,
                {"CI": "true"},
            ), patch(
                "classroom.Credentials.from_authorized_user_file",
                return_value=credentials,
            ) as load_credentials, patch(
                "classroom.InstalledAppFlow.from_client_secrets_file"
            ) as start_oauth:
                self.assertIs(get_credentials(), credentials)

            load_credentials.assert_called_once()
            start_oauth.assert_not_called()

    def test_ci_requires_a_pre_authorized_token(self):
        with TemporaryDirectory() as temporary_directory:
            token_file = Path(temporary_directory) / "token.json"
            with patch("classroom.TOKEN_FILE", token_file), patch.dict(
                os.environ,
                {"CI": "true"},
            ), patch(
                "classroom.InstalledAppFlow.from_client_secrets_file"
            ) as start_oauth:
                with self.assertRaisesRegex(
                    RuntimeError,
                    "update the GOOGLE_TOKEN_JSON GitHub Actions secret",
                ):
                    get_credentials()

            start_oauth.assert_not_called()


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


class ClassroomPostTypeTests(unittest.TestCase):
    def test_assignment_text_includes_title_instructions_points_and_due_time(self):
        item = normalize_classroom_item(
            {
                "id": "assignment-id",
                "title": "Assignment II",
                "description": "Use formal, polite language.",
                "maxPoints": 10,
                "dueDate": {"year": 2026, "month": 12, "day": 13},
                "dueTime": {"hours": 14, "minutes": 0},
            },
            "Assignment",
            "course-id",
        )

        self.assertIn("Assignment II", item["text"])
        self.assertIn("Use formal, polite language.", item["text"])
        self.assertIn("Points: 10", item["text"])
        self.assertIn("Due: 2026-12-13 2:00 PM", item["text"])
        self.assertEqual(item["_state_id"], "Assignment:course-id:assignment-id")

    def test_fetches_published_coursework_and_course_materials(self):
        class FakeRequest:
            def __init__(self, response):
                self.response = response

            def execute(self):
                return self.response

        class FakeCollection:
            def __init__(self, response_key, item):
                self.response_key = response_key
                self.item = item
                self.list_args = None

            def list(self, **kwargs):
                self.list_args = kwargs
                return FakeRequest({self.response_key: [self.item]})

            def list_next(self, request, response):
                return None

        class FakeCourses:
            def __init__(self):
                self.coursework = FakeCollection(
                    "courseWork",
                    {"id": "assignment-id"},
                )
                self.materials = FakeCollection(
                    "courseWorkMaterial",
                    {"id": "material-id"},
                )

            def courseWork(self):
                return self.coursework

            def courseWorkMaterials(self):
                return self.materials

        class FakeService:
            def __init__(self):
                self.course_list = FakeCourses()

            def courses(self):
                return self.course_list

        service = FakeService()

        self.assertEqual(
            get_coursework(service, "course-id"),
            [{"id": "assignment-id"}],
        )
        self.assertEqual(
            get_coursework_materials(service, "course-id"),
            [{"id": "material-id"}],
        )
        self.assertEqual(
            service.course_list.coursework.list_args["courseWorkStates"],
            ["PUBLISHED"],
        )
        self.assertEqual(
            service.course_list.materials.list_args["courseWorkMaterialStates"],
            ["PUBLISHED"],
        )


if __name__ == "__main__":
    unittest.main()
