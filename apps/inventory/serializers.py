from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from apps.branches.models import Branch
from apps.medicines.models import Batch

from .models import BranchStock, StockMovement

MAX_QTY = 1_000_000


class BranchStockSerializer(serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True)
    expiry_date = serializers.DateField(source="batch.expiry_date", read_only=True)
    is_expired = serializers.BooleanField(source="batch.is_expired", read_only=True)
    medicine = serializers.IntegerField(source="batch.medicine_id", read_only=True)
    medicine_name = serializers.CharField(source="batch.medicine.name", read_only=True)

    class Meta:
        model = BranchStock
        fields = [
            "id", "branch", "branch_name", "batch", "batch_number",
            "expiry_date", "is_expired", "medicine", "medicine_name",
            "quantity", "updated_at",
        ]
        read_only_fields = fields


class StockMovementSerializer(serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True)
    medicine = serializers.IntegerField(source="batch.medicine_id", read_only=True)
    medicine_name = serializers.CharField(source="batch.medicine.name", read_only=True)
    created_by_email = serializers.CharField(source="created_by.email", read_only=True)

    class Meta:
        model = StockMovement
        fields = [
            "id", "branch", "branch_name", "batch", "batch_number",
            "medicine", "medicine_name", "movement_type", "quantity_change",
            "quantity_before", "quantity_after", "reason", "reference",
            "created_by_email", "created_at",
        ]
        read_only_fields = fields


class _StockChangeBaseSerializer(serializers.Serializer):
    branch = serializers.PrimaryKeyRelatedField(
        queryset=Branch.objects.all(), required=False,
        help_text="Required for Super Admins. Branch Admins always act on their own branch.",
    )
    batch = serializers.PrimaryKeyRelatedField(
        queryset=Batch.objects.select_related("medicine")
    )
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")

    def validate_branch(self, branch):
        if not branch.is_active:
            raise serializers.ValidationError("This branch is inactive.")
        return branch

    def validate_batch(self, batch):
        if not batch.medicine.is_active:
            raise serializers.ValidationError("This medicine is inactive.")
        return batch

    def validate(self, attrs):
        actor = self.context["request"].user
        if actor.is_super_admin:
            if "branch" not in attrs:
                raise serializers.ValidationError(
                    {"branch": "This field is required for Super Admins."}
                )
        else:
            if "branch" in attrs and attrs["branch"].pk != actor.branch_id:
                raise PermissionDenied("You can only manage stock in your own branch.")
            attrs["branch"] = actor.branch
        return attrs


class StockInSerializer(_StockChangeBaseSerializer):
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_QTY)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs["batch"].expiry_date < timezone.localdate():
            raise serializers.ValidationError(
                {"batch": "Cannot add stock to an expired batch."}
            )
        return attrs


class StockAdjustSerializer(_StockChangeBaseSerializer):
    quantity_change = serializers.IntegerField(
        min_value=-MAX_QTY, max_value=MAX_QTY,
        help_text="Positive to add, negative to remove (e.g. damaged or expired stock).",
    )
    reason = serializers.CharField(max_length=255)  # mandatory for adjustments

    def validate_quantity_change(self, value):
        if value == 0:
            raise serializers.ValidationError("Quantity change cannot be zero.")
        return value