from datetime import timedelta

import django_filters
from django.utils import timezone

from .models import Batch, Medicine


class MedicineFilter(django_filters.FilterSet):
    min_price = django_filters.NumberFilter(field_name="price", lookup_expr="gte")
    max_price = django_filters.NumberFilter(field_name="price", lookup_expr="lte")

    class Meta:
        model = Medicine
        fields = ["category", "is_active"]


class BatchFilter(django_filters.FilterSet):
    expired = django_filters.BooleanFilter(method="filter_expired")
    expiring_within = django_filters.NumberFilter(method="filter_expiring_within")

    class Meta:
        model = Batch
        fields = ["medicine"]

    def filter_expired(self, qs, name, value):
        today = timezone.localdate()
        return qs.filter(expiry_date__lt=today) if value else qs.filter(expiry_date__gte=today)

    def filter_expiring_within(self, qs, name, value):
        if value is None or value < 0:
            return qs
        today = timezone.localdate()
        return qs.filter(
            expiry_date__gte=today,
            expiry_date__lte=today + timedelta(days=int(value)),
        )