from rest_framework import status, viewsets
from rest_framework.generics import RetrieveAPIView
from rest_framework.response import Response
from rest_framework_simplejwt.views import TokenObtainPairView

from .models import User
from .permissions import IsSuperAdmin
from .serializers import (
    CustomTokenObtainPairSerializer,
    UserCreateSerializer,
    UserSerializer,
)
from .mixins import BranchScopedQuerysetMixin
from .permissions import CanManageTargetUser, IsSuperAdminOrBranchAdmin


class LoginView(TokenObtainPairView):
    serializer_class = CustomTokenObtainPairSerializer


class MeView(RetrieveAPIView):
    """Return the currently authenticated user."""
    serializer_class = UserSerializer

    def get_object(self):
        return self.request.user


class UserViewSet(BranchScopedQuerysetMixin, viewsets.ModelViewSet):
    """
    Super Admin: manage every user.
    Branch Admin: list users of their branch; create/edit/deactivate Staff in it.
    Staff: no access.
    """
    queryset = User.objects.select_related("branch").order_by("id")
    permission_classes = [IsSuperAdminOrBranchAdmin, CanManageTargetUser]
    filterset_fields = ["role", "is_active"]
    search_fields = ["email", "first_name", "last_name"]

    def get_serializer_class(self):
        if self.action == "create":
            return UserCreateSerializer
        return UserSerializer

    def destroy(self, request, *args, **kwargs):
        user = self.get_object()  # scoped + object permission checked
        if user == request.user:
            return Response(
                {"detail": "You cannot deactivate your own account."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        user.is_active = False
        user.save(update_fields=["is_active"])
        return Response(status=status.HTTP_204_NO_CONTENT)