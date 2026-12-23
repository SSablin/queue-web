from urllib.parse import urlsplit

from django import forms
from django.core.exceptions import ValidationError

from ticket_queue.models import Course, Enrollment, Lab, Submission
from ticket_queue.validators import validate_and_hash_archive


class SubmissionForm(forms.Form):
    course = forms.ModelChoiceField(queryset=Course.objects.none())
    lab = forms.ModelChoiceField(queryset=Lab.objects.none())
    archive = forms.FileField(
        help_text="ZIP only; up to 25 MiB compressed and 100 MiB expanded."
    )
    repo_url = forms.URLField(required=False, label="Repository or PR URL")

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        enrolled_courses = Course.objects.filter(
            enrollments__student=user,
            is_active=True,
        ).distinct()
        self.fields["course"].queryset = enrolled_courses
        self.fields["lab"].queryset = Lab.objects.filter(
            course__in=enrolled_courses,
            course__is_active=True,
            is_active=True,
        ).select_related("course")
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-control"

    def clean(self):
        cleaned_data = super().clean()
        course = cleaned_data.get("course")
        lab = cleaned_data.get("lab")
        if course and lab and lab.course_id != course.pk:
            self.add_error("lab", "Choose a lab from the selected course.")

        repo_url = cleaned_data.get("repo_url")
        if repo_url and urlsplit(repo_url).scheme not in {"http", "https"}:
            self.add_error("repo_url", "Use an HTTP or HTTPS repository URL.")

        archive = cleaned_data.get("archive")
        if archive:
            try:
                cleaned_data["content_hash"] = validate_and_hash_archive(archive)
            except ValidationError as error:
                self.add_error("archive", error)
        return cleaned_data


class StatusUpdateForm(forms.Form):
    status = forms.ChoiceField(choices=Submission.Status.choices)
    comment = forms.CharField(
        required=False,
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-control"
