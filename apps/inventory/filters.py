from datetime import timedelta

import django_filters
from django.utils import timezone

from .models import BranchStock, MovementType, StockMovement


class BranchStockFilter(django_filters.FilterSet):
    medicine = django_filters.NumberFilter(field_name="batch__medicine")
    batch = django_filters.NumberFilter(field_name="batch_id")
    max_quantity = django_filters.NumberFilter(field_name="quantity", lookup_expr="lte")
    in_stock = django_filters.BooleanFilter(method="filter_in_stock")
    expired = django_filters.BooleanFilter(method="filter_expired")
    expiring_within = django_filters.NumberFilter(method="filter_expiring_within")

    class Meta:
        model = BranchStock
        fields = []

    def filter_in_stock(self, qs, name, value):
        return qs.filter(quantity__gt=0) if value else qs.filter(quantity=0)

    def filter_expired(self, qs, name, value):
        today = timezone.localdate()
        if value:
            return qs.filter(batch__expiry_date__lt=today)
        return qs.filter(batch__expiry_date__gte=today)

    def filter_expiring_within(self, qs, name, value):
        if value is None or value < 0:
            return qs
        today = timezone.localdate()
        return qs.filter(
            batch__expiry_date__gte=today,
            batch__expiry_date__lte=today + timedelta(days=int(value)),
        )


class StockMovementFilter(django_filters.FilterSet):
    movement_type = django_filters.ChoiceFilter(choices=MovementType.choices)
    medicine = django_filters.NumberFilter(field_name="batch__medicine")
    batch = django_filters.NumberFilter(field_name="batch_id")
    date_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")

    class Meta:
        model = StockMovement
        fields = []