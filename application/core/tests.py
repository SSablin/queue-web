from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import AuditLog


User = get_user_model()


class LocalAuthenticationTests(TestCase):
    def test_registration_creates_student_and_audit_event(self):
        response = self.client.post(
            reverse("signup"),
            {
                "username": "queue-student",
                "email": "student@example.test",
                "password1": "UncommonQueuePassword!492",
                "password2": "UncommonQueuePassword!492",
                "role": "admin",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        user = User.objects.get(username="queue-student")
        self.assertEqual(user.role, User.Role.STUDENT)
        self.assertTrue(user.check_password("UncommonQueuePassword!492"))
        self.assertEqual(
            AuditLog.objects.filter(
                actor=user,
                action="user.registered",
                object_id=str(user.pk),
            ).count(),
            1,
        )

    def test_superuser_receives_admin_role(self):
        user = User.objects.create_superuser(
            username="queue-admin",
            email="admin@example.test",
            password="UncommonQueuePassword!492",
        )

        self.assertEqual(user.role, User.Role.ADMIN)

    def test_queue_requires_login_and_login_redirects_back(self):
        response = self.client.get(reverse("queue"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

        user = User.objects.create_user(
            username="queue-student",
            password="UncommonQueuePassword!492",
        )
        self.client.force_login(user)
        response = self.client.get(reverse("queue"))
        self.assertEqual(response.status_code, 200)

    def test_logout_requires_post(self):
        user = User.objects.create_user(
            username="queue-student",
            password="UncommonQueuePassword!492",
        )
        self.client.force_login(user)

        response = self.client.get(reverse("logout"))
        self.assertEqual(response.status_code, 405)
        self.assertTrue(self.client.session.get("_auth_user_id"))

        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("login"))
