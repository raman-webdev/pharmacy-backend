from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.models import Role, User
from apps.common.testing import (
    PASSWORD,
    PharmacyFixtureMixin,
    client_for,
    login,
    make_branch,
    make_user,
)


class AuthTests(PharmacyFixtureMixin, APITestCase):
    def test_login_success_returns_tokens_and_user(self):
        response = login(client_for(), self.staff_a.email)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)
        self.assertEqual(response.data["user"]["email"], self.staff_a.email)
        self.assertEqual(response.data["user"]["role"], Role.STAFF)

    def test_login_token_contains_role_and_branch_claims(self):
        response = login(client_for(), self.admin_a.email)

        payload = AccessToken(response.data["access"])
        self.assertEqual(payload["role"], Role.BRANCH_ADMIN)
        self.assertEqual(payload["branch_id"], self.branch_a.pk)
        self.assertEqual(payload["email"], self.admin_a.email)

    def test_login_with_wrong_password_is_401_with_unified_error(self):
        response = login(client_for(), self.staff_a.email, password="wrong-password")

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(set(response.data), {"status_code", "code", "detail"})
        self.assertEqual(response.data["status_code"], 401)

    def test_inactive_user_cannot_login(self):
        self.staff_a.is_active = False
        self.staff_a.save(update_fields=["is_active"])

        response = login(client_for(), self.staff_a.email)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_me_requires_authentication(self):
        response = client_for().get("/api/auth/me/")

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.data["code"], "not_authenticated")

    def test_me_returns_current_user(self):
        response = client_for(self.staff_a).get("/api/auth/me/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["email"], self.staff_a.email)

    def test_refresh_returns_new_access_token(self):
        tokens = login(client_for(), self.staff_a.email).data

        response = client_for().post(
            "/api/auth/refresh/", {"refresh": tokens["refresh"]}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)

    def test_deactivated_branch_blocks_login(self):
        self.branch_a.is_active = False
        self.branch_a.save(update_fields=["is_active"])

        response = login(client_for(), self.staff_a.email)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.data["code"], "branch_inactive")

    def test_deactivated_branch_blocks_existing_token(self):
        tokens = login(client_for(), self.staff_a.email).data
        self.branch_a.is_active = False
        self.branch_a.save(update_fields=["is_active"])

        client = client_for()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        response = client.get("/api/auth/me/")

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.data["code"], "branch_inactive")


class UserRBACTests(PharmacyFixtureMixin, APITestCase):
    def test_staff_cannot_list_users(self):
        response = client_for(self.staff_a).get("/api/users/")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_branch_admin_lists_only_own_branch(self):
        response = client_for(self.admin_a).get("/api/users/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        emails = {row["email"] for row in response.data["results"]}
        self.assertEqual(emails, {self.admin_a.email, self.staff_a.email})

    def test_branch_admin_cannot_escape_scope_with_branch_query(self):
        response = client_for(self.admin_a).get(
            f"/api/users/?branch={self.branch_b.pk}"
        )

        emails = {row["email"] for row in response.data["results"]}
        self.assertNotIn(self.staff_b.email, emails)
        self.assertIn(self.staff_a.email, emails)

    def test_super_admin_lists_every_user(self):
        response = client_for(self.super_admin).get("/api/users/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 5)

    def test_branch_admin_creates_staff_in_own_branch(self):
        response = client_for(self.admin_a).post(
            "/api/users/",
            {"email": "new.staff@example.com", "password": PASSWORD, "first_name": "New"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        created = User.objects.get(email="new.staff@example.com")
        self.assertEqual(created.role, Role.STAFF)
        self.assertEqual(created.branch, self.branch_a)

    def test_branch_admin_cannot_create_another_admin(self):
        response = client_for(self.admin_a).post(
            "/api/users/",
            {
                "email": "new.admin@example.com",
                "password": PASSWORD,
                "role": Role.BRANCH_ADMIN,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_branch_admin_cannot_create_user_in_other_branch(self):
        response = client_for(self.admin_a).post(
            "/api/users/",
            {
                "email": "other@example.com",
                "password": PASSWORD,
                "branch": self.branch_b.pk,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_retrieve_or_modify_other_branch_user(self):
        client = client_for(self.admin_a)

        self.assertEqual(
            client.get(f"/api/users/{self.staff_b.pk}/").status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            client.patch(
                f"/api/users/{self.staff_b.pk}/", {"first_name": "X"}, format="json"
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_branch_admin_cannot_move_staff_to_another_branch(self):
        response = client_for(self.admin_a).patch(
            f"/api/users/{self.staff_a.pk}/",
            {"branch": self.branch_b.pk},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_branch_admin_cannot_promote_staff(self):
        response = client_for(self.admin_a).patch(
            f"/api/users/{self.staff_a.pk}/",
            {"role": Role.BRANCH_ADMIN},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_super_admin_creates_branch_admin(self):
        response = client_for(self.super_admin).post(
            "/api/users/",
            {
                "email": "new.admin@example.com",
                "password": PASSWORD,
                "role": Role.BRANCH_ADMIN,
                "branch": self.branch_b.pk,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            User.objects.get(email="new.admin@example.com").branch, self.branch_b
        )

    def test_super_admin_with_branch_is_rejected(self):
        response = client_for(self.super_admin).post(
            "/api/users/",
            {
                "email": "bad.super@example.com",
                "password": PASSWORD,
                "role": Role.SUPER_ADMIN,
                "branch": self.branch_a.pk,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_non_super_admin_without_branch_is_rejected(self):
        response = client_for(self.super_admin).post(
            "/api/users/",
            {
                "email": "no.branch@example.com",
                "password": PASSWORD,
                "role": Role.STAFF,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_inactive_branch_cannot_receive_user(self):
        self.branch_a.is_active = False
        self.branch_a.save(update_fields=["is_active"])

        response = client_for(self.super_admin).post(
            "/api/users/",
            {
                "email": "later@example.com",
                "password": PASSWORD,
                "role": Role.STAFF,
                "branch": self.branch_a.pk,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_super_admin_cannot_deactivate_self(self):
        response = client_for(self.super_admin).delete(
            f"/api/users/{self.super_admin.pk}/"
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete_soft_deactivates_user(self):
        response = client_for(self.super_admin).delete(
            f"/api/users/{self.staff_a.pk}/"
        )

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.staff_a.refresh_from_db()
        self.assertFalse(self.staff_a.is_active)
        self.assertTrue(User.objects.filter(pk=self.staff_a.pk).exists())

    def test_branch_admin_can_deactivate_staff_in_own_branch(self):
        response = client_for(self.admin_a).delete(f"/api/users/{self.staff_a.pk}/")

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.staff_a.refresh_from_db()
        self.assertFalse(self.staff_a.is_active)

    def test_branch_admin_cannot_deactivate_another_admin(self):
        response = client_for(self.admin_a).delete(f"/api/users/{self.admin_b.pk}/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_database_enforces_role_branch_consistency(self):
        branch = make_branch("CCC", "Gamma")

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                make_user("super.with.branch@example.com", Role.SUPER_ADMIN, branch)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                make_user("staff.no.branch@example.com", Role.STAFF, None)
