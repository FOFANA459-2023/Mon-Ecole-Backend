from rest_framework.permissions import BasePermission

from .tenancy import resolve_school_access


def required_permissions_for(view, request) -> list[str] | None:
    """Look up the permission codes a view declares for the current action (or HTTP method).

    Views declare e.g. ``required_permissions = {"list": ["students.view"], "create": [...]}``.
    An empty list means "any member of the school"; a missing entry means "denied".
    """
    mapping = getattr(view, "required_permissions", None)
    if mapping is None:
        return None
    action = getattr(view, "action", None) or request.method.lower()
    if action in mapping:
        return mapping[action]
    return mapping.get("*")


def open_to_students(view, request) -> bool:
    """Students are refused everywhere unless the view names the action (or "*") in `student_access`."""
    allowed: frozenset[str] = getattr(view, "student_access", frozenset())
    action = getattr(view, "action", None) or request.method.lower()
    return "*" in allowed or action in allowed


class HasSchoolPermission(BasePermission):
    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        access = resolve_school_access(request)
        required = required_permissions_for(view, request)
        if required is None or (access.is_student and not open_to_students(view, request)):
            return False
        return all(code in access.permissions for code in required)
