from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from typing import List, Dict, Any
from django.http import HttpRequest

def make_users(n: int = 15) -> List[Dict[str, Any]]:
    return [{"id": i, "name": f"user_{i}", "lab_number": i % 10,
             "reviewer": f"reviewer_{i}", "date": f"2023-01-{i:02d}"}
            for i in range(n)]

def pagination(request: HttpRequest, users: List[Dict[str, Any]], per_page: int = 5):
    paginator = Paginator(users, per_page)
    page = request.GET.get('page')
    try:
        users_page = paginator.page(page)
    except PageNotAnInteger:
        users_page = paginator.page(1)
    except EmptyPage:
        users_page = paginator.page(paginator.num_pages)
    return users_page
