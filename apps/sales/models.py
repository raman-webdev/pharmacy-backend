from django.conf import settings
from django.db import models
from django.db.models import DecimalField, ExpressionWrapper, F, Q


class Invoice(models.Model):
    invoice_number = models.CharField(max_length=40, unique=True)
    branch = models.ForeignKey(
        "branches.Branch", on_delete=models.PROTECT, related_name="invoices"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="invoices"
    )
    idempotency_key = models.CharField(max_length=64)
    customer_name = models.CharField(max_length=150, blank=True)
    customer_phone = models.CharField(max_length=30, blank=True)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["created_by", "idempotency_key"],
                name="uniq_invoice_idempotency_key",
            ),
            models.CheckConstraint(
                name="invoice_subtotal_gte_0", condition=Q(subtotal__gte=0)
            ),
            models.CheckConstraint(
                name="invoice_discount_gte_0", condition=Q(discount__gte=0)
            ),
            models.CheckConstraint(
                name="invoice_discount_lte_subtotal",
                condition=Q(discount__lte=F("subtotal")),
            ),
            models.CheckConstraint(
                name="invoice_total_equals_subtotal_minus_discount",
                condition=Q(total=F("subtotal") - F("discount")),
            ),
        ]
        indexes = [models.Index(fields=["branch", "-created_at"])]

    def __str__(self):
        return self.invoice_number


class InvoiceItem(models.Model):
    invoice = models.ForeignKey(
        Invoice, on_delete=models.CASCADE, related_name="items"
    )
    medicine = models.ForeignKey(
        "medicines.Medicine", on_delete=models.PROTECT, related_name="invoice_items"
    )
    batch = models.ForeignKey(
        "medicines.Batch", on_delete=models.PROTECT, related_name="invoice_items"
    )
    quantity = models.IntegerField()
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)  # snapshot
    line_total = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["invoice", "batch"], name="uniq_invoice_item_batch"
            ),
            models.CheckConstraint(
                name="invoice_item_quantity_gt_0", condition=Q(quantity__gt=0)
            ),
            models.CheckConstraint(
                name="invoice_item_unit_price_gt_0", condition=Q(unit_price__gt=0)
            ),
            models.CheckConstraint(
                name="invoice_item_line_total_correct",
                condition=Q(
                    line_total=ExpressionWrapper(
                        F("quantity") * F("unit_price"),
                        output_field=DecimalField(max_digits=12, decimal_places=2),
                    )
                ),
            ),
        ]

    def __str__(self):
        return f"{self.invoice.invoice_number}: {self.medicine} x{self.quantity}"