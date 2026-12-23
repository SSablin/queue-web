from django.contrib import auth, messages
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from core.forms import SignUpForm
from core.services import record_audit_event


def login_view(request):
    next_url = request.POST.get("next") or request.GET.get("next")
    if request.user.is_authenticated:
        return redirect(_safe_next_url(request, next_url) or reverse("queue"))

    form = AuthenticationForm(request, data=request.POST or None)
    for field in form.fields.values():
        field.widget.attrs["class"] = "form-control"

    if request.method == "POST" and form.is_valid():
        auth.login(request, form.get_user())
        return HttpResponseRedirect(
            _safe_next_url(request, next_url) or reverse("queue")
        )

    return render(request, "core/login.html", {"form": form, "next": next_url})


def signup_view(request):
    next_url = request.POST.get("next") or request.GET.get("next")
    if request.user.is_authenticated:
        return redirect(_safe_next_url(request, next_url) or reverse("queue"))

    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = form.save()
            record_audit_event(
                actor=user,
                action="user.registered",
                obj=user,
                payload={"username": user.get_username()},
            )
        auth.login(request, user)
        messages.success(request, "Your account has been created.")
        return HttpResponseRedirect(
            _safe_next_url(request, next_url) or reverse("queue")
        )

    return render(request, "core/signup.html", {"form": form, "next": next_url})


@login_required
def profile_view(request):
    return render(request, "core/profile.html", {"profile_user": request.user})


@require_POST
def logout_view(request):
    auth.logout(request)
    return redirect("login")


def _safe_next_url(request, next_url):
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url
    return None
