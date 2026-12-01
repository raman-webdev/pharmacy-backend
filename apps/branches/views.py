from django.db.models import Count
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounts.permissions import IsBranchAdmin, IsSuperAdmin, IsSuperAdminOrBranchAdmin
from apps.accounts.serializers import UserSerializer


from .models import Branch
from .serializers import BranchSerializer


class BranchViewSet(viewsets.ModelViewSet):
    """
    Super Admin: full access to all branches.
    Branch Admin / Staff: read-only, and only their own branch.
    """
    serializer_class = BranchSerializer
    filterset_fields = ["is_active"]
    search_fields = ["name", "code"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Branch.objects.none()
        qs = Branch.objects.annotate(user_count=Count("users")).order_by("id")
        user = self.request.user
        if user.is_super_admin:
            return qs
        return qs.filter(pk=user.branch_id)

    def get_permissions(self):
        if self.action in ("create", "update", "partial_update", "destroy"):
            return [IsSuperAdmin()]
        if self.action == "users":
            return [IsSuperAdminOrBranchAdmin()]
        return [IsAuthenticated()]

    def destroy(self, request, *args, **kwargs):
        # Soft delete: deactivate instead of removing.
        branch = self.get_object()
        branch.is_active = False
        branch.save(update_fields=["is_active", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["get"])
    def users(self, request, pk=None):
        """List users assigned to this branch."""
        branch = self.get_object()  # already scoped, so other branches 404
        serializer = UserSerializer(branch.users.order_by("id"), many=True)
        return Response(serializer.data)