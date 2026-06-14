from functools import wraps
from django.http import JsonResponse
from django.shortcuts import redirect

from website.models import User


STAFF_PATH_MODULES = {
    "appointments": "appointment",
    "appointment-detail": "appointment",
    "create-appointment": "appointment",
    "update-appointment": "appointment",
    "bulk-reject": "appointment",
    "bulk-reschedule": "appointment",
    "remove-visitor": "appointment",
    "agenda-management": "agenda",
    "agenda-delete": "agenda",
    "complaint-management": "complaint",
    "complaint-delete": "complaint",
    "suggestion-management": "suggestion",
    "suggestion-delete": "suggestion",
    "birthday": "birthday",
    "send-wish": "birthday",
    "toggle-favorite": "birthday",
    "reply-wish": "birthday",
    "create-wishgroup": "birthday",
    "photographer-dashboard": "photographer",
    "directory": "directory",
}


def get_session_user(request):
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    if hasattr(request, "current_user"):
        return request.current_user
    try:
        request.current_user = User.objects.select_related("politician").get(id=user_id)
    except User.DoesNotExist:
        return None
    return request.current_user


def get_effective_politician(user):
    if not user:
        return None
    if user.role == "politician":
        return user
    if user.role in ["politician_staff", "photographer", "media_personnel"] and user.politician_id:
        return user.politician
    return None


def staff_module_for_request(request):
    path = request.path.strip("/")
    first_segment = path.split("/", 1)[0]
    return STAFF_PATH_MODULES.get(first_segment)


def has_staff_module_access(user, module):
    if not user or user.role != "politician_staff" or not module:
        return False
    return module in (user.module_permissions or [])


def session_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.session.get("user_id"):
            return redirect("login")
        get_session_user(request)
        return view_func(request, *args, **kwargs)
    return wrapper


def admin_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.session.get("user_id"):
            return redirect("login")

        if request.session.get("role") != "admin":
            return JsonResponse({"error": "Admin access required"}, status=403)

        return view_func(request, *args, **kwargs)
    return wrapper


def politician_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.session.get("user_id"):
            return redirect("login")

        if request.session.get("role") != "politician":
            return JsonResponse({"error": "Politician access required"}, status=403)

        return view_func(request, *args, **kwargs)
    return wrapper


def admin_or_politician_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.session.get("user_id"):
            return redirect("login")

        role = request.session.get("role")
        if role in ["admin", "politician"]:
            return view_func(request, *args, **kwargs)

        user = get_session_user(request)
        if has_staff_module_access(user, staff_module_for_request(request)):
            request.effective_politician = get_effective_politician(user)
            return view_func(request, *args, **kwargs)

        if role not in ["admin", "politician"]:
            return JsonResponse({"error": "Access denied"}, status=403)

        return view_func(request, *args, **kwargs)
    return wrapper
