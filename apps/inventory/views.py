from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.common.exceptions import Conflict
from apps.common.serializers import ApiErrorSerializer

from apps.accounts.mixins import BranchScopedQuerysetMixin
from apps.accounts.permissions import IsSuperAdminOrBranchAdmin

from .filters import BranchStockFilter, StockMovementFilter
from .models import BranchStock, MovementType, StockMovement
from .serializers import (
    BranchStockSerializer,
    StockAdjustSerializer,
    StockInSerializer,
    StockMovementSerializer,
)
from .services import InsufficientStock, StockError, change_stock


class BranchStockViewSet(BranchScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """
    Current stock per branch and batch (read-only).
    Stock is changed only through `stock-in`, `adjust` and sales.
    """
    queryset = BranchStock.objects.select_related("branch", "batch", "batch__medicine")
    serializer_class = BranchStockSerializer
    filterset_class = BranchStockFilter
    search_fields = ["batch__batch_number", "batch__medicine__name"]
    ordering_fields = ["quantity", "batch__expiry_date", "updated_at"]

    def get_permissions(self):
        if self.action in ("stock_in", "adjust"):
            return [IsSuperAdminOrBranchAdmin()]
        return [IsAuthenticated()]

    def _apply(self, request, *, change, movement_type, data):
        try:
            movement = change_stock(
                branch_id=data["branch"].pk,
                batch_id=data["batch"].pk,
                change=change,
                movement_type=movement_type,
                user=request.user,
                reason=data.get("reason", ""),
                reference=data.get("reference", ""),
            )
        except InsufficientStock as exc:
            raise Conflict(str(exc))
        except StockError as exc:
            raise ValidationError(str(exc))
        return Response(
            StockMovementSerializer(
                movement, context=self.get_serializer_context()
            ).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(request=StockInSerializer, responses={201: StockMovementSerializer})
    @action(detail=False, methods=["post"], url_path="stock-in",
            serializer_class=StockInSerializer)
    def stock_in(self, request):
        """Receive stock of a batch into a branch."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        return self._apply(
            request, change=data["quantity"],
            movement_type=MovementType.STOCK_IN, data=data,
        )

    @extend_schema(request=StockAdjustSerializer, responses={201: StockMovementSerializer})
    @action(detail=False, methods=["post"], url_path="adjust",
            serializer_class=StockAdjustSerializer)
    def adjust(self, request):
        """Correct stock up or down. A reason is mandatory."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        return self._apply(
            request, change=data["quantity_change"],
            movement_type=MovementType.ADJUSTMENT, data=data,
        )


class StockMovementViewSet(BranchScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """Stock movement history (the audit ledger), scoped to the user's branch."""
    queryset = StockMovement.objects.select_related(
        "branch", "batch", "batch__medicine", "created_by"
    )
    serializer_class = StockMovementSerializer
    filterset_class = StockMovementFilter
    search_fields = ["batch__batch_number", "batch__medicine__name", "reference", "reason"]
    ordering_fields = ["created_at", "quantity_change"]