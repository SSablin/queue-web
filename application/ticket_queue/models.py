import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


def submission_upload_to(instance, filename):
    return f"submissions/{uuid.uuid4().hex}.zip"


class Course(models.Model):
    title = models.CharField(max_length=200, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["title"]

    def __str__(self):
        return self.title


class Lab(models.Model):
    course = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name="labs",
    )
    number = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=200)
    tz_text = models.TextField(blank=True)
    deadline = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["course", "number"]
        constraints = [
            models.UniqueConstraint(
                fields=["course", "number"],
                name="unique_lab_number_per_course",
            )
        ]

    def __str__(self):
        return f"{self.course}: lab {self.number} — {self.title}"

    @property
    def is_overdue(self):
        return self.deadline is not None and self.deadline < timezone.now()


class Enrollment(models.Model):
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="enrollments",
    )
    course = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name="enrollments",
    )
    group = models.ForeignKey(
        "core.StudyGroup",
        on_delete=models.PROTECT,
        related_name="enrollments",
    )
    enrolled_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["course", "student"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "course"],
                name="unique_student_course_enrollment",
            )
        ]

    def __str__(self):
        return f"{self.student} — {self.course}"


class Submission(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        IN_REVIEW = "in_review", "In review"
        NEEDS_REWORK = "needs_rework", "Needs rework"
        ACCEPTED = "accepted", "Accepted"
        WITHDRAWN = "withdrawn", "Withdrawn"

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="submissions",
    )
    lab = models.ForeignKey(
        Lab,
        on_delete=models.PROTECT,
        related_name="submissions",
    )
    attempt_no = models.PositiveSmallIntegerField()
    archive = models.FileField(upload_to=submission_upload_to, max_length=255)
    original_filename = models.CharField(max_length=255)
    repo_url = models.URLField(blank=True)
    content_hash = models.CharField(max_length=64)
    submitted_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SUBMITTED,
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_submissions",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_comment = models.TextField(blank=True)

    class Meta:
        ordering = ["-submitted_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "lab", "attempt_no"],
                name="unique_submission_attempt",
            ),
            models.UniqueConstraint(
                fields=["student", "lab"],
                condition=Q(status__in=["submitted", "in_review"]),
                name="unique_active_submission_per_lab",
            ),
        ]
        indexes = [
            models.Index(fields=["lab", "status"]),
            models.Index(fields=["student", "submitted_at"]),
        ]

    def __str__(self):
        return f"{self.student} — {self.lab} (attempt {self.attempt_no})"


class QueueEntry(models.Model):
    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting"
        IN_REVIEW = "in_review", "In review"
        NO_SHOW = "no_show", "Did not arrive"
        CLOSED = "closed", "Closed"

    submission = models.OneToOneField(
        Submission,
        on_delete=models.PROTECT,
        related_name="queue_entry",
    )
    course = models.ForeignKey(
        Course,
        on_delete=models.PROTECT,
        related_name="queue_entries",
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="queue_entries",
    )
    lab = models.ForeignKey(
        Lab,
        on_delete=models.PROTECT,
        related_name="queue_entries",
    )
    entered_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.WAITING,
    )
    no_show_previous_status = models.CharField(
        max_length=20,
        choices=[
            (Status.WAITING, "Waiting"),
            (Status.IN_REVIEW, "In review"),
        ],
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ["entered_at", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "lab"],
                condition=Q(status__in=["waiting", "in_review"]),
                name="unique_active_queue_entry_per_lab",
            )
        ]
        indexes = [
            models.Index(fields=["course", "status", "entered_at"]),
        ]

    def clean(self):
        if self.submission_id:
            if self.student_id != self.submission.student_id:
                raise ValidationError("Queue student must match the submission owner.")
            if self.lab_id != self.submission.lab_id:
                raise ValidationError("Queue lab must match the submission lab.")
            if self.course_id != self.submission.lab.course_id:
                raise ValidationError("Queue course must match the submission course.")

    def __str__(self):
        return f"{self.student} — {self.course} — {self.get_status_display()}"


class StatusChange(models.Model):
    submission = models.ForeignKey(
        Submission,
        on_delete=models.PROTECT,
        related_name="status_changes",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submission_status_changes",
    )
    previous_submission_status = models.CharField(max_length=20)
    new_submission_status = models.CharField(max_length=20)
    previous_queue_status = models.CharField(max_length=20)
    new_queue_status = models.CharField(max_length=20)
    previous_no_show_return_status = models.CharField(
        max_length=20,
        null=True,
        blank=True,
    )
    new_no_show_return_status = models.CharField(
        max_length=20,
        null=True,
        blank=True,
    )
    comment = models.CharField(max_length=1000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    reverses = models.OneToOneField(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reversed_by",
    )

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["submission", "created_at"]),
        ]

    def __str__(self):
        return (
            f"{self.submission_id}: {self.previous_submission_status} "
            f"-> {self.new_submission_status}"
        )


class Notification(models.Model):
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="queue_notifications",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sent_queue_notifications",
    )
    submission = models.ForeignKey(
        Submission,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    status_change = models.ForeignKey(
        StatusChange,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notifications",
    )
    message = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["recipient", "read_at", "created_at"]),
        ]

    def __str__(self):
        return self.message
