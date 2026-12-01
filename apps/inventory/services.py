from django.db import transaction

from .models import BranchStock, StockMovement


class StockError(Exception):
    """Base class for stock rule violations."""


class InsufficientStock(StockError):
    pass


@transaction.atomic
def change_stock(*, branch_id, batch_id, change, movement_type, user,
                 reason="", reference=""):
    """
    Apply a stock change and record it in the ledger, atomically.

    The BranchStock row is locked with SELECT ... FOR UPDATE, so concurrent
    callers for the same branch+batch are serialised: the second one waits,
    then sees the updated quantity. If anything fails, the whole transaction
    (stock update and ledger row) rolls back.
    """
    if change == 0:
        raise StockError("Quantity change cannot be zero.")

    if change > 0:
        # Make sure the row exists (safe under races thanks to the unique constraint).
        BranchStock.objects.get_or_create(branch_id=branch_id, batch_id=batch_id)

    try:
        stock = BranchStock.objects.select_for_update().get(
            branch_id=branch_id, batch_id=batch_id
        )
    except BranchStock.DoesNotExist:
        raise InsufficientStock("This batch has no stock in this branch.")

    before = stock.quantity
    after = before + change
    if after < 0:
        raise InsufficientStock(
            f"Insufficient stock: {before} available, {abs(change)} requested."
        )

    stock.quantity = after
    stock.save(update_fields=["quantity", "updated_at"])

    return StockMovement.objects.create(
        branch_id=branch_id,
        batch_id=batch_id,
        movement_type=movement_type,
        quantity_change=change,
        quantity_before=before,
        quantity_after=after,
        reason=reason,
        reference=reference,
        created_by=user,
    )