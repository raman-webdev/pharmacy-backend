from rest_framework.permissions import SAFE_METHODS, BasePermission

from .models import Role


class _RolePermission(BasePermission):
    allowed_roles = ()

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.role in self.allowed_roles)


class IsSuperAdmin(_RolePermission):
    message = "Only Super Admins can perform this action."
    allowed_roles = (Role.SUPER_ADMIN,)


class IsBranchAdmin(_RolePermission):
    message = "Only Branch Admins can perform this action."
    allowed_roles = (Role.BRANCH_ADMIN,)


class IsSuperAdminOrBranchAdmin(_RolePermission):
    message = "Only Super Admins or Branch Admins can perform this action."
    allowed_roles = (Role.SUPER_ADMIN, Role.BRANCH_ADMIN)


class IsSuperAdminOrReadOnly(BasePermission):
    """Any authenticated user can read; only Super Admins can write."""
    message = "Only Super Admins can modify this resource."

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if request.method in SAFE_METHODS:
            return True
        return user.role == Role.SUPER_ADMIN


class CanManageTargetUser(BasePermission):
    """Object-level rule for the user endpoints.
    Super Admin: anyone. Branch Admin: Staff in their own branch only."""
    message = "You do not have permission to modify this user."

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS:
            return True
        user = request.user
        if user.role == Role.SUPER_ADMIN:
            return True
        return (
            user.role == Role.BRANCH_ADMIN
            and obj.role == Role.STAFF
            and obj.branch_id == user.branch_id
        )