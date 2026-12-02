from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.common.testing import (
    PharmacyFixtureMixin,
    client_for,
    make_batch,
    make_category,
    make_medicine,
    receive_stock,
)
from apps.medicines.models import Batch, Category, Medicine


class MedicineCRUDTests(PharmacyFixtureMixin, APITestCase):
    def test_staff_can_read_but_not_create_medicine(self):
        client = client_for(self.staff_a)

        self.assertEqual(client.get("/api/medicines/").status_code, status.HTTP_200_OK)
        response = client.post(
            "/api/medicines/",
            {"name": "Ibuprofen", "category": self.category.pk, "price": "5.00"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_branch_admin_cannot_create_medicine(self):
        response = client_for(self.admin_a).post(
            "/api/medicines/",
            {"name": "Ibuprofen", "category": self.category.pk, "price": "5.00"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_super_admin_creates_medicine(self):
        response = client_for(self.super_admin).post(
            "/api/medicines/",
            {
                "name": "Ibuprofen",
                "category": self.category.pk,
                "price": "5.50",
                "generic_name": "Ibuprofen",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(Medicine.objects.filter(name="Ibuprofen").exists())

    def test_price_must_be_positive(self):
        response = client_for(self.super_admin).post(
            "/api/medicines/",
            {"name": "Free", "category": self.category.pk, "price": "0.00"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("errors", response.data)

    def test_duplicate_name_is_case_insensitive(self):
        response = client_for(self.super_admin).post(
            "/api/medicines/",
            {"name": "paracetamol", "category": self.category.pk, "price": "9.00"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete_soft_deactivates_medicine(self):
        response = client_for(self.super_admin).delete(
            f"/api/medicines/{self.medicine.pk}/"
        )

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.medicine.refresh_from_db()
        self.assertFalse(self.medicine.is_active)
        self.assertTrue(Medicine.objects.filter(pk=self.medicine.pk).exists())

    def test_soft_deleted_medicine_hidden_from_staff(self):
        self.medicine.is_active = False
        self.medicine.save(update_fields=["is_active"])

        self.assertEqual(
            client_for(self.staff_a)
            .get(f"/api/medicines/{self.medicine.pk}/")
            .status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            client_for(self.super_admin)
            .get(f"/api/medicines/{self.medicine.pk}/")
            .status_code,
            status.HTTP_200_OK,
        )

    def test_medicine_can_be_restored(self):
        self.medicine.is_active = False
        self.medicine.save(update_fields=["is_active"])

        response = client_for(self.super_admin).patch(
            f"/api/medicines/{self.medicine.pk}/", {"is_active": True}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.medicine.refresh_from_db()
        self.assertTrue(self.medicine.is_active)

    def test_protected_category_delete_returns_409(self):
        response = client_for(self.super_admin).delete(
            f"/api/categories/{self.category.pk}/"
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["code"], "conflict")
        self.assertEqual(set(response.data), {"status_code", "code", "detail"})

    def test_price_range_and_search_filters(self):
        make_medicine("Amoxicillin", self.category, "25.00")
        make_medicine("Cheap", self.category, "1.00")
        client = client_for(self.staff_a)

        cheap = client.get("/api/medicines/?max_price=10")
        self.assertEqual(cheap.data["count"], 2)

        search = client.get("/api/medicines/?search=amoxi")
        self.assertEqual(search.data["count"], 1)
        self.assertEqual(search.data["results"][0]["name"], "Amoxicillin")

    def test_pagination_page_size_is_capped(self):
        for index in range(105):
            make_medicine(f"Medicine {index}", self.category, "2.00")

        response = client_for(self.super_admin).get("/api/medicines/?page_size=500")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["results"]), 100)

    def test_database_constraints(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Medicine.objects.create(
                    name="Negative", category=self.category, price=Decimal("-1.00")
                )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Medicine.objects.create(
                    name="PARACETAMOL", category=self.category, price=Decimal("1.00")
                )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Category.objects.create(name=self.category.name.lower())


class MedicineStockAggregateTests(PharmacyFixtureMixin, APITestCase):
    def setUp(self):
        super().setUp()
        today = timezone.localdate()
        self.expiring = make_batch(
            self.medicine, "EXPIRING", today + timedelta(days=10)
        )
        self.later = make_batch(
            self.medicine, "LATER", today + timedelta(days=100)
        )
        self.expired = make_batch(
            self.medicine, "EXPIRED", today - timedelta(days=1)
        )
        receive_stock(self.branch_a, self.expiring, 5, self.admin_a)
        receive_stock(self.branch_a, self.later, 7, self.admin_a)
        receive_stock(self.branch_a, self.expired, 3, self.admin_a)

        self.branch_b_batch = make_batch(
            self.medicine, "BRANCH-B", today + timedelta(days=200)
        )
        receive_stock(self.branch_b, self.branch_b_batch, 100, self.admin_b)

    def _medicine(self, client, **params):
        url = f"/api/medicines/{self.medicine.pk}/"
        if params:
            url += "?" + "&".join(f"{key}={value}" for key, value in params.items())
        return client.get(url)

    def test_totals_are_scoped_to_users_branch(self):
        response = self._medicine(client_for(self.staff_a))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["total_quantity"], 15)
        self.assertEqual(response.data["expired_quantity"], 3)
        self.assertEqual(
            response.data["earliest_expiry"],
            str(timezone.localdate() + timedelta(days=10)),
        )

    def test_branch_query_param_cannot_escape_for_staff(self):
        response = self._medicine(
            client_for(self.staff_a), branch=self.branch_b.pk
        )

        self.assertEqual(response.data["total_quantity"], 15)

    def test_super_admin_totals_across_all_branches(self):
        response = self._medicine(client_for(self.super_admin))

        self.assertEqual(response.data["total_quantity"], 115)
        self.assertEqual(response.data["expired_quantity"], 3)

    def test_super_admin_can_narrow_with_branch(self):
        response = self._medicine(
            client_for(self.super_admin), branch=self.branch_a.pk
        )

        self.assertEqual(response.data["total_quantity"], 15)
        self.assertEqual(response.data["expired_quantity"], 3)

    def test_invalid_branch_query_is_rejected(self):
        response = self._medicine(client_for(self.super_admin), branch="abc")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class BatchTests(PharmacyFixtureMixin, APITestCase):
    def test_batch_number_is_uppercased(self):
        response = client_for(self.admin_a).post(
            "/api/batches/",
            {
                "medicine": self.medicine.pk,
                "batch_number": "abc-9",
                "expiry_date": str(timezone.localdate() + timedelta(days=30)),
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["batch_number"], "ABC-9")

    def test_expiry_must_be_in_future(self):
        response = client_for(self.admin_a).post(
            "/api/batches/",
            {
                "medicine": self.medicine.pk,
                "batch_number": "OLD",
                "expiry_date": str(timezone.localdate() - timedelta(days=1)),
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_duplicate_batch_number_per_medicine_rejected(self):
        response = client_for(self.admin_a).post(
            "/api/batches/",
            {
                "medicine": self.medicine.pk,
                "batch_number": self.batch.batch_number,
                "expiry_date": str(timezone.localdate() + timedelta(days=30)),
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_same_batch_number_allowed_for_different_medicine(self):
        other = make_medicine("Amoxicillin", self.category, "20.00")

        response = client_for(self.admin_a).post(
            "/api/batches/",
            {
                "medicine": other.pk,
                "batch_number": self.batch.batch_number,
                "expiry_date": str(timezone.localdate() + timedelta(days=30)),
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_batches_are_ordered_by_expiry(self):
        today = timezone.localdate()
        later = make_batch(self.medicine, "LATER", today + timedelta(days=100))
        sooner = make_batch(self.medicine, "SOONER", today + timedelta(days=5))

        response = client_for(self.staff_a).get("/api/batches/")

        ids = [row["id"] for row in response.data["results"]]
        self.assertLess(ids.index(sooner.pk), ids.index(later.pk))

    def test_expired_and_expiring_filters(self):
        today = timezone.localdate()
        make_batch(self.medicine, "EXPIRED", today - timedelta(days=1))
        make_batch(self.medicine, "SOON", today + timedelta(days=3))
        client = client_for(self.staff_a)

        expired = client.get("/api/batches/?expired=true")
        self.assertTrue(all(row["is_expired"] for row in expired.data["results"]))

        expiring = client.get("/api/batches/?expiring_within=7")
        self.assertTrue(
            all(not row["is_expired"] for row in expiring.data["results"])
        )

    def test_branch_admin_can_create_but_not_modify_batch(self):
        client = client_for(self.admin_a)
        payload = {
            "medicine": self.medicine.pk,
            "batch_number": "NEW",
            "expiry_date": str(timezone.localdate() + timedelta(days=30)),
        }

        created = client.post("/api/batches/", payload, format="json")
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)

        self.assertEqual(
            client.patch(
                f"/api/batches/{created.data['id']}/",
                {"batch_number": "CHANGED"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            client.delete(f"/api/batches/{created.data['id']}/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_staff_cannot_create_batch(self):
        response = client_for(self.staff_a).post(
            "/api/batches/",
            {
                "medicine": self.medicine.pk,
                "batch_number": "STAFF",
                "expiry_date": str(timezone.localdate() + timedelta(days=30)),
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_cannot_create_batch_for_inactive_medicine(self):
        self.medicine.is_active = False
        self.medicine.save(update_fields=["is_active"])

        response = client_for(self.super_admin).post(
            "/api/batches/",
            {
                "medicine": self.medicine.pk,
                "batch_number": "INACTIVE",
                "expiry_date": str(timezone.localdate() + timedelta(days=30)),
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_inactive_medicine_batches_hidden_from_staff(self):
        self.medicine.is_active = False
        self.medicine.save(update_fields=["is_active"])

        self.assertEqual(
            client_for(self.staff_a).get("/api/batches/").data["count"], 0
        )
        self.assertEqual(
            client_for(self.super_admin).get("/api/batches/").data["count"], 1
        )

    def test_protected_batch_delete_returns_409(self):
        receive_stock(self.branch_a, self.batch, 1, self.admin_a)

        response = client_for(self.super_admin).delete(
            f"/api/batches/{self.batch.pk}/"
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["code"], "conflict")

    def test_unused_batch_can_be_deleted(self):
        response = client_for(self.super_admin).delete(
            f"/api/batches/{self.batch.pk}/"
        )

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Batch.objects.filter(pk=self.batch.pk).exists())

    def test_duplicate_batch_database_constraint(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Batch.objects.create(
                    medicine=self.medicine,
                    batch_number=self.batch.batch_number,
                    expiry_date=timezone.localdate() + timedelta(days=30),
                )
