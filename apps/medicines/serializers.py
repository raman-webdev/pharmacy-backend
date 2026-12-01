from decimal import Decimal

from django.utils import timezone
from rest_framework import serializers

from .models import Batch, Category, Medicine


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name", "description"]
        read_only_fields = ["id"]

    def validate_name(self, value):
        value = value.strip()
        qs = Category.objects.filter(name__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A category with this name already exists.")
        return value


class MedicineSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    total_quantity = serializers.IntegerField(read_only=True)
    expired_quantity = serializers.IntegerField(read_only=True)
    earliest_expiry = serializers.DateField(read_only=True)
    price = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0.01")
    )

    class Meta:
        model = Medicine
        fields = [
            "id", "name", "generic_name", "category", "category_name",
            "price", "description", "is_active",
            "total_quantity", "expired_quantity", "earliest_expiry",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_name(self, value):
        value = value.strip()
        qs = Medicine.objects.filter(name__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A medicine with this name already exists.")
        return value


class BatchSerializer(serializers.ModelSerializer):
    medicine_name = serializers.CharField(source="medicine.name", read_only=True)
    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = Batch
        fields = [
            "id", "medicine", "medicine_name", "batch_number",
            "expiry_date", "is_expired", "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    def validate_batch_number(self, value):
        return value.strip().upper()  # normalised before the uniqueness check

    def validate_medicine(self, medicine):
        if self.instance is None and not medicine.is_active:
            raise serializers.ValidationError("This medicine is inactive.")
        return medicine

    def validate_expiry_date(self, value):
        if self.instance is None and value <= timezone.localdate():
            raise serializers.ValidationError("Expiry date must be in the future.")
        return value

    def validate(self, attrs):
        if self.instance and "medicine" in attrs and attrs["medicine"] != self.instance.medicine:
            raise serializers.ValidationError(
                {"medicine": "A batch cannot be moved to a different medicine."}
            )
        return super().validate(attrs)