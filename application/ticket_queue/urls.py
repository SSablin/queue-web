from django.urls import path
from . import views


urlpatterns = [
    path('', views.queue, name='queue'),
    path('submit/', views.submit_submission, name='submit_submission'),
    path(
        'submission/<int:submission_id>/status/',
        views.change_submission_status,
        name='change_submission_status',
    ),
    path(
        'submission/<int:submission_id>/undo/',
        views.undo_status_change,
        name='undo_status_change',
    ),
    path(
        'submission/<int:submission_id>/archive/',
        views.download_submission,
        name='download_submission',
    ),
    path(
        'entry/<int:queue_entry_id>/no-show/',
        views.mark_queue_entry_no_show,
        name='mark_queue_entry_no_show',
    ),
    path(
        'entry/<int:queue_entry_id>/restore/',
        views.restore_queue_entry,
        name='restore_queue_entry',
    ),
    path('notifications/', views.notifications, name='notifications'),
    path(
        'notifications/<int:notification_id>/read/',
        views.mark_notification_read,
        name='mark_notification_read',
    ),
]
