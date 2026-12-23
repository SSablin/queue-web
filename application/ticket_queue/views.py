from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.text import get_valid_filename
from django.views.decorators.http import require_POST

from core.services import record_audit_event
from ticket_queue.forms import StatusUpdateForm, SubmissionForm
from ticket_queue.models import (
    Course,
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


def _queue_url(course_id=None):
    url = reverse("queue")
    return f"{url}?course={course_id}" if course_id else url


def _decorate_entries(entries):
    submission_ids = [entry.submission_id for entry in entries]
    latest_changes = {}
    for change in (
        StatusChange.objects.filter(submission_id__in=submission_ids)
        .order_by("submission_id", "-created_at", "-pk")
    ):
        latest_changes.setdefault(change.submission_id, change)

    reversed_ids = set(
        StatusChange.objects.filter(
            reverses_id__in=[change.pk for change in latest_changes.values()]
        ).values_list("reverses_id", flat=True)
    )
    for entry in entries:
        latest = latest_changes.get(entry.submission_id)
        entry.status_form = StatusUpdateForm(
            initial={"status": entry.submission.status}
        )
        entry.latest_change = latest
        entry.can_undo = bool(
            latest
            and latest.reverses_id is None
            and latest.previous_submission_status
            != latest.new_submission_status
            and latest.pk not in reversed_ids
        )
    return entries


@login_required
def queue(request):
    courses = Course.objects.filter(is_active=True)
    requested_course = request.GET.get("course")
    if requested_course:
        selected_course = get_object_or_404(courses, pk=requested_course)
    else:
        selected_course = courses.first()

    active_page = None
    closed_page = None
    no_show_page = None
    if selected_course:
        active_entries = (
            QueueEntry.objects.filter(
                course=selected_course,
                status__in=[QueueEntry.Status.WAITING, QueueEntry.Status.IN_REVIEW],
            )
            .select_related("student", "lab", "submission")
            .order_by("entered_at", "pk")
        )
        active_page = Paginator(active_entries, 25).get_page(
            request.GET.get("page")
        )
        page_entries = list(active_page.object_list)
        for offset, entry in enumerate(page_entries):
            entry.position = active_page.start_index() + offset

        closed_page = Paginator(
            QueueEntry.objects.filter(
                course=selected_course,
                status=QueueEntry.Status.CLOSED,
            )
            .select_related("student", "lab", "submission")
            .order_by("-entered_at", "-pk"),
            25,
        ).get_page(request.GET.get("history_page"))
        no_show_page = Paginator(
            QueueEntry.objects.filter(
                course=selected_course,
                student=request.user,
                status=QueueEntry.Status.NO_SHOW,
            )
            .select_related("student", "lab", "submission")
            .order_by("entered_at", "pk"),
            25,
        ).get_page(request.GET.get("no_show_page"))
        _decorate_entries(
            page_entries
            + list(closed_page.object_list)
            + list(no_show_page.object_list)
        )

    return render(
        request,
        "queue/queue.html",
        {
            "courses": courses,
            "selected_course": selected_course,
            "queue_page": active_page,
            "closed_page": closed_page,
            "no_show_page": no_show_page,
        },
    )


@login_required
def submit_submission(request):
    form = SubmissionForm(
        request.user,
        request.POST or None,
        request.FILES or None,
    )
    if request.method == "POST" and form.is_valid():
        archive = form.cleaned_data["archive"]
        filename = get_valid_filename(
            archive.name.replace("\\", "/").rsplit("/", 1)[-1]
        )[:255]
        try:
            submission = create_submission(
                student=request.user,
                lab_id=form.cleaned_data["lab"].pk,
                archive=archive,
                original_filename=filename or "submission.zip",
                repo_url=form.cleaned_data["repo_url"],
                content_hash=form.cleaned_data["content_hash"],
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Your submission has been added to the queue.")
            return redirect(_queue_url(submission.lab.course_id))

    return render(
        request,
        "queue/submit.html",
        {
            "form": form,
            "has_courses": form.fields["course"].queryset.exists(),
        },
    )


@login_required
@require_POST
def change_submission_status(request, submission_id):
    submission = get_object_or_404(Submission, pk=submission_id)
    form = StatusUpdateForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose a valid status and try again.")
        return redirect(_queue_url(submission.lab.course_id))

    try:
        update_submission_status(
            submission_id=submission.pk,
            actor=request.user,
            status=form.cleaned_data["status"],
            comment=form.cleaned_data["comment"],
        )
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, "Submission status updated.")
    return redirect(_queue_url(submission.lab.course_id))


@login_required
@require_POST
def undo_status_change(request, submission_id):
    submission = get_object_or_404(Submission, pk=submission_id)
    try:
        undo_latest_status_change(
            submission_id=submission.pk,
            actor=request.user,
        )
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, "The latest status change was reverted.")
    return redirect(_queue_url(submission.lab.course_id))


@login_required
@require_POST
def mark_queue_entry_no_show(request, queue_entry_id):
    entry = get_object_or_404(QueueEntry, pk=queue_entry_id)
    try:
        mark_no_show(queue_entry_id=entry.pk, actor=request.user)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, "Queue entry marked as not arrived.")
    return redirect(_queue_url(entry.course_id))


@login_required
@require_POST
def restore_queue_entry(request, queue_entry_id):
    entry = get_object_or_404(QueueEntry, pk=queue_entry_id)
    try:
        restore_no_show(queue_entry_id=entry.pk, actor=request.user)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, "Queue entry restored to its original position.")
    return redirect(_queue_url(entry.course_id))


@login_required
def download_submission(request, submission_id):
    submission = get_object_or_404(Submission, pk=submission_id)
    if not submission.archive or not submission.archive.storage.exists(
        submission.archive.name
    ):
        raise Http404("Submission archive is unavailable.")
    return FileResponse(
        submission.archive.open("rb"),
        as_attachment=True,
        filename=submission.original_filename,
    )


@login_required
def notifications(request):
    items = Notification.objects.filter(recipient=request.user).select_related(
        "actor",
        "submission",
    )
    return render(
        request,
        "queue/notifications.html",
        {
            "notifications": Paginator(items, 25).get_page(
                request.GET.get("page")
            ),
            "unread_count": items.filter(read_at__isnull=True).count(),
        },
    )


@login_required
@require_POST
def mark_notification_read(request, notification_id):
    notification = get_object_or_404(
        Notification,
        pk=notification_id,
        recipient=request.user,
    )
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=["read_at"])
        record_audit_event(
            actor=request.user,
            action="notification.read",
            obj=notification,
            payload={"submission_id": notification.submission_id},
        )
    return redirect("notifications")
