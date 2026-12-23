from django.contrib import admin

from core.services import record_audit_event
from ticket_queue.models import (
    Course,
    Enrollment,
    Lab,
    Notification,
    QueueEntry,
    StatusChange,
    Submission,
)


class AuditedModelAdmin(admin.ModelAdmin):
    audit_object_label = None

    def save_model(self, request, obj, form, change):
        created = not change
        super().save_model(request, obj, form, change)
        record_audit_event(
            actor=request.user,
            action=f"{self.audit_object_label}.created"
            if created
            else f"{self.audit_object_label}.updated",
            obj=obj,
            payload={"object": str(obj)},
        )

    def delete_model(self, request, obj):
        record_audit_event(
            actor=request.user,
            action=f"{self.audit_object_label}.deleted",
            obj=obj,
            payload={"object": str(obj)},
        )
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            record_audit_event(
                actor=request.user,
                action=f"{self.audit_object_label}.deleted",
                obj=obj,
                payload={"object": str(obj)},
            )
        super().delete_queryset(request, queryset)


@admin.register(Course)
class CourseAdmin(AuditedModelAdmin):
    audit_object_label = "course"
    list_display = ("title", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("title",)


@admin.register(Lab)
class LabAdmin(AuditedModelAdmin):
    audit_object_label = "lab"
    list_display = ("course", "number", "title", "deadline", "is_active")
    list_filter = ("course", "is_active")
    search_fields = ("title", "course__title")


@admin.register(Enrollment)
class EnrollmentAdmin(AuditedModelAdmin):
    audit_object_label = "enrollment"
    list_display = ("student", "course", "group", "enrolled_at")
    list_filter = ("course", "group")
    search_fields = ("student__username", "course__title", "group__name")


@admin.register(Submission)
class SubmissionAdmin(admin.ModelAdmin):
    list_display = ("student", "lab", "attempt_no", "status", "submitted_at")
    list_filter = ("status", "lab__course")
    search_fields = ("student__username", "lab__title", "content_hash")
    readonly_fields = [field.name for field in Submission._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_view_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(QueueEntry)
class QueueEntryAdmin(admin.ModelAdmin):
    list_display = ("student", "course", "lab", "status", "entered_at")
    list_filter = ("course", "status")
    search_fields = ("student__username", "lab__title")
    readonly_fields = [field.name for field in QueueEntry._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_view_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(StatusChange)
class StatusChangeAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "submission",
        "actor",
        "previous_submission_status",
        "new_submission_status",
        "reverses",
    )
    list_filter = ("previous_submission_status", "new_submission_status")
    readonly_fields = [field.name for field in StatusChange._meta.fields]
    ordering = ("-created_at", "-pk")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("created_at", "recipient", "actor", "submission", "read_at")
    list_filter = ("read_at",)
    search_fields = ("recipient__username", "submission__lab__title", "message")
    readonly_fields = [field.name for field in Notification._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
