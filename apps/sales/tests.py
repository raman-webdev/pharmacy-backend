from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch

from django.db import connections
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

import apps.sales.services as sales_services
from apps.common.testing import (
    PharmacyFixtureMixin,
    client_for,
    make_batch,
    make_medicine,
    receive_stock,
)
from apps.inventory.models import BranchStock, MovementType, StockMovement
from apps.sales.models import Invoice, InvoiceItem
from apps.sales.services import SaleError


def invoice_payload(items, **extra):
    return {"items": items, **extra}


def post_invoice(client, items, key="key-1", **extra):
    return client.post(
        "/api/invoices/",
        invoice_payload(items, **extra),
        format="json",
        HTTP_IDEMPOTENCY_KEY=key,
    )


class BillingTests(PharmacyFixtureMixin, APITestCase):
    def setUp(self):
        super().setUp()
        receive_stock(self.branch_a, self.batch, 10, self.admin_a)

    def test_create_invoice_deducts_stock_and_computes_totals(self):
        response = post_invoice(
            client_for(self.staff_a),
            [{"medicine": self.medicine.pk, "quantity": 2}],
            discount="2.00",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(response.data["subtotal"]), Decimal("20.00"))
        self.assertEqual(Decimal(response.data["discount"]), Decimal("2.00"))
        self.assertEqual(Decimal(response.data["total"]), Decimal("18.00"))
        self.assertEqual(Decimal(response.data["items"][0]["unit_price"]), Decimal("10.00"))
        self.assertEqual(Decimal(response.data["items"][0]["line_total"]), Decimal("20.00"))
        self.assertTrue(response.data["invoice_number"].startswith("AAA-"))

        stock = BranchStock.objects.get(branch=self.branch_a, batch=self.batch)
        self.assertEqual(stock.quantity, 8)

        movement = StockMovement.objects.get(
            movement_type=MovementType.SALE, reference=response.data["invoice_number"]
        )
        self.assertEqual(movement.quantity_change, -2)
        self.assertEqual(movement.quantity_before, 10)
        self.assertEqual(movement.quantity_after, 8)
        self.assertEqual(movement.created_by, self.staff_a)

    def test_client_supplied_price_is_ignored(self):
        response = post_invoice(
            client_for(self.staff_a),
            [
                {
                    "medicine": self.medicine.pk,
                    "quantity": 1,
                    "unit_price": "0.01",
                    "line_total": "0.01",
                }
            ],
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(response.data["total"]), Decimal("10.00"))

    def test_discount_cannot_exceed_subtotal(self):
        response = post_invoice(
            client_for(self.staff_a),
            [{"medicine": self.medicine.pk, "quantity": 1}],
            discount="11.00",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Invoice.objects.count(), 0)
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_a, batch=self.batch).quantity,
            10,
        )

    def test_idempotency_key_is_required(self):
        response = client_for(self.staff_a).post(
            "/api/invoices/",
            invoice_payload([{"medicine": self.medicine.pk, "quantity": 1}]),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Idempotency-Key", response.data["errors"])

    def test_idempotent_retry_returns_original_and_deducts_once(self):
        client = client_for(self.staff_a)
        items = [{"medicine": self.medicine.pk, "quantity": 3}]

        first = post_invoice(client, items, key="dup-key")
        second = post_invoice(client, items, key="dup-key")

        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(first.data["id"], second.data["id"])
        self.assertEqual(Invoice.objects.count(), 1)
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_a, batch=self.batch).quantity,
            7,
        )
        self.assertEqual(
            StockMovement.objects.filter(movement_type=MovementType.SALE).count(), 1
        )

    def test_different_key_creates_a_second_invoice(self):
        client = client_for(self.staff_a)
        items = [{"medicine": self.medicine.pk, "quantity": 1}]

        first = post_invoice(client, items, key="key-one")
        second = post_invoice(client, items, key="key-two")

        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_201_CREATED)
        self.assertNotEqual(first.data["id"], second.data["id"])
        self.assertEqual(Invoice.objects.count(), 2)

    def test_multiple_lines_are_summed(self):
        other = make_medicine("Amoxicillin", self.category, "25.00")
        other_batch = make_batch(other, "AMOX-1")
        receive_stock(self.branch_a, other_batch, 5, self.admin_a)

        response = post_invoice(
            client_for(self.staff_a),
            [
                {"medicine": self.medicine.pk, "quantity": 2},
                {"medicine": other.pk, "quantity": 1},
            ],
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(response.data["subtotal"]), Decimal("45.00"))
        self.assertEqual(len(response.data["items"]), 2)

    def test_duplicate_medicine_lines_are_rejected(self):
        response = post_invoice(
            client_for(self.staff_a),
            [
                {"medicine": self.medicine.pk, "quantity": 1},
                {"medicine": self.medicine.pk, "quantity": 2},
            ],
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Invoice.objects.count(), 0)

    def test_insufficient_stock_returns_409_and_changes_nothing(self):
        response = post_invoice(
            client_for(self.staff_a),
            [{"medicine": self.medicine.pk, "quantity": 11}],
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Invoice.objects.count(), 0)
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_a, batch=self.batch).quantity,
            10,
        )

    def test_missing_stock_row_returns_409(self):
        empty_medicine = make_medicine("NoStock", self.category, "3.00")
        make_batch(empty_medicine, "NONE")

        response = post_invoice(
            client_for(self.staff_a),
            [{"medicine": empty_medicine.pk, "quantity": 1}],
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_partial_failure_rolls_back_the_whole_sale(self):
        other = make_medicine("Amoxicillin", self.category, "25.00")
        other_batch = make_batch(other, "AMOX-1")
        receive_stock(self.branch_a, other_batch, 5, self.admin_a)

        real_change_stock = sales_services.change_stock
        calls = {"count": 0}

        def flaky_change_stock(**kwargs):
            calls["count"] += 1
            if calls["count"] == 2:
                raise SaleError("simulated failure on the second line")
            return real_change_stock(**kwargs)

        with patch.object(
            sales_services, "change_stock", side_effect=flaky_change_stock
        ):
            response = post_invoice(
                client_for(self.staff_a),
                [
                    {"medicine": self.medicine.pk, "quantity": 2},
                    {"medicine": other.pk, "quantity": 1},
                ],
            )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Invoice.objects.count(), 0)
        self.assertEqual(InvoiceItem.objects.count(), 0)
        self.assertEqual(
            StockMovement.objects.filter(movement_type=MovementType.SALE).count(), 0
        )
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_a, batch=self.batch).quantity,
            10,
        )
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_a, batch=other_batch).quantity,
            5,
        )

    def test_inactive_medicine_cannot_be_sold(self):
        self.medicine.is_active = False
        self.medicine.save(update_fields=["is_active"])

        response = post_invoice(
            client_for(self.staff_a),
            [{"medicine": self.medicine.pk, "quantity": 1}],
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Invoice.objects.count(), 0)

    def test_expired_batches_are_never_sold(self):
        today = timezone.localdate()
        expired = make_batch(self.medicine, "EXPIRED", today - timedelta(days=1))
        receive_stock(self.branch_a, expired, 5, self.admin_a)

        response = post_invoice(
            client_for(self.staff_a),
            [{"medicine": self.medicine.pk, "quantity": 12}],
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_a, batch=expired).quantity, 5
        )

    def test_expired_batches_are_skipped_when_fresh_stock_exists(self):
        today = timezone.localdate()
        expired = make_batch(self.medicine, "EXPIRED", today - timedelta(days=1))
        receive_stock(self.branch_a, expired, 5, self.admin_a)

        response = post_invoice(
            client_for(self.staff_a),
            [{"medicine": self.medicine.pk, "quantity": 2}],
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["items"][0]["batch"], self.batch.pk)
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_a, batch=expired).quantity, 5
        )

    def test_fefo_allocates_earliest_expiry_first(self):
        today = timezone.localdate()
        early = make_batch(self.medicine, "EARLY", today + timedelta(days=5))
        late = make_batch(self.medicine, "LATE", today + timedelta(days=200))
        receive_stock(self.branch_a, early, 3, self.admin_a)
        receive_stock(self.branch_a, late, 10, self.admin_a)

        response = post_invoice(
            client_for(self.staff_a),
            [{"medicine": self.medicine.pk, "quantity": 5}],
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        allocations = [
            (item["batch"], item["quantity"]) for item in response.data["items"]
        ]
        self.assertEqual(allocations, [(early.pk, 3), (late.pk, 2)])
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_a, batch=early).quantity, 0
        )
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_a, batch=late).quantity, 8
        )

    def test_invoices_are_branch_scoped(self):
        first = post_invoice(
            client_for(self.staff_a),
            [{"medicine": self.medicine.pk, "quantity": 1}],
            key="branch-a",
        )
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)

        self.assertEqual(
            client_for(self.staff_a).get("/api/invoices/").data["count"], 1
        )
        self.assertEqual(
            client_for(self.staff_b).get("/api/invoices/").data["count"], 0
        )
        self.assertEqual(
            client_for(self.super_admin).get("/api/invoices/").data["count"], 1
        )

    def test_non_super_admin_cannot_sell_from_other_branch(self):
        response = post_invoice(
            client_for(self.staff_a),
            [{"medicine": self.medicine.pk, "quantity": 1}],
            branch=self.branch_b.pk,
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_super_admin_must_specify_branch_to_sell(self):
        response = post_invoice(
            client_for(self.super_admin),
            [{"medicine": self.medicine.pk, "quantity": 1}],
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_super_admin_can_sell_from_any_branch(self):
        receive_stock(self.branch_b, self.batch, 4, self.admin_b)

        response = post_invoice(
            client_for(self.super_admin),
            [{"medicine": self.medicine.pk, "quantity": 2}],
            branch=self.branch_b.pk,
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["branch"], self.branch_b.pk)
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_b, batch=self.batch).quantity,
            2,
        )

    def test_invoices_are_immutable(self):
        created = post_invoice(
            client_for(self.staff_a),
            [{"medicine": self.medicine.pk, "quantity": 1}],
        )
        client = client_for(self.staff_a)
        url = f"/api/invoices/{created.data['id']}/"

        self.assertEqual(
            client.patch(url, {"discount": "0.00"}, format="json").status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )
        self.assertEqual(
            client.delete(url).status_code, status.HTTP_405_METHOD_NOT_ALLOWED
        )
        self.assertEqual(
            client.put(url, {}, format="json").status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )


class ConcurrentSaleTests(PharmacyFixtureMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        receive_stock(self.branch_a, self.batch, 10, self.admin_a)

    def _sell(self, user_id, quantity, key, barrier):
        client = APIClient()
        try:
            from apps.accounts.models import User

            user = User.objects.get(pk=user_id)
            client.force_authenticate(user=user)
            barrier.wait(timeout=10)
            response = client.post(
                "/api/invoices/",
                invoice_payload(
                    [{"medicine": self.medicine_id, "quantity": quantity}]
                ),
                format="json",
                HTTP_IDEMPOTENCY_KEY=key,
            )
            return response.status_code
        finally:
            connections.close_all()

    def test_parallel_sales_cannot_oversell(self):
        self.medicine_id = self.medicine.pk
        barrier = Barrier(2)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(
                    self._sell, self.staff_a.pk, 7, f"race-{index}", barrier
                )
                for index in range(2)
            ]
            statuses = sorted(future.result(timeout=30) for future in futures)

        self.assertEqual(
            statuses, sorted([status.HTTP_201_CREATED, status.HTTP_409_CONFLICT])
        )
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_a, batch=self.batch).quantity,
            3,
        )
        self.assertEqual(Invoice.objects.count(), 1)
        self.assertEqual(
            StockMovement.objects.filter(movement_type=MovementType.SALE).count(), 1
        )

    def test_same_idempotency_key_in_parallel_deducts_once(self):
        self.medicine_id = self.medicine.pk
        barrier = Barrier(2)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(self._sell, self.staff_a.pk, 3, "same-key", barrier)
                for _ in range(2)
            ]
            statuses = sorted(future.result(timeout=30) for future in futures)

        self.assertEqual(
            statuses, sorted([status.HTTP_201_CREATED, status.HTTP_200_OK])
        )
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_a, batch=self.batch).quantity,
            7,
        )
        self.assertEqual(Invoice.objects.count(), 1)
        self.assertEqual(
            StockMovement.objects.filter(movement_type=MovementType.SALE).count(), 1
        )
