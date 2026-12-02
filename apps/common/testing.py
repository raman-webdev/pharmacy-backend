"""Shared fixtures used by the automated test suite."""

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.branches.models import Branch
from apps.inventory.models import MovementType
from apps.inventory.services import change_stock
from apps.medicines.models import Batch, Category, Medicine

PASSWORD = "S3curePass!23"


def make_branch(code="MAIN", name=None, is_active=True):
    return Branch.objects.create(
        name=name or f"{code} Branch",
        code=code,
        is_active=is_active,
    )


def make_user(email, role=Role.STAFF, branch=None, password=PASSWORD, is_active=True):
    return User.objects.create_user(
        email=email,
        password=password,
        role=role,
        branch=branch,
        is_active=is_active,
    )


def make_category(name="Painkillers"):
    return Category.objects.create(name=name)


def make_medicine(name="Paracetamol", category=None, price="10.00", is_active=True):
    return Medicine.objects.create(
        name=name,
        category=category or make_category(name=f"{name} category"),
        price=Decimal(str(price)),
        is_active=is_active,
    )


def make_batch(medicine, batch_number="B1", expiry_date=None):
    return Batch.objects.create(
        medicine=medicine,
        batch_number=batch_number,
        expiry_date=expiry_date or timezone.localdate() + timedelta(days=365),
    )


def receive_stock(branch, batch, quantity, user, reason="Initial stock"):
    return change_stock(
        branch_id=branch.pk,
        batch_id=batch.pk,
        change=quantity,
        movement_type=MovementType.STOCK_IN,
        user=user,
        reason=reason,
    )


def client_for(user=None):
    client = APIClient()
    if user is not None:
        client.force_authenticate(user=user)
    return client


def login(client, email, password=PASSWORD):
    return client.post(
        "/api/auth/login/",
        {"email": email, "password": password},
        format="json",
    )


class PharmacyFixtureMixin:
    """Two branches with one user of each role, plus a small catalog."""

    def setUp(self):
        super().setUp()
        self.branch_a = make_branch("AAA", "Alpha")
        self.branch_b = make_branch("BBB", "Beta")

        self.super_admin = make_user("super@example.com", Role.SUPER_ADMIN)
        self.admin_a = make_user("admin.a@example.com", Role.BRANCH_ADMIN, self.branch_a)
        self.admin_b = make_user("admin.b@example.com", Role.BRANCH_ADMIN, self.branch_b)
        self.staff_a = make_user("staff.a@example.com", Role.STAFF, self.branch_a)
        self.staff_b = make_user("staff.b@example.com", Role.STAFF, self.branch_b)

        self.category = make_category()
        self.medicine = make_medicine("Paracetamol", self.category, "10.00")
        self.batch = make_batch(self.medicine, "PARA-1")
