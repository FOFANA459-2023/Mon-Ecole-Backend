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


def opened_by(view, request, attribute: str) -> bool:
    """Students, and parents who do not work at the school, are refused everywhere unless the view names the
    action (or "*") in `student_access` or `parent_access`."""
    allowed: frozenset[str] = getattr(view, attribute, frozenset())
    action = getattr(view, "action", None) or request.method.lower()
    return "*" in allowed or action in allowed


class HasSchoolPermission(BasePermission):
    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        access = resolve_school_access(request)
        required = required_permissions_for(view, request)
        if required is None:
            return False
        if access.is_student and not opened_by(view, request, "student_access"):
            return False
        if access.is_parent_only and not opened_by(view, request, "parent_access"):
            return False
        return all(code in access.permissions for code in required)
