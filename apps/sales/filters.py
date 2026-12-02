import django_filters

from .models import Invoice


class InvoiceFilter(django_filters.FilterSet):
    date_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")
    min_total = django_filters.NumberFilter(field_name="total", lookup_expr="gte")
    max_total = django_filters.NumberFilter(field_name="total", lookup_expr="lte")
    created_by = django_filters.NumberFilter(field_name="created_by_id")

    class Meta:
        model = Invoice
        fields = []