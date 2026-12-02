from decimal import Decimal

from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from apps.branches.models import Branch
from apps.medicines.models import Medicine

from .models import Invoice, InvoiceItem

MAX_LINES = 50
MAX_QTY_PER_LINE = 10_000


class InvoiceItemInputSerializer(serializers.Serializer):
    medicine = serializers.PrimaryKeyRelatedField(
        queryset=Medicine.objects.filter(is_active=True)
    )
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_QTY_PER_LINE)


class InvoiceCreateSerializer(serializers.Serializer):
    branch = serializers.PrimaryKeyRelatedField(
        queryset=Branch.objects.all(), required=False,
        help_text="Required for Super Admins. Others always sell from their own branch.",
    )
    customer_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    customer_phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    discount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0.00"),
        required=False, default=Decimal("0.00"),
        help_text="Fixed amount off the subtotal.",
    )
    items = InvoiceItemInputSerializer(many=True, allow_empty=False)

    def validate_branch(self, branch):
        if not branch.is_active:
            raise serializers.ValidationError("This branch is inactive.")
        return branch

    def validate_items(self, items):
        if len(items) > MAX_LINES:
            raise serializers.ValidationError(f"At most {MAX_LINES} lines per invoice.")
        seen = set()
        for item in items:
            pk = item["medicine"].pk
            if pk in seen:
                raise serializers.ValidationError(
                    "Each medicine may appear only once; combine the quantities."
                )
            seen.add(pk)
        return items

    def validate(self, attrs):
        actor = self.context["request"].user
        if actor.is_super_admin:
            if "branch" not in attrs:
                raise serializers.ValidationError(
                    {"branch": "This field is required for Super Admins."}
                )
        else:
            if "branch" in attrs and attrs["branch"].pk != actor.branch_id:
                raise PermissionDenied("You can only sell from your own branch.")
            attrs["branch"] = actor.branch
        return attrs


class InvoiceItemSerializer(serializers.ModelSerializer):
    medicine_name = serializers.CharField(source="medicine.name", read_only=True)
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True)
    expiry_date = serializers.DateField(source="batch.expiry_date", read_only=True)

    class Meta:
        model = InvoiceItem
        fields = [
            "id", "medicine", "medicine_name", "batch", "batch_number",
            "expiry_date", "quantity", "unit_price", "line_total",
        ]
        read_only_fields = fields


class InvoiceSerializer(serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    created_by_email = serializers.CharField(source="created_by.email", read_only=True)
    items = InvoiceItemSerializer(many=True, read_only=True)

    class Meta:
        model = Invoice
        fields = [
            "id", "invoice_number", "branch", "branch_name",
            "customer_name", "customer_phone",
            "subtotal", "discount", "total",
            "items", "created_by_email", "created_at",
        ]
        read_only_fields = fields