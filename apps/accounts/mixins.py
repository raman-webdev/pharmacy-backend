from rest_framework.exceptions import ValidationError


class BranchScopedQuerysetMixin:
    """
    Restricts a viewset's queryset to the user's branch.

    - Staff / Branch Admin: always their own branch.
    - Super Admin: everything, optionally narrowed with ?branch=<id>.

    Set `branch_field` to the ORM path to the branch,
    e.g. "branch" or "inventory__branch".
    """
    branch_field = "branch"

    def get_queryset(self):
        qs = super().get_queryset()
        if getattr(self, "swagger_fake_view", False):
            return qs.none()

        user = self.request.user
        if not user.is_super_admin:
            return qs.filter(**{self.branch_field: user.branch_id})

        branch_id = self.request.query_params.get("branch")
        if branch_id:
            if not branch_id.isdigit():
                raise ValidationError({"branch": "Must be a valid branch id."})
            qs = qs.filter(**{self.branch_field: int(branch_id)})
        return qs