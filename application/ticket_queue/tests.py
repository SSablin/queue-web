import io
import stat
import tempfile
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections, connections
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from core.models import StudyGroup
from ticket_queue.models import (
    Course,
    Enrollment,
    Lab,
    Notification,
    QueueEntry,
    StatusChange,
    Submission,
)
from ticket_queue.services import (
    create_submission,
    mark_no_show,
    restore_no_show,
    undo_latest_status_change,
    update_submission_status,
)
from ticket_queue.validators import validate_and_hash_archive


User = get_user_model()
TEST_PASSWORD = "QueueTest-Password-8921!"


def build_zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return buffer.getvalue()


def archive_upload(entries, name="submission.zip", content_type="application/zip"):
    return SimpleUploadedFile(
        name,
        build_zip(entries),
        content_type=content_type,
    )


class ArchiveValidationTests(SimpleTestCase):
    def test_hash_ignores_zip_entry_order(self):
        first = archive_upload([("src/a.py", b"a=1"), ("README", b"work")])
        second = archive_upload([("README", b"work"), ("src/a.py", b"a=1")])

        self.assertEqual(
            validate_and_hash_archive(first),
            validate_and_hash_archive(second),
        )

    def test_rejects_traversal_and_symlink_entries(self):
        traversal = archive_upload([("../outside.txt", b"no")])
        self.assertRaises(ValidationError, validate_and_hash_archive, traversal)

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            link = zipfile.ZipInfo("link")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(link, "target")
        symlink = SimpleUploadedFile(
            "submission.zip",
            buffer.getvalue(),
            content_type="application/zip",
        )
        self.assertRaises(ValidationError, validate_and_hash_archive, symlink)

    def test_rejects_expansion_over_limit_and_wrong_mime(self):
        archive = archive_upload([("large.txt", b"x" * 11)])
        with mock.patch("ticket_queue.validators.MAX_EXPANDED_BYTES", 10):
            self.assertRaises(ValidationError, validate_and_hash_archive, archive)

        wrong_mime = archive_upload(
            [("main.py", b"print('hello')")],
            content_type="text/plain",
        )
        self.assertRaises(ValidationError, validate_and_hash_archive, wrong_mime)


class QueueTestCase(TestCase):
    def setUp(self):
        super().setUp()
        self.temp_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_media.cleanup)
        media_override = override_settings(MEDIA_ROOT=self.temp_media.name)
        media_override.enable()
        self.addCleanup(media_override.disable)

        self.group = StudyGroup.objects.create(name="IU7-41B", course_year=2)
        self.owner = User.objects.create_user(
            username="owner",
            password=TEST_PASSWORD,
            group=self.group,
        )
        self.reviewer = User.objects.create_user(
            username="reviewer",
            password=TEST_PASSWORD,
            group=self.group,
        )
        self.other = User.objects.create_user(
            username="other",
            password=TEST_PASSWORD,
            group=self.group,
        )
        self.course = Course.objects.create(title="Programming")
        self.lab_one = Lab.objects.create(
            course=self.course,
            number=1,
            title="Basics",
        )
        self.lab_two = Lab.objects.create(
            course=self.course,
            number=2,
            title="Functions",
        )
        for student in (self.owner, self.reviewer, self.other):
            Enrollment.objects.create(
                student=student,
                course=self.course,
                group=self.group,
            )

    def submit(self, student, lab):
        return create_submission(
            student=student,
            lab_id=lab.pk,
            archive=archive_upload([("main.py", b"print('ok')")]),
            original_filename="submission.zip",
            repo_url="",
            content_hash="a" * 64,
        )

    def test_course_queue_orders_different_labs_by_server_time(self):
        first = self.submit(self.owner, self.lab_one)
        second = self.submit(self.reviewer, self.lab_two)

        entries = list(
            QueueEntry.objects.filter(course=self.course).order_by("entered_at", "pk")
        )
        self.assertEqual(
            [entry.submission_id for entry in entries],
            [first.pk, second.pk],
        )
        self.assertIsNotNone(first.queue_entry.entered_at)

    def test_active_submission_constraint_and_new_attempt(self):
        first = self.submit(self.owner, self.lab_one)
        with self.assertRaises(ValidationError):
            self.submit(self.owner, self.lab_one)

        update_submission_status(
            submission_id=first.pk,
            actor=self.reviewer,
            status=Submission.Status.NEEDS_REWORK,
        )
        second = self.submit(self.owner, self.lab_one)
        self.assertEqual(second.attempt_no, 2)

    def test_undo_cannot_reopen_attempt_when_another_is_active(self):
        first = self.submit(self.owner, self.lab_one)
        update_submission_status(
            submission_id=first.pk,
            actor=self.reviewer,
            status=Submission.Status.NEEDS_REWORK,
        )
        self.submit(self.owner, self.lab_one)

        with self.assertRaises(ValidationError):
            undo_latest_status_change(submission_id=first.pk, actor=self.other)

        first.refresh_from_db()
        self.assertEqual(first.status, Submission.Status.NEEDS_REWORK)

    def test_any_student_can_change_status_and_another_can_undo_it(self):
        submission = self.submit(self.owner, self.lab_one)

        update_submission_status(
            submission_id=submission.pk,
            actor=self.reviewer,
            status=Submission.Status.ACCEPTED,
            comment="Looks good.",
        )
        submission.refresh_from_db()
        submission.queue_entry.refresh_from_db()
        self.assertEqual(submission.status, Submission.Status.ACCEPTED)
        self.assertEqual(submission.queue_entry.status, QueueEntry.Status.CLOSED)
        self.assertEqual(Notification.objects.filter(recipient=self.owner).count(), 1)

        undo_latest_status_change(submission_id=submission.pk, actor=self.other)
        submission.refresh_from_db()
        submission.queue_entry.refresh_from_db()
        self.assertEqual(submission.status, Submission.Status.SUBMITTED)
        self.assertEqual(submission.queue_entry.status, QueueEntry.Status.WAITING)
        self.assertEqual(StatusChange.objects.filter(submission=submission).count(), 2)
        self.assertEqual(Notification.objects.filter(recipient=self.owner).count(), 2)
        with self.assertRaises(ValidationError):
            undo_latest_status_change(submission_id=submission.pk, actor=self.other)

    def test_no_show_restore_keeps_original_position_and_is_owner_only(self):
        first = self.submit(self.owner, self.lab_one)
        second = self.submit(self.reviewer, self.lab_two)
        original_time = first.queue_entry.entered_at

        mark_no_show(queue_entry_id=first.queue_entry.pk, actor=self.other)
        first.queue_entry.refresh_from_db()
        self.assertEqual(first.queue_entry.status, QueueEntry.Status.NO_SHOW)
        self.assertEqual(
            list(
                QueueEntry.objects.filter(
                    course=self.course,
                    status__in=[QueueEntry.Status.WAITING, QueueEntry.Status.IN_REVIEW],
                ).values_list("submission_id", flat=True)
            ),
            [second.pk],
        )
        with self.assertRaises(ValidationError):
            undo_latest_status_change(
                submission_id=first.pk,
                actor=self.other,
            )

        with self.assertRaises(ValidationError):
            restore_no_show(queue_entry_id=first.queue_entry.pk, actor=self.reviewer)
        restore_no_show(queue_entry_id=first.queue_entry.pk, actor=self.owner)

        first.queue_entry.refresh_from_db()
        self.assertEqual(first.queue_entry.status, QueueEntry.Status.WAITING)
        self.assertEqual(first.queue_entry.entered_at, original_time)
        self.assertEqual(
            list(
                QueueEntry.objects.filter(
                    course=self.course,
                    status__in=[QueueEntry.Status.WAITING, QueueEntry.Status.IN_REVIEW],
                )
                .order_by("entered_at", "pk")
                .values_list("submission_id", flat=True)
            ),
            [first.pk, second.pk],
        )

    def test_submission_page_and_private_archive_download(self):
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("submit_submission"),
            {
                "course": self.course.pk,
                "lab": self.lab_one.pk,
                "archive": archive_upload([("main.py", b"print('ok')")]),
                "repo_url": "",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        submission = Submission.objects.get(student=self.owner)
        self.assertEqual(submission.attempt_no, 1)

        self.client.logout()
        response = self.client.get(
            reverse("download_submission", args=[submission.pk])
        )
        self.assertEqual(response.status_code, 302)

        self.client.force_login(self.reviewer)
        response = self.client.get(
            reverse("download_submission", args=[submission.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response["Content-Disposition"])

    def test_status_workflow_renders_closed_history_and_readable_notifications(self):
        submission = self.submit(self.owner, self.lab_one)
        self.client.force_login(self.reviewer)

        response = self.client.post(
            reverse("change_submission_status", args=[submission.pk]),
            {"status": Submission.Status.ACCEPTED, "comment": "Reviewed."},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Closed submissions")
        notification = Notification.objects.get(recipient=self.owner)

        self.client.force_login(self.owner)
        response = self.client.get(reverse("notifications"))
        self.assertContains(response, "changed to Accepted")
        response = self.client.post(
            reverse("mark_notification_read", args=[notification.pk])
        )
        self.assertEqual(response.status_code, 302)
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)

    def test_owner_can_restore_no_show_from_queue_page(self):
        submission = self.submit(self.owner, self.lab_one)
        mark_no_show(
            queue_entry_id=submission.queue_entry.pk,
            actor=self.other,
        )
        self.client.force_login(self.owner)

        response = self.client.get(reverse("queue"))
        self.assertContains(response, "Your entries marked")
        self.assertContains(response, "Restore to place")
        response = self.client.post(
            reverse("restore_queue_entry", args=[submission.queue_entry.pk]),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        submission.queue_entry.refresh_from_db()
        self.assertEqual(submission.queue_entry.status, QueueEntry.Status.WAITING)

    def test_any_authenticated_user_can_view_the_course_queue(self):
        outsider = User.objects.create_user(
            username="outsider",
            password=TEST_PASSWORD,
        )
        self.client.force_login(outsider)

        response = self.client.get(reverse("queue"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.course.title)


class ConcurrentSubmissionTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.temp_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_media.cleanup)
        media_override = override_settings(MEDIA_ROOT=self.temp_media.name)
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.group = StudyGroup.objects.create(name="IU7-41B", course_year=2)
        self.student = User.objects.create_user(
            username="concurrent",
            password=TEST_PASSWORD,
            group=self.group,
        )
        self.course = Course.objects.create(title="Concurrency")
        self.lab = Lab.objects.create(
            course=self.course,
            number=1,
            title="Concurrent lab",
        )
        Enrollment.objects.create(
            student=self.student,
            course=self.course,
            group=self.group,
        )

    def test_simultaneous_submission_attempts_create_only_one_active_entry(self):
        barrier = threading.Barrier(2)

        def submit_once():
            close_old_connections()
            barrier.wait(timeout=10)
            try:
                create_submission(
                    student=User.objects.get(pk=self.student.pk),
                    lab_id=self.lab.pk,
                    archive=archive_upload([("main.py", b"print('ok')")]),
                    original_filename="submission.zip",
                    repo_url="",
                    content_hash="b" * 64,
                )
                return "created"
            except ValidationError:
                return "already-active"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: submit_once(), range(2)))

        self.assertCountEqual(results, ["created", "already-active"])
        self.assertEqual(
            Submission.objects.filter(
                student=self.student,
                lab=self.lab,
                status__in=[
                    Submission.Status.SUBMITTED,
                    Submission.Status.IN_REVIEW,
                ],
            ).count(),
            1,
        )
