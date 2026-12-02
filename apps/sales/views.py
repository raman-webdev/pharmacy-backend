from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounts.mixins import BranchScopedQuerysetMixin
from apps.inventory.services import InsufficientStock

from .filters import InvoiceFilter
from .models import Invoice
from .serializers import InvoiceCreateSerializer, InvoiceSerializer
from .services import SaleError, create_invoice


class InvoiceViewSet(
    BranchScopedQuerysetMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """
    Sales invoices, scoped to the user's branch. Invoices are immutable:
    there is no update or delete. Any role can create a sale.
    """
    queryset = Invoice.objects.select_related("branch", "created_by").prefetch_related(
        "items__medicine", "items__batch"
    )
    serializer_class = InvoiceSerializer
    permission_classes = [IsAuthenticated]
    filterset_class = InvoiceFilter
    search_fields = ["invoice_number", "customer_name", "customer_phone"]
    ordering_fields = ["created_at", "total"]

    @extend_schema(
        request=InvoiceCreateSerializer,
        parameters=[
            OpenApiParameter(
                "Idempotency-Key", OpenApiTypes.STR, OpenApiParameter.HEADER,
                required=True,
                description="Unique per sale (max 64 chars). Retrying with the same key "
                            "returns the original invoice instead of selling again.",
            )
        ],
        responses={201: InvoiceSerializer, 200: InvoiceSerializer},
    )
    def create(self, request, *args, **kwargs):
        """Create an invoice with one or more medicines and deduct stock (FEFO)."""
        key = request.headers.get("Idempotency-Key", "").strip()
        if not key:
            return Response(
                {"detail": "The Idempotency-Key header is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(key) > 64:
            return Response(
                {"detail": "Idempotency-Key must be at most 64 characters."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = InvoiceCreateSerializer(
            data=request.data, context=self.get_serializer_context()
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            invoice, created = create_invoice(
                user=request.user,
                branch=data["branch"],
                items=data["items"],
                idempotency_key=key,
                customer_name=data["customer_name"],
                customer_phone=data["customer_phone"],
                discount=data["discount"],
            )
        except InsufficientStock as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except SaleError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            InvoiceSerializer(invoice, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )