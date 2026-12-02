from rest_framework import status
from rest_framework.test import APITestCase

from apps.branches.models import Branch
from apps.common.testing import PharmacyFixtureMixin, client_for


class BranchAccessTests(PharmacyFixtureMixin, APITestCase):
    def test_staff_sees_only_own_branch(self):
        response = client_for(self.staff_a).get("/api/branches/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], self.branch_a.pk)

    def test_branch_admin_sees_only_own_branch(self):
        response = client_for(self.admin_a).get("/api/branches/")

        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], self.branch_a.pk)

    def test_super_admin_sees_all_branches(self):
        response = client_for(self.super_admin).get("/api/branches/")

        self.assertEqual(response.data["count"], 2)

    def test_other_branch_detail_is_404(self):
        response = client_for(self.admin_a).get(
            f"/api/branches/{self.branch_b.pk}/"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_branch_query_param_cannot_escape_scope(self):
        response = client_for(self.admin_a).get(
            f"/api/branches/?branch={self.branch_b.pk}"
        )

        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], self.branch_a.pk)

    def test_staff_cannot_create_branch(self):
        response = client_for(self.staff_a).post(
            "/api/branches/", {"name": "New", "code": "NEW"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_branch_admin_cannot_create_branch(self):
        response = client_for(self.admin_a).post(
            "/api/branches/", {"name": "New", "code": "NEW"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_super_admin_creates_branch_and_code_is_uppercased(self):
        response = client_for(self.super_admin).post(
            "/api/branches/",
            {"name": "Gamma", "code": "gam", "address": "1 Road"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["code"], "GAM")
        self.assertTrue(Branch.objects.filter(code="GAM").exists())

    def test_duplicate_branch_code_is_rejected(self):
        response = client_for(self.super_admin).post(
            "/api/branches/", {"name": "Duplicate", "code": "aaa"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("errors", response.data)

    def test_delete_soft_deactivates_branch(self):
        response = client_for(self.super_admin).delete(
            f"/api/branches/{self.branch_b.pk}/"
        )

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.branch_b.refresh_from_db()
        self.assertFalse(self.branch_b.is_active)
        self.assertTrue(Branch.objects.filter(pk=self.branch_b.pk).exists())

    def test_branch_users_endpoint_is_scoped(self):
        response = client_for(self.admin_a).get(
            f"/api/branches/{self.branch_a.pk}/users/"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        emails = {row["email"] for row in response.data}
        self.assertEqual(emails, {self.admin_a.email, self.staff_a.email})

    def test_branch_users_of_other_branch_is_404(self):
        response = client_for(self.admin_a).get(
            f"/api/branches/{self.branch_b.pk}/users/"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_staff_cannot_list_branch_users(self):
        response = client_for(self.staff_a).get(
            f"/api/branches/{self.branch_a.pk}/users/"
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_super_admin_can_list_any_branch_users(self):
        response = client_for(self.super_admin).get(
            f"/api/branches/{self.branch_b.pk}/users/"
        )

        emails = {row["email"] for row in response.data}
        self.assertEqual(emails, {self.admin_b.email, self.staff_b.email})
