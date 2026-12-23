from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from . import utils


# Create your views here.

@login_required
def queue(request):
    users = utils.make_users()
    users_page = utils.pagination(request, users)
    return render(request, 'queue/queue.html', {'queue': users_page})
