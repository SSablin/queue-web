from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.db import models


class UserManager(DjangoUserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("role", "admin")
        return super().create_superuser(
            username,
            email=email,
            password=password,
            **extra_fields,
        )


class User(AbstractUser):
    class Role(models.TextChoices):
        STUDENT = "student", "Student"
        HEADMAN = "headman", "Headman"
        ADMIN = "admin", "Admin"

    role = models.CharField(
        max_length=16,
        choices=Role.choices,
        default=Role.STUDENT,
    )
    group = models.ForeignKey(
        "StudyGroup",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="members",
    )
    objects = UserManager()

    def __str__(self):
        return self.get_username()


class StudyGroup(models.Model):
    name = models.CharField(max_length=32, unique=True)
    course_year = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["course_year", "name"]
        verbose_name = "Student group"
        verbose_name_plural = "Student groups"

    def __str__(self):
        return self.name


class AuditLog(models.Model):
    actor = models.ForeignKey(
        "core.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_events",
    )
    action = models.CharField(max_length=100)
    object_type = models.CharField(max_length=100)
    object_id = models.CharField(max_length=100)
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["object_type", "object_id"]),
            models.Index(fields=["created_at"]),
        ]
        verbose_name = "Audit event"
        verbose_name_plural = "Audit events"

    def __str__(self):
        return f"{self.action}: {self.object_type} #{self.object_id}"
