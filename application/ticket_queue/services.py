from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from core.services import record_audit_event
from ticket_queue.models import (
    Enrollment,
    Lab,
    Notification,
    QueueEntry,
    StatusChange,
    Submission,
)


ACTIVE_SUBMISSION_STATUSES = [
    Submission.Status.SUBMITTED,
    Submission.Status.IN_REVIEW,
]
TERMINAL_SUBMISSION_STATUSES = {
    Submission.Status.NEEDS_REWORK,
    Submission.Status.ACCEPTED,
    Submission.Status.WITHDRAWN,
}


@transaction.atomic
def create_submission(
    *,
    student,
    lab_id,
    archive,
    original_filename,
    repo_url,
    content_hash,
):
    try:
        lab = Lab.objects.select_for_update().select_related("course").get(
            pk=lab_id,
            is_active=True,
            course__is_active=True,
        )
    except Lab.DoesNotExist as error:
        raise ValidationError("The selected lab is no longer available.") from error

    if not Enrollment.objects.filter(student=student, course=lab.course).exists():
        raise ValidationError("You are not enrolled in this course.")
    if Submission.objects.filter(
        student=student,
        lab=lab,
        status__in=ACTIVE_SUBMISSION_STATUSES,
    ).exists():
        raise ValidationError("There is already an active submission for this lab.")

    attempt_no = (
        Submission.objects.filter(student=student, lab=lab).aggregate(
            attempt=Max("attempt_no")
        )["attempt"]
        or 0
    ) + 1
    submission = Submission.objects.create(
        student=student,
        lab=lab,
        attempt_no=attempt_no,
        archive=archive,
        original_filename=original_filename[:255],
        repo_url=repo_url,
        content_hash=content_hash,
    )
    QueueEntry.objects.create(
        submission=submission,
        course=lab.course,
        student=student,
        lab=lab,
    )
    record_audit_event(
        actor=student,
        action="submission.created",
        obj=submission,
        payload={
            "lab_id": lab.pk,
            "attempt_no": attempt_no,
            "content_hash": content_hash,
        },
    )
    return submission


def _queue_status_for(submission_status, current_queue_status):
    if submission_status in TERMINAL_SUBMISSION_STATUSES:
        return QueueEntry.Status.CLOSED
    if current_queue_status == QueueEntry.Status.NO_SHOW:
        return QueueEntry.Status.NO_SHOW
    if submission_status == Submission.Status.IN_REVIEW:
        return QueueEntry.Status.IN_REVIEW
    return QueueEntry.Status.WAITING


def _lock_submission_and_queue(submission_id):
    lab_id = Submission.objects.values_list("lab_id", flat=True).get(
        pk=submission_id
    )
    Lab.objects.select_for_update().get(pk=lab_id)
    submission = Submission.objects.select_for_update().get(pk=submission_id)
    queue_entry = QueueEntry.objects.select_for_update().get(
        submission=submission
    )
    return submission, queue_entry


def _ensure_no_other_active_submission(submission):
    if Submission.objects.filter(
        student=submission.student,
        lab=submission.lab,
        status__in=ACTIVE_SUBMISSION_STATUSES,
    ).exclude(pk=submission.pk).exists():
        raise ValidationError("Another active submission already exists for this lab.")


def _apply_change(
    *,
    submission,
    queue_entry,
    actor,
    new_submission_status,
    new_queue_status,
    new_no_show_return_status,
    comment="",
    reverses=None,
    notification_message=None,
):
    previous_submission_status = submission.status
    previous_queue_status = queue_entry.status
    previous_no_show_return_status = queue_entry.no_show_previous_status

    submission.status = new_submission_status
    update_fields = ["status"]
    if previous_submission_status != new_submission_status:
        submission.reviewed_by = actor
        submission.reviewed_at = timezone.now()
        submission.review_comment = comment
        update_fields.extend(["reviewed_by", "reviewed_at", "review_comment"])
    submission.save(update_fields=update_fields)

    queue_entry.status = new_queue_status
    queue_entry.no_show_previous_status = new_no_show_return_status
    queue_entry.save(update_fields=["status", "no_show_previous_status"])

    change = StatusChange.objects.create(
        submission=submission,
        actor=actor,
        previous_submission_status=previous_submission_status,
        new_submission_status=new_submission_status,
        previous_queue_status=previous_queue_status,
        new_queue_status=new_queue_status,
        previous_no_show_return_status=previous_no_show_return_status,
        new_no_show_return_status=new_no_show_return_status,
        comment=comment,
        reverses=reverses,
    )
    record_audit_event(
        actor=actor,
        action="submission.status_changed",
        obj=submission,
        payload={
            "change_id": change.pk,
            "submission_from": previous_submission_status,
            "submission_to": new_submission_status,
            "queue_from": previous_queue_status,
            "queue_to": new_queue_status,
            "reverses": reverses.pk if reverses else None,
        },
    )
    if actor.pk != submission.student_id:
        Notification.objects.create(
            recipient=submission.student,
            actor=actor,
            submission=submission,
            status_change=change,
            message=notification_message or (
                f"Your submission for {submission.lab} changed to "
                f"{submission.get_status_display()}."
            ),
        )
    return change


@transaction.atomic
def update_submission_status(*, submission_id, actor, status, comment=""):
    valid_statuses = {value for value, _ in Submission.Status.choices}
    if status not in valid_statuses:
        raise ValidationError("Choose a valid submission status.")

    submission, queue_entry = _lock_submission_and_queue(submission_id)
    if status == submission.status:
        raise ValidationError("The submission already has this status.")
    if status in ACTIVE_SUBMISSION_STATUSES:
        _ensure_no_other_active_submission(submission)

    queue_status = _queue_status_for(status, queue_entry.status)
    no_show_return_status = queue_entry.no_show_previous_status
    if queue_status != QueueEntry.Status.NO_SHOW:
        no_show_return_status = None

    return _apply_change(
        submission=submission,
        queue_entry=queue_entry,
        actor=actor,
        new_submission_status=status,
        new_queue_status=queue_status,
        new_no_show_return_status=no_show_return_status,
        comment=comment,
    )


@transaction.atomic
def mark_no_show(*, queue_entry_id, actor):
    submission_id = QueueEntry.objects.values_list(
        "submission_id",
        flat=True,
    ).get(pk=queue_entry_id)
    submission, queue_entry = _lock_submission_and_queue(submission_id)
    if queue_entry.status not in {
        QueueEntry.Status.WAITING,
        QueueEntry.Status.IN_REVIEW,
    }:
        raise ValidationError("Only an active queue entry can be marked as not arrived.")

    return _apply_change(
        submission=submission,
        queue_entry=queue_entry,
        actor=actor,
        new_submission_status=submission.status,
        new_queue_status=QueueEntry.Status.NO_SHOW,
        new_no_show_return_status=queue_entry.status,
        comment="Marked as not arrived.",
        notification_message=(
            f"Your submission for {submission.lab} was marked as not arrived."
        ),
    )


@transaction.atomic
def restore_no_show(*, queue_entry_id, actor):
    submission_id = QueueEntry.objects.values_list(
        "submission_id",
        flat=True,
    ).get(pk=queue_entry_id)
    submission, queue_entry = _lock_submission_and_queue(submission_id)
    if queue_entry.student_id != actor.pk:
        raise ValidationError("Only the owner can restore this queue entry.")
    if queue_entry.status != QueueEntry.Status.NO_SHOW:
        raise ValidationError("This queue entry is not marked as not arrived.")
    if submission.status not in ACTIVE_SUBMISSION_STATUSES:
        raise ValidationError("Only an active submission can return to the queue.")

    return_status = (
        queue_entry.no_show_previous_status or QueueEntry.Status.WAITING
    )
    return _apply_change(
        submission=submission,
        queue_entry=queue_entry,
        actor=actor,
        new_submission_status=submission.status,
        new_queue_status=return_status,
        new_no_show_return_status=None,
        comment="Restored by the submission owner.",
        notification_message=(
            f"Your submission for {submission.lab} was restored to the queue."
        ),
    )


@transaction.atomic
def undo_latest_status_change(*, submission_id, actor):
    submission, queue_entry = _lock_submission_and_queue(submission_id)
    latest = (
        StatusChange.objects.select_for_update()
        .filter(submission=submission)
        .order_by("-created_at", "-pk")
        .first()
    )
    if latest is None:
        raise ValidationError("There is no status change to undo.")
    if latest.reverses_id is not None:
        raise ValidationError("The latest status event is already an undo.")
    if latest.previous_submission_status == latest.new_submission_status:
        raise ValidationError("Only the owner can restore a no-show queue entry.")
    if StatusChange.objects.filter(reverses=latest).exists():
        raise ValidationError("The latest status change has already been undone.")
    if (
        submission.status != latest.new_submission_status
        or queue_entry.status != latest.new_queue_status
        or queue_entry.no_show_previous_status
        != latest.new_no_show_return_status
    ):
        raise ValidationError("The submission changed after this history entry.")
    if latest.previous_submission_status in ACTIVE_SUBMISSION_STATUSES:
        _ensure_no_other_active_submission(submission)

    return _apply_change(
        submission=submission,
        queue_entry=queue_entry,
        actor=actor,
        new_submission_status=latest.previous_submission_status,
        new_queue_status=latest.previous_queue_status,
        new_no_show_return_status=latest.previous_no_show_return_status,
        comment=f"Reverted status change #{latest.pk}.",
        reverses=latest,
    )
