import io
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except Exception:
    ZoneInfo = None

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from googleapiclient.errors import HttpError
import requests
from local_env import load_local_env
from scraper import render_pdf_page_images


load_local_env(Path(__file__).parent / ".env")


SCOPES = [
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.rosters.readonly",
    "https://www.googleapis.com/auth/classroom.announcements.readonly",
    "https://www.googleapis.com/auth/classroom.student-submissions.me.readonly",
    "https://www.googleapis.com/auth/classroom.courseworkmaterials.readonly",
    "https://www.googleapis.com/auth/drive.readonly"
]

BASE_DIR = Path(__file__).parent

TOKEN_FILE = BASE_DIR / "token.json"
STATE_FILE = BASE_DIR / "classroom_seen.json"
STATE_METADATA_KEY = "__classroom_state__"
FOOTER_ICON_FILE = BASE_DIR / "adv2.png"

DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")
CLASSROOM_WEBHOOK_URL = os.environ.get("CLASSROOM_WEBHOOK_URL", "")
CLASSROOM_LOGO_URL = os.environ.get(
    "CLASSROOM_LOGO_URL",
    "https://ssl.gstatic.com/classroom/ic_product_classroom_32.png"
)
TEST_CLASSROOM_ANNOUNCEMENT_ID = os.environ.get(
    "TEST_CLASSROOM_ANNOUNCEMENT_ID",
    ""
).strip()
TEST_CLASSROOM_LATEST = os.environ.get(
    "TEST_CLASSROOM_LATEST",
    ""
).strip().lower() in {"1", "true", "yes", "on"}
CLASSROOM_COURSE_FILTER = os.environ.get(
    "CLASSROOM_COURSE_FILTER",
    ""
).strip()  

DUPLICATE_TEXT_WINDOW = timedelta(hours=1)
SPREADSHEET_MIME_TYPES = {
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
    "application/vnd.ms-excel.sheet.macroEnabled.12",
}


def get_credentials():
    creds = None

    if TOKEN_FILE.exists():
        try:
            token_data = json.loads(TOKEN_FILE.read_text())
            token_scopes = set(token_data.get("scopes", []))
        except Exception:
            token_scopes = set()

        if token_scopes.issuperset(SCOPES):
            creds = Credentials.from_authorized_user_file(
                TOKEN_FILE,
                SCOPES
            )

    has_required_scopes = creds and creds.has_scopes(SCOPES)

    if not creds or not creds.valid or not has_required_scopes:

        if creds and creds.expired and creds.refresh_token and has_required_scopes:
            creds.refresh(Request())

        else:
            if os.environ.get("CI", "").strip().lower() in {"1", "true", "yes", "on"}:
                raise RuntimeError(
                    "Google Classroom authorization is missing or does not include "
                    "all required scopes. Reauthorize locally and update the "
                    "GOOGLE_TOKEN_JSON GitHub Actions secret."
                )

            flow = InstalledAppFlow.from_client_secrets_file(
                BASE_DIR / "credentials.json",
                SCOPES
            )

            creds = flow.run_local_server(port=0)

        TOKEN_FILE.write_text(creds.to_json())

    return creds


def load_seen():
    if STATE_FILE.exists():
        try:
            stored = json.loads(STATE_FILE.read_text())
            if isinstance(stored, list):
                return {announcement_id: "" for announcement_id in stored}
            if isinstance(stored, dict):
                return stored
        except Exception:
            pass

    return {}


def save_seen(seen):
    STATE_FILE.write_text(
        json.dumps(dict(sorted(seen.items())), indent=2)
    )


def get_posted_at():
    if ZoneInfo is not None:
        try:
            nepal_tz = ZoneInfo("Asia/Kathmandu")
            return datetime.now(nepal_tz).strftime("%Y-%m-%d %I:%M %p")
        except Exception:
            pass

    return datetime.now().astimezone().strftime("%Y-%m-%d %I:%M %p")


def get_seen_version(record):
    if isinstance(record, dict):
        return record.get("version", "")

    return record


def get_seen_text(record):
    if isinstance(record, dict):
        return record.get("text", "")

    return ""


def get_item_version(item):
    return item.get("updateTime") or item.get("creationTime", "")


def build_seen_record(course, item):
    return {
        "course_id": course.get("id", ""),
        "item_type": item.get("_item_type", "Announcement"),
        "version": get_item_version(item),
        "created_at": item.get("creationTime") or item.get("updateTime", ""),
        "text": get_announcement_text(item),
    }


def get_announcement_text(announcement):
    return announcement.get(
        "text",
        "New Google Classroom announcement"
    ).strip() or "New Google Classroom announcement"


def get_coursework_text(coursework):
    parts = []
    title = coursework.get("title", "").strip()
    description = coursework.get("description", "").strip()
    if title:
        parts.append(title)
    if description:
        parts.append(description)

    max_points = coursework.get("maxPoints")
    if max_points is not None:
        parts.append(f"Points: {max_points:g}")

    due_date = coursework.get("dueDate", {})
    if due_date:
        year = due_date.get("year", 0)
        month = due_date.get("month", 0)
        day = due_date.get("day", 0)
        due_text = f"Due: {year:04d}-{month:02d}-{day:02d}"

        due_time = coursework.get("dueTime", {})
        if due_time:
            hour = due_time.get("hours", 0)
            minute = due_time.get("minutes", 0)
            due_text += (
                f" {hour % 12 or 12}:{minute:02d} "
                f"{'AM' if hour < 12 else 'PM'}"
            )
        parts.append(due_text)

    return "\n\n".join(parts) or "New Google Classroom assignment"


def normalize_classroom_item(item, item_type, course_id):
    normalized_item = dict(item)
    normalized_item["_item_type"] = item_type
    normalized_item["_state_id"] = (
        item["id"]
        if item_type == "Announcement"
        else f"{item_type}:{course_id}:{item['id']}"
    )

    if item_type == "Assignment":
        normalized_item["text"] = get_coursework_text(item)
    elif item_type == "Course Material":
        title = item.get("title", "").strip()
        description = item.get("description", "").strip()
        normalized_item["text"] = "\n\n".join(
            text for text in (title, description) if text
        ) or "New Google Classroom course material"
    else:
        normalized_item["text"] = get_announcement_text(item)

    return normalized_item


def get_announcement_text_key(text):
    return " ".join(text.split()).casefold()


def parse_classroom_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return None

    try:
        timestamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None

    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)

    return timestamp.astimezone(timezone.utc)


def get_announcement_created_at(announcement):
    return parse_classroom_timestamp(
        announcement.get("creationTime") or announcement.get("updateTime", "")
    )


def get_seen_created_at(record):
    if isinstance(record, dict):
        value = record.get("created_at") or record.get("version", "")
    else:
        value = record

    return parse_classroom_timestamp(value)


def is_duplicate_announcement(announcement, course_id, seen_text_times):
    announcement_time = get_announcement_created_at(announcement)
    if announcement_time is None:
        print(
            "Cannot time-check duplicate Classroom announcement "
            f"{announcement.get('id', 'unknown')}: missing or invalid timestamp."
        )
        return False

    text_key = get_announcement_text_key(get_announcement_text(announcement))
    announcement_id = announcement.get("id", "")
    existing_notices = seen_text_times.get(text_key, [])
    return any(
        seen_course_id != course_id
        and seen_id != announcement_id
        and abs(announcement_time - seen_time) < DUPLICATE_TEXT_WINDOW
        for seen_course_id, seen_id, seen_time in existing_notices
    )


def add_announcement_text_time(announcement, course_id, seen_text_times):
    announcement_time = get_announcement_created_at(announcement)
    if announcement_time is None:
        return

    text_key = get_announcement_text_key(get_announcement_text(announcement))
    seen_text_times.setdefault(text_key, []).append(
        (course_id, announcement.get("id", ""), announcement_time)
    )


def limit_embed_text(text, limit):
    if len(text) <= limit:
        return text

    return f"{text[:limit - 16].rstrip()}\n...[truncated]"


def get_log_timestamp() -> str:
    return get_posted_at()


def get_announcement_preview(announcement):
    materials = announcement.get("materials", []) or []

    image_url = ""

    for material in materials:
        drive_file = material.get("driveFile", {}).get("driveFile", {})
        thumbnail_url = drive_file.get("thumbnailUrl", "").strip()

        if not image_url and thumbnail_url:
            image_url = thumbnail_url

    return image_url


def get_course_members(service, course_id):
    members = {}

    for collection in (service.courses().teachers(), service.courses().students()):
        request = collection.list(courseId=course_id, pageSize=100)

        while request:
            response = request.execute()
            for member in response.get("teachers", []) + response.get("students", []):
                user_id = member.get("userId", "")
                full_name = (
                    member.get("profile", {})
                    .get("name", {})
                    .get("fullName", "")
                    .strip()
                )
                if user_id and full_name:
                    members[user_id] = full_name

            request = collection.list_next(request, response)

    return members


def resolve_creator_name(creator_user_id, course_members):
    if not creator_user_id:
        return "Classroom user"

    return course_members.get(creator_user_id, "Classroom user")


def should_ping_everyone(course_name):
    normalized_name = " ".join(course_name.split()).casefold()
    normalized_name = normalized_name.replace(" / ", "/").replace("/ ", "/").replace(" /", "/")
    return "bct/bei 2082 department notice board" in normalized_name


def should_monitor_course(course_name):
    if not CLASSROOM_COURSE_FILTER:
        return True
    
    normalized_course = " ".join(course_name.split()).casefold()
    filter_names = [
        " ".join(name.split()).casefold() 
        for name in CLASSROOM_COURSE_FILTER.split(",")
    ]
    return normalized_course in filter_names


def download_drive_file(drive_service, file_id):
    buffer = io.BytesIO()
    request = drive_service.files().get_media(fileId=file_id)
    downloader = MediaIoBaseDownload(buffer, request)

    done = False
    while not done:
        _, done = downloader.next_chunk()

    return buffer.getvalue()


def build_announcement_attachments(drive_service, announcement):
    attachments = []
    materials = announcement.get("materials", []) or []

    for material in materials:
        drive_file = material.get("driveFile", {}).get("driveFile", {})
        file_id = drive_file.get("id", "")

        if not file_id:
            continue

        try:
            file_info = drive_service.files().get(
                fileId=file_id,
                fields="id,name,mimeType"
            ).execute()
        except HttpError as exc:
            print(
                "Could not read Classroom attachment from Google Drive. "
                "Enable the Drive API for this Google Cloud project to post attachments."
            )
            print(f"Drive API error: {exc}")
            continue

        mime_type = file_info.get("mimeType", "")
        file_name = file_info.get("name", "attachment")

        try:
            file_bytes = download_drive_file(drive_service, file_id)
        except Exception as exc:
            print(f"Failed to download Classroom attachment {file_name}: {exc}")
            continue

        if mime_type == "application/pdf":
            for page_bytes, page_name in render_pdf_page_images(file_bytes):
                attachments.append((page_name, page_bytes, "image/png"))
        elif mime_type.startswith("image/"):
            extension = Path(file_name).suffix or ".png"
            attachments.append((f"image{extension}", file_bytes, mime_type))
        elif mime_type in SPREADSHEET_MIME_TYPES:
            attachments.append((file_name, file_bytes, mime_type))

    return attachments


def send_embed_message(payload, footer_icon_bytes=None):
    webhook_url = CLASSROOM_WEBHOOK_URL or DISCORD_WEBHOOK_URL

    if footer_icon_bytes is None:
        return requests.post(
            webhook_url,
            json=payload,
            timeout=15
        )

    files = {
        "files[0]": ("adv2.png", footer_icon_bytes, "image/png")
    }

    return requests.post(
        webhook_url,
        data={"payload_json": json.dumps(payload)},
        files=files,
        timeout=30
    )


def send_attachment_message(attachments):
    webhook_url = CLASSROOM_WEBHOOK_URL or DISCORD_WEBHOOK_URL

    files = {
        f"files[{index}]": (filename, content, mime_type)
        for index, (filename, content, mime_type) in enumerate(attachments)
    }

    return requests.post(
        webhook_url,
        data={"payload_json": json.dumps({})},
        files=files,
        timeout=30
    )


def send_attachment_messages(attachments):
    for start in range(0, len(attachments), 10):
        response = send_attachment_message(attachments[start:start + 10])
        if response.status_code not in (200, 204):
            return response

    return response


def get_courses(service):
    courses = []

    request = service.courses().list(
        pageSize=100
    )

    while request:
        response = request.execute()

        courses.extend(
            response.get("courses", [])
        )

        request = service.courses().list_next(
            request,
            response
        )

    return courses


def get_announcements(service, course_id):
    announcements = []

    request = service.courses().announcements().list(
        courseId=course_id,
        pageSize=100,
        announcementStates=["PUBLISHED"]
    )

    while request:
        response = request.execute()

        announcements.extend(
            response.get("announcements", [])
        )

        request = service.courses().announcements().list_next(
            request,
            response
        )

    return announcements


def get_coursework(service, course_id):
    coursework_items = []

    request = service.courses().courseWork().list(
        courseId=course_id,
        pageSize=100,
        courseWorkStates=["PUBLISHED"]
    )

    while request:
        response = request.execute()
        coursework_items.extend(response.get("courseWork", []))
        request = service.courses().courseWork().list_next(request, response)

    return coursework_items


def get_coursework_materials(service, course_id):
    materials = []

    request = service.courses().courseWorkMaterials().list(
        courseId=course_id,
        pageSize=100,
        courseWorkMaterialStates=["PUBLISHED"]
    )

    while request:
        response = request.execute()
        materials.extend(response.get("courseWorkMaterial", []))
        request = service.courses().courseWorkMaterials().list_next(request, response)

    return materials


def send_to_discord(course, announcement, course_members, drive_service):

    webhook_url = CLASSROOM_WEBHOOK_URL or DISCORD_WEBHOOK_URL

    if not webhook_url:
        print("CLASSROOM_WEBHOOK_URL is not configured.")
        return False

    link = announcement.get(
        "alternateLink",
        ""
    )

    posted_at = get_posted_at()
    announcement_text = get_announcement_text(announcement)
    previous_text = announcement.get("_previous_text", "").strip()
    creator_name = resolve_creator_name(
        announcement.get("creatorUserId", ""),
        course_members
    )
    item_type = announcement.get("_item_type", "Announcement")
    item_title = course.get("name", "Google Classroom")
    if item_type != "Announcement":
        item_title = f"{item_title} • {item_type}"
    if previous_text:
        update_label = "EDITED NOTICE" if item_type == "Announcement" else "UPDATED"
        item_title = f"{item_title} [{update_label}]"
    item_label = "Notice" if item_type == "Announcement" else item_type
    ping_everyone = should_ping_everyone(course.get("name", ""))
    attachments = build_announcement_attachments(drive_service, announcement)
    footer_icon_bytes = FOOTER_ICON_FILE.read_bytes() if FOOTER_ICON_FILE.exists() else None

    payload = {
        "embeds": [
            {
                "author": {
                    "name": "Google Classroom",
                    "icon_url": CLASSROOM_LOGO_URL,
                },
                "title": item_title,
                "url": link,
                "description": (
                    f"📢 **Previous message:**\n"
                    f"{limit_embed_text(previous_text, 1800)}\n\n"
                    f"**Edited message:**\n"
                    f"{limit_embed_text(announcement_text, 1800)}"
                    if previous_text
                    else f"📢 {announcement_text[:3800]}"
                ),
                "fields": [
                    {
                        "name": "👤 Posted by",
                        "value": creator_name,
                        "inline": True
                    },
                    {
                        "name": "🔗 Link",
                        "value": link or "Unavailable",
                        "inline": False
                    }
                ],
                "color": 0x5865F2,
                "footer": {
                    "text": (
                        f"• Google Classroom • Course: {course.get('name', 'Google Classroom')} "
                        f"• {item_label}: {announcement['id']} • Posted on • {posted_at}"
                    ),
                    "icon_url": "attachment://adv2.png" if footer_icon_bytes else CLASSROOM_LOGO_URL
                }
            }
        ]
    }

    if ping_everyone:
        payload["content"] = "@everyone"
        payload["allowed_mentions"] = {"parse": ["everyone"]}

    response = send_embed_message(payload, footer_icon_bytes)

    if response.status_code in (200, 204) and attachments:
        response = send_attachment_messages(attachments)

    if response.status_code not in (200, 204):
        print(
            f"Discord error {response.status_code}: "
            f"{response.text}"
        )
        return False

    print(
        f"New record found and sent time: {get_log_timestamp()} | "
        f"Classroom {item_type.lower()} {announcement['id']} from {course.get('name')}"
    )
    return True


def check_classroom():

    credentials = get_credentials()

    service = build(
        "classroom",
        "v1",
        credentials=credentials
    )
    drive_service = build(
        "drive",
        "v3",
        credentials=credentials
    )

    seen = load_seen()

    courses = get_courses(service)

    if not courses:
        print("No Google Classroom courses found.")
        return

    print(
        f"Found {len(courses)} Classroom course(s)."
    )
    
    for course in courses:
        print(f"  - {course.get('name', 'Unknown Course')}")

    all_items = []

    for course in courses:

        course_id = course["id"]
        course_name = course.get("name", "")

        if not should_monitor_course(course_name):
            print(
                f"Skipping: {course_name} (not in filter)"
            )
            continue

        course_members = get_course_members(service, course_id)

        print(
            f"Checking: {course_name}"
        )

        item_groups = (
            ("Announcement", get_announcements(service, course_id)),
            ("Assignment", get_coursework(service, course_id)),
            ("Course Material", get_coursework_materials(service, course_id)),
        )
        for item_type, items in item_groups:
            for item in items:
                normalized_item = normalize_classroom_item(
                    item,
                    item_type,
                    course_id
                )
                all_items.append((course, normalized_item, course_members))

    if TEST_CLASSROOM_LATEST:
        if not all_items:
            print("No Classroom posts were found to test.")
            return

        course, item, course_members = all_items[0]

        print(
            f"Test mode: sending latest Classroom {item['_item_type'].lower()} "
            f"{item['id']} from {course.get('name')}"
        )

        send_to_discord(course, item, course_members, drive_service)

        return

    if TEST_CLASSROOM_ANNOUNCEMENT_ID:
        test_target = next(
            (
                (course, item, course_members)
                for course, item, course_members in all_items
                if item["id"] == TEST_CLASSROOM_ANNOUNCEMENT_ID
            ),
            None
        )

        if not test_target:
            print(
                f"TEST_CLASSROOM_ANNOUNCEMENT_ID={TEST_CLASSROOM_ANNOUNCEMENT_ID} was not found."
            )
            return

        course, announcement, course_members = test_target

        print(
            f"Test mode: sending Classroom {announcement['_item_type'].lower()} "
            f"{announcement['id']} from {course.get('name')}"
        )

        send_to_discord(course, announcement, course_members, drive_service)

        return

    if not seen:

        seen = {
            item["_state_id"]: build_seen_record(course, item)
            for course, item, _ in all_items
        }
        seen[STATE_METADATA_KEY] = {
            "coursework_materials_initialized": True
        }

        save_seen(seen)

        print(
            f"No new record found time: {get_log_timestamp()} | "
            f"first Classroom run baseline recorded {len(all_items)} posts."
        )

        return

    metadata = seen.get(STATE_METADATA_KEY, {})
    if not isinstance(metadata, dict):
        metadata = {}

    for course, item, _ in all_items:
        state_id = item["_state_id"]
        if state_id not in seen:
            continue

        record = seen[state_id]
        if not isinstance(record, dict):
            record = {
                "version": get_seen_version(record),
                "text": get_seen_text(record),
            }
            seen[state_id] = record

        record.setdefault("course_id", course.get("id", ""))
        record.setdefault("item_type", item.get("_item_type", "Announcement"))
        record.setdefault(
            "created_at",
            item.get("creationTime") or item.get("updateTime", ""),
        )
        if not record.get("text"):
            record["text"] = get_announcement_text(item)
        if not record.get("version"):
            record["version"] = get_item_version(item)

    baseline_item_ids = set()
    if not metadata.get("coursework_materials_initialized"):
        for course, item, _ in all_items:
            if item["_item_type"] == "Announcement":
                continue

            state_id = item["_state_id"]
            if state_id not in seen:
                seen[state_id] = build_seen_record(course, item)
                baseline_item_ids.add(state_id)

        metadata["coursework_materials_initialized"] = True
    seen[STATE_METADATA_KEY] = metadata

    new_count = 0
    seen_text_times = {}
    for state_id, record in seen.items():
        announcement_text = get_seen_text(record)
        announcement_time = get_seen_created_at(record)
        course_id = record.get("course_id", "") if isinstance(record, dict) else ""
        if (
            announcement_text.strip()
            and announcement_time is not None
            and course_id
        ):
            text_key = get_announcement_text_key(announcement_text)
            seen_text_times.setdefault(text_key, []).append(
                (course_id, state_id, announcement_time)
            )

    for course, item, course_members in all_items:

        state_id = item["_state_id"]
        if state_id in baseline_item_ids:
            continue

        announcement_id = item["id"]
        announcement_version = get_item_version(item)

        previous_record = seen.get(state_id)
        previous_version = get_seen_version(previous_record)
        previous_text = get_seen_text(previous_record)

        if state_id in seen and announcement_version <= previous_version:
            continue

        course_id = course.get("id", "")
        if is_duplicate_announcement(item, course_id, seen_text_times):
            seen[state_id] = build_seen_record(course, item)
            add_announcement_text_time(item, course_id, seen_text_times)
            print(
                f"Skipping duplicate Classroom {item['_item_type'].lower()}: "
                f"{course.get('name')}"
            )
            continue

        event_type = "UPDATED" if state_id in seen else "NEW"
        print(
            f"{event_type} Classroom {item['_item_type'].lower()}: "
            f"{course.get('name')}"
        )

        item["_previous_text"] = previous_text
        if send_to_discord(course, item, course_members, drive_service):
            add_announcement_text_time(item, course_id, seen_text_times)
            seen[state_id] = build_seen_record(course, item)
            new_count += 1
        else:
            print(
                f"Keeping Classroom {item['_item_type'].lower()} "
                f"{announcement_id} pending "
                "because Discord did not accept it."
            )

    save_seen(seen)

    if new_count == 0:
        print(
            f"No new record found time: {get_log_timestamp()} | "
            f"0 new Classroom post(s)."
        )
    else:
        print(
            f"New record found and sent time: {get_log_timestamp()} | "
            f"{new_count} new Classroom post(s)."
        )


if __name__ == "__main__":
    check_classroom()