from django.db.models import Min, ProtectedError, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounts.permissions import (
    IsSuperAdmin,
    IsSuperAdminOrBranchAdmin,
    IsSuperAdminOrReadOnly,
)
from apps.common.exceptions import Conflict
from apps.common.serializers import ApiErrorSerializer

from .filters import BatchFilter, MedicineFilter
from .models import Batch, Category, Medicine
from .serializers import BatchSerializer, CategorySerializer, MedicineSerializer


def _is_privileged(view):
    """True when the request should see inactive records (or during schema generation)."""
    if getattr(view, "swagger_fake_view", False):
        return True
    return view.request.user.is_super_admin


class CategoryViewSet(viewsets.ModelViewSet):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    permission_classes = [IsSuperAdminOrReadOnly]
    search_fields = ["name"]

    @extend_schema(responses={204: None, 409: ApiErrorSerializer})
    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            raise Conflict("This category still has medicines and cannot be deleted.")


class MedicineViewSet(viewsets.ModelViewSet):
    """
    Everyone can read active medicines. Super Admin manages the catalog.
    DELETE deactivates the medicine (soft delete); PATCH is_active=true restores it.
    """
    queryset = Medicine.objects.select_related("category")
    serializer_class = MedicineSerializer
    permission_classes = [IsSuperAdminOrReadOnly]
    filterset_class = MedicineFilter
    search_fields = ["name", "generic_name", "category__name"]
    ordering_fields = ["name", "price", "created_at", "total_quantity", "earliest_expiry"]

    def _stock_scope(self):
        """Which BranchStock rows count toward the aggregates."""
        scope = Q(batches__branch_stocks__isnull=False)
        if getattr(self, "swagger_fake_view", False):
            return scope
        user = self.request.user
        if not user.is_super_admin:
            return scope & Q(batches__branch_stocks__branch_id=user.branch_id)
        branch_id = self.request.query_params.get("branch")
        if branch_id:
            if not branch_id.isdigit():
                raise ValidationError({"branch": "Must be a valid branch id."})
            scope &= Q(batches__branch_stocks__branch_id=int(branch_id))
        return scope

    def get_queryset(self):
        qs = super().get_queryset()
        if not _is_privileged(self):
            qs = qs.filter(is_active=True)

        today = timezone.localdate()
        scope = self._stock_scope()
        return qs.annotate(
            total_quantity=Coalesce(
                Sum("batches__branch_stocks__quantity", filter=scope), 0
            ),
            expired_quantity=Coalesce(
                Sum(
                    "batches__branch_stocks__quantity",
                    filter=scope & Q(batches__expiry_date__lt=today),
                ),
                0,
            ),
            earliest_expiry=Min(
                "batches__expiry_date",
                filter=scope
                & Q(
                    batches__branch_stocks__quantity__gt=0,
                    batches__expiry_date__gte=today,
                ),
            ),
        ).order_by("name")

    def destroy(self, request, *args, **kwargs):
        medicine = self.get_object()
        medicine.is_active = False
        medicine.save(update_fields=["is_active", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class BatchViewSet(viewsets.ModelViewSet):
    """
    Everyone can read batches. Super Admin / Branch Admin can create.
    Only Super Admin can edit or delete (batches are shared across branches).
    """
    queryset = Batch.objects.select_related("medicine")
    serializer_class = BatchSerializer
    filterset_class = BatchFilter
    search_fields = ["batch_number", "medicine__name"]
    ordering_fields = ["expiry_date", "created_at"]

    def get_permissions(self):
        if self.action == "create":
            return [IsSuperAdminOrBranchAdmin()]
        if self.action in ("update", "partial_update", "destroy"):
            return [IsSuperAdmin()]
        return [IsAuthenticated()]

    def get_queryset(self):
        qs = super().get_queryset()
        return qs if _is_privileged(self) else qs.filter(medicine__is_active=True)

    @extend_schema(responses={204: None, 409: ApiErrorSerializer})
    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            raise Conflict("This batch has stock records and cannot be deleted.")
