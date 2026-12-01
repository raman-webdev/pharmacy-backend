from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication


class BranchAwareJWTAuthentication(JWTAuthentication):
    """Reject tokens of users whose branch has been deactivated."""

    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        if user.branch_id and not user.branch.is_active:
            raise AuthenticationFailed(
                "Your branch has been deactivated.", code="branch_inactive"
            )
        return user