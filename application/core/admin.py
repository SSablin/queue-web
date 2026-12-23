from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from core.models import AuditLog, StudyGroup, User
from core.services import record_audit_event


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    fieldsets = DjangoUserAdmin.fieldsets + (
        ("Queue access", {"fields": ("role", "group")}),
    )
    add_fieldsets = DjangoUserAdmin.add_fieldsets + (
        ("Queue access", {"fields": ("role", "group")}),
    )
    list_display = ("username", "email", "role", "group", "is_staff")
    list_filter = ("role", "group", "is_staff", "is_active")

    def save_model(self, request, obj, form, change):
        created = not change
        super().save_model(request, obj, form, change)
        record_audit_event(
            actor=request.user,
            action="user.created" if created else "user.updated",
            obj=obj,
            payload={
                "username": obj.get_username(),
                "role": obj.role,
                "group_id": obj.group_id,
            },
        )

    def delete_model(self, request, obj):
        record_audit_event(
            actor=request.user,
            action="user.deleted",
            obj=obj,
            payload={"username": obj.get_username()},
        )
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            record_audit_event(
                actor=request.user,
                action="user.deleted",
                obj=obj,
                payload={"username": obj.get_username()},
            )
        super().delete_queryset(request, queryset)


@admin.register(StudyGroup)
class StudyGroupAdmin(admin.ModelAdmin):
    list_display = ("name", "course_year")
    search_fields = ("name",)
    ordering = ("course_year", "name")

    def save_model(self, request, obj, form, change):
        created = not change
        super().save_model(request, obj, form, change)
        record_audit_event(
            actor=request.user,
            action="group.created" if created else "group.updated",
            obj=obj,
            payload={"name": obj.name, "course_year": obj.course_year},
        )

    def delete_model(self, request, obj):
        record_audit_event(
            actor=request.user,
            action="group.deleted",
            obj=obj,
            payload={"name": obj.name},
        )
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            record_audit_event(
                actor=request.user,
                action="group.deleted",
                obj=obj,
                payload={"name": obj.name},
            )
        super().delete_queryset(request, queryset)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor", "action", "object_type", "object_id")
    list_filter = ("action", "object_type")
    search_fields = ("object_type", "object_id", "action")
    readonly_fields = (
        "actor",
        "action",
        "object_type",
        "object_id",
        "payload",
        "created_at",
    )
    ordering = ("-created_at", "-pk")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
