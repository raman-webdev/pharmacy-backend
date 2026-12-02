import uuid
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.inventory.models import BranchStock, MovementType
from apps.inventory.services import InsufficientStock, change_stock
from apps.medicines.models import Medicine

from .models import Invoice, InvoiceItem

MONEY = Decimal("0.01")


class SaleError(Exception):
    """A sale rule was violated (maps to HTTP 400)."""


@dataclass
class _Line:
    medicine: Medicine
    batch_id: int
    quantity: int
    unit_price: Decimal

    @property
    def line_total(self):
        return (self.unit_price * self.quantity).quantize(MONEY)


def _load(pk):
    return (
        Invoice.objects.select_related("branch", "created_by")
        .prefetch_related("items__medicine", "items__batch")
        .get(pk=pk)
    )


def _find(user, key):
    return Invoice.objects.filter(created_by=user, idempotency_key=key).first()


def create_invoice(*, user, branch, items, idempotency_key,
                   customer_name="", customer_phone="", discount=Decimal("0.00")):
    """
    Create an invoice and deduct stock, all-or-nothing.
    Returns (invoice, created). `created` is False when the idempotency key
    was already used, in which case the original invoice is returned and
    no stock is touched.
    """
    existing = _find(user, idempotency_key)
    if existing:
        return _load(existing.pk), False

    try:
        with transaction.atomic():
            invoice = _build_invoice(
                user=user, branch=branch, items=items,
                idempotency_key=idempotency_key,
                customer_name=customer_name, customer_phone=customer_phone,
                discount=discount,
            )
    except IntegrityError:
        # Lost a race on the idempotency key: the other request committed first.
        existing = _find(user, idempotency_key)
        if existing is None:
            raise
        return _load(existing.pk), False

    return _load(invoice.pk), True


def _build_invoice(*, user, branch, items, idempotency_key,
                   customer_name, customer_phone, discount):
    # 1. Claim the idempotency key FIRST. A concurrent duplicate blocks here on the
    #    unique index until we commit, then fails with IntegrityError (handled above).
    invoice = Invoice.objects.create(
        invoice_number=uuid.uuid4().hex,  # placeholder, replaced below
        branch=branch,
        created_by=user,
        idempotency_key=idempotency_key,
        customer_name=customer_name,
        customer_phone=customer_phone,
        subtotal=Decimal("0.00"),
        discount=Decimal("0.00"),
        total=Decimal("0.00"),
    )

    requested = {}
    for item in items:
        requested[item["medicine"].pk] = item["quantity"]

    medicines = Medicine.objects.in_bulk(requested.keys())
    for med in medicines.values():
        if not med.is_active:
            raise SaleError(f"Medicine '{med.name}' is inactive.")
    if len(medicines) != len(requested):
        raise SaleError("One or more medicines no longer exist.")

    # 2. Lock every stock row we might touch, in ONE query with a fixed global order
    #    (expiry_date, id). Locks are taken in that order by every sale, so two sales
    #    cannot deadlock. Rows are re-checked after any wait (READ COMMITTED), so we
    #    always see the latest committed quantity.
    today = timezone.localdate()
    stocks = list(
        BranchStock.objects.select_for_update(of=("self",))
        .select_related("batch")
        .filter(
            branch=branch,
            batch__medicine_id__in=requested.keys(),
            batch__expiry_date__gte=today,
            quantity__gt=0,
        )
        .order_by("batch__expiry_date", "id")
    )
    by_medicine = defaultdict(list)
    for stock in stocks:
        by_medicine[stock.batch.medicine_id].append(stock)

    # 3. FEFO allocation: earliest-expiring batch first.
    lines = []
    for med_id in sorted(requested):
        med = medicines[med_id]
        remaining = requested[med_id]
        for stock in by_medicine.get(med_id, []):
            take = min(remaining, stock.quantity)
            lines.append(_Line(med, stock.batch_id, take, med.price))
            remaining -= take
            if remaining == 0:
                break
        if remaining:
            available = sum(s.quantity for s in by_medicine.get(med_id, []))
            raise InsufficientStock(
                f"Insufficient stock for '{med.name}': {available} available "
                f"(expired batches excluded), {requested[med_id]} requested."
            )

    # 4. Money is computed on the server only.
    subtotal = sum((line.line_total for line in lines), Decimal("0.00"))
    discount = discount.quantize(MONEY)
    if discount > subtotal:
        raise SaleError(
            f"Discount ({discount}) cannot exceed the subtotal ({subtotal})."
        )

    invoice.invoice_number = f"{branch.code}-{invoice.pk:08d}"
    invoice.subtotal = subtotal
    invoice.discount = discount
    invoice.total = subtotal - discount
    invoice.save(update_fields=["invoice_number", "subtotal", "discount", "total"])

    InvoiceItem.objects.bulk_create(
        [
            InvoiceItem(
                invoice=invoice,
                medicine=line.medicine,
                batch_id=line.batch_id,
                quantity=line.quantity,
                unit_price=line.unit_price,
                line_total=line.line_total,
            )
            for line in lines
        ]
    )

    # 5. Deduct through the single audited code path (savepoint inside our atomic block).
    for line in lines:
        change_stock(
            branch_id=branch.pk,
            batch_id=line.batch_id,
            change=-line.quantity,
            movement_type=MovementType.SALE,
            user=user,
            reason=f"Sale {invoice.invoice_number}",
            reference=invoice.invoice_number,
        )

    return invoice