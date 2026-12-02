from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.common.testing import (
    PharmacyFixtureMixin,
    client_for,
    make_batch,
    receive_stock,
)
from apps.inventory.models import BranchStock, MovementType, StockMovement


class StockInTests(PharmacyFixtureMixin, APITestCase):
    def test_branch_admin_receives_stock_in_own_branch(self):
        response = client_for(self.admin_a).post(
            "/api/inventory/stock/stock-in/",
            {"batch": self.batch.pk, "quantity": 10, "reason": "Delivery"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["movement_type"], MovementType.STOCK_IN)
        self.assertEqual(response.data["quantity_before"], 0)
        self.assertEqual(response.data["quantity_after"], 10)
        self.assertEqual(response.data["reason"], "Delivery")

        stock = BranchStock.objects.get(branch=self.branch_a, batch=self.batch)
        self.assertEqual(stock.quantity, 10)

    def test_second_stock_in_increments_and_records_ledger(self):
        receive_stock(self.branch_a, self.batch, 4, self.admin_a)

        response = client_for(self.admin_a).post(
            "/api/inventory/stock/stock-in/",
            {"batch": self.batch.pk, "quantity": 6},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["quantity_before"], 4)
        self.assertEqual(response.data["quantity_after"], 10)
        self.assertEqual(
            StockMovement.objects.filter(
                branch=self.branch_a, batch=self.batch
            ).count(),
            2,
        )

    def test_staff_cannot_receive_stock(self):
        response = client_for(self.staff_a).post(
            "/api/inventory/stock/stock-in/",
            {"batch": self.batch.pk, "quantity": 10},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_super_admin_must_specify_branch(self):
        response = client_for(self.super_admin).post(
            "/api/inventory/stock/stock-in/",
            {"batch": self.batch.pk, "quantity": 10},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("errors", response.data)

    def test_super_admin_can_receive_into_any_branch(self):
        response = client_for(self.super_admin).post(
            "/api/inventory/stock/stock-in/",
            {"batch": self.batch.pk, "branch": self.branch_b.pk, "quantity": 10},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            BranchStock.objects.filter(
                branch=self.branch_b, batch=self.batch, quantity=10
            ).exists()
        )

    def test_branch_admin_cannot_receive_into_other_branch(self):
        response = client_for(self.admin_a).post(
            "/api/inventory/stock/stock-in/",
            {"batch": self.batch.pk, "branch": self.branch_b.pk, "quantity": 10},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data["code"], "permission_denied")

    def test_cannot_receive_expired_batch(self):
        expired = make_batch(
            self.medicine, "EXPIRED", timezone.localdate() - timedelta(days=1)
        )

        response = client_for(self.admin_a).post(
            "/api/inventory/stock/stock-in/",
            {"batch": expired.pk, "quantity": 10},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_receive_into_inactive_branch(self):
        self.branch_b.is_active = False
        self.branch_b.save(update_fields=["is_active"])

        response = client_for(self.super_admin).post(
            "/api/inventory/stock/stock-in/",
            {"batch": self.batch.pk, "branch": self.branch_b.pk, "quantity": 10},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_receive_inactive_medicine(self):
        self.medicine.is_active = False
        self.medicine.save(update_fields=["is_active"])

        response = client_for(self.admin_a).post(
            "/api/inventory/stock/stock-in/",
            {"batch": self.batch.pk, "quantity": 10},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_quantity_must_be_positive(self):
        client = client_for(self.admin_a)

        for quantity in (0, -5):
            response = client.post(
                "/api/inventory/stock/stock-in/",
                {"batch": self.batch.pk, "quantity": quantity},
                format="json",
            )
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class StockAdjustTests(PharmacyFixtureMixin, APITestCase):
    def setUp(self):
        super().setUp()
        receive_stock(self.branch_a, self.batch, 10, self.admin_a)

    def test_positive_adjustment(self):
        response = client_for(self.admin_a).post(
            "/api/inventory/stock/adjust/",
            {"batch": self.batch.pk, "quantity_change": 5, "reason": "Recount"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["quantity_after"], 15)
        self.assertEqual(response.data["movement_type"], MovementType.ADJUSTMENT)

    def test_negative_adjustment(self):
        response = client_for(self.admin_a).post(
            "/api/inventory/stock/adjust/",
            {"batch": self.batch.pk, "quantity_change": -4, "reason": "Damaged"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["quantity_after"], 6)

    def test_reason_is_required(self):
        response = client_for(self.admin_a).post(
            "/api/inventory/stock/adjust/",
            {"batch": self.batch.pk, "quantity_change": 1},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_zero_change_is_rejected(self):
        response = client_for(self.admin_a).post(
            "/api/inventory/stock/adjust/",
            {"batch": self.batch.pk, "quantity_change": 0, "reason": "Noop"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_adjustment_below_zero_returns_409(self):
        response = client_for(self.admin_a).post(
            "/api/inventory/stock/adjust/",
            {"batch": self.batch.pk, "quantity_change": -11, "reason": "Loss"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["code"], "conflict")
        self.assertEqual(
            BranchStock.objects.get(branch=self.branch_a, batch=self.batch).quantity,
            10,
        )

    def test_staff_cannot_adjust(self):
        response = client_for(self.staff_a).post(
            "/api/inventory/stock/adjust/",
            {"batch": self.batch.pk, "quantity_change": 1, "reason": "X"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class InventoryReadTests(PharmacyFixtureMixin, APITestCase):
    def setUp(self):
        super().setUp()
        receive_stock(self.branch_a, self.batch, 10, self.admin_a)
        receive_stock(self.branch_b, self.batch, 7, self.admin_b)

    def test_staff_sees_only_own_branch_stock(self):
        response = client_for(self.staff_a).get("/api/inventory/stock/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["quantity"], 10)

    def test_branch_query_param_cannot_escape_stock_scope(self):
        response = client_for(self.staff_a).get(
            f"/api/inventory/stock/?branch={self.branch_b.pk}"
        )

        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["quantity"], 10)

    def test_super_admin_sees_all_stock_and_can_filter(self):
        client = client_for(self.super_admin)

        self.assertEqual(client.get("/api/inventory/stock/").data["count"], 2)
        narrowed = client.get(
            f"/api/inventory/stock/?branch={self.branch_b.pk}"
        )
        self.assertEqual(narrowed.data["count"], 1)
        self.assertEqual(narrowed.data["results"][0]["quantity"], 7)

    def test_staff_sees_only_own_branch_movements(self):
        response = client_for(self.staff_a).get("/api/inventory/movements/")

        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["branch"], self.branch_a.pk)

    def test_stock_is_read_only(self):
        stock = BranchStock.objects.get(branch=self.branch_a, batch=self.batch)
        client = client_for(self.admin_a)

        self.assertEqual(
            client.post("/api/inventory/stock/", {}, format="json").status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )
        self.assertEqual(
            client.put(
                f"/api/inventory/stock/{stock.pk}/", {}, format="json"
            ).status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )
        self.assertEqual(
            client.patch(
                f"/api/inventory/stock/{stock.pk}/", {}, format="json"
            ).status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )
        self.assertEqual(
            client.delete(f"/api/inventory/stock/{stock.pk}/").status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def test_movements_are_read_only(self):
        movement = StockMovement.objects.first()
        client = client_for(self.admin_a)

        self.assertEqual(
            client.delete(
                f"/api/inventory/movements/{movement.pk}/"
            ).status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )
        self.assertEqual(
            client.patch(
                f"/api/inventory/movements/{movement.pk}/",
                {"reason": "x"},
                format="json",
            ).status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def test_in_stock_and_expired_filters(self):
        empty_batch = make_batch(self.medicine, "EMPTY")
        BranchStock.objects.create(
            branch=self.branch_a, batch=empty_batch, quantity=0
        )
        expired_batch = make_batch(
            self.medicine, "EXPIRED", timezone.localdate() - timedelta(days=2)
        )
        receive_stock(self.branch_a, expired_batch, 3, self.admin_a)
        client = client_for(self.admin_a)

        in_stock = client.get("/api/inventory/stock/?in_stock=true")
        self.assertTrue(all(row["quantity"] > 0 for row in in_stock.data["results"]))

        expired = client.get("/api/inventory/stock/?expired=true")
        self.assertTrue(all(row["is_expired"] for row in expired.data["results"]))


class InventoryIntegrityTests(PharmacyFixtureMixin, APITestCase):
    def test_ledger_rows_cannot_be_updated_or_deleted(self):
        movement = receive_stock(self.branch_a, self.batch, 5, self.admin_a)

        movement.reason = "changed"
        with self.assertRaises(RuntimeError):
            movement.save()

        with self.assertRaises(RuntimeError):
            StockMovement.objects.filter(pk=movement.pk).update(reason="changed")

        with self.assertRaises(RuntimeError):
            StockMovement.objects.all().delete()

        with self.assertRaises(RuntimeError):
            movement.delete()

    def test_negative_stock_database_constraint(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                BranchStock.objects.create(
                    branch=self.branch_a, batch=self.batch, quantity=-1
                )

    def test_duplicate_branch_batch_database_constraint(self):
        BranchStock.objects.create(branch=self.branch_a, batch=self.batch, quantity=1)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                BranchStock.objects.create(
                    branch=self.branch_a, batch=self.batch, quantity=2
                )

    def test_ledger_database_constraints(self):
        def movement(**overrides):
            values = {
                "branch": self.branch_a,
                "batch": self.batch,
                "movement_type": MovementType.STOCK_IN,
                "quantity_change": 5,
                "quantity_before": 0,
                "quantity_after": 5,
                "created_by": self.admin_a,
            }
            values.update(overrides)
            return StockMovement(**values)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                movement(quantity_after=99).save()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                movement(quantity_change=0, quantity_after=0).save()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                movement(quantity_change=-5, quantity_after=-5).save()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                movement(quantity_before=-1).save()
