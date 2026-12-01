from django.conf import settings
from django.db import models
from django.db.models import F, Q


class BranchStock(models.Model):
    branch = models.ForeignKey(
        "branches.Branch", on_delete=models.PROTECT, related_name="stocks"
    )
    batch = models.ForeignKey(
        "medicines.Batch", on_delete=models.PROTECT, related_name="branch_stocks"
    )
    quantity = models.IntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["batch__expiry_date", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["branch", "batch"], name="uniq_stock_per_branch_batch"
            ),
            models.CheckConstraint(
                name="stock_quantity_gte_0", condition=Q(quantity__gte=0)
            ),
        ]

    def __str__(self):
        return f"{self.branch.code} | {self.batch} | {self.quantity}"


class MovementType(models.TextChoices):
    STOCK_IN = "STOCK_IN", "Stock in"
    SALE = "SALE", "Sale"
    ADJUSTMENT = "ADJUSTMENT", "Adjustment"


class AppendOnlyQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise RuntimeError("Stock movements are append-only.")

    def delete(self):
        raise RuntimeError("Stock movements are append-only.")


class StockMovement(models.Model):
    branch = models.ForeignKey(
        "branches.Branch", on_delete=models.PROTECT, related_name="stock_movements"
    )
    batch = models.ForeignKey(
        "medicines.Batch", on_delete=models.PROTECT, related_name="stock_movements"
    )
    movement_type = models.CharField(max_length=20, choices=MovementType.choices)
    quantity_change = models.IntegerField()
    quantity_before = models.IntegerField()
    quantity_after = models.IntegerField()
    reason = models.CharField(max_length=255, blank=True)
    reference = models.CharField(max_length=100, blank=True)  # e.g. invoice number
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="stock_movements"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                name="movement_change_not_zero", condition=~Q(quantity_change=0)
            ),
            models.CheckConstraint(
                name="movement_balances_not_negative",
                condition=Q(quantity_before__gte=0, quantity_after__gte=0),
            ),
            models.CheckConstraint(
                name="movement_after_equals_before_plus_change",
                condition=Q(quantity_after=F("quantity_before") + F("quantity_change")),
            ),
            models.CheckConstraint(
                name="movement_sign_matches_type",
                condition=(
                    Q(movement_type="STOCK_IN", quantity_change__gt=0)
                    | Q(movement_type="SALE", quantity_change__lt=0)
                    | Q(movement_type="ADJUSTMENT")
                ),
            ),
        ]
        indexes = [
            models.Index(fields=["branch", "batch", "-created_at"]),
            models.Index(fields=["reference"]),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("Stock movements are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("Stock movements are append-only.")

    def __str__(self):
        return f"{self.movement_type} {self.quantity_change:+d} ({self.batch})"