from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework.exceptions import AuthenticationFailed

from .models import Role, User


class BranchRuleMixin:
    """Role/branch consistency plus Branch Admin restrictions.
    (The DB constraint remains the safety net.)"""

    def validate_branch(self, branch):
        if branch is not None and not branch.is_active:
            raise serializers.ValidationError("This branch is inactive.")
        return branch

    def _apply_actor_rules(self, attrs):
        request = self.context.get("request")
        actor = getattr(request, "user", None)
        if not (actor and actor.is_authenticated and actor.is_branch_admin):
            return attrs

        if "role" in attrs and attrs["role"] != Role.STAFF:
            if self.instance is None or attrs["role"] != self.instance.role:
                raise serializers.ValidationError(
                    {"role": "Branch Admins can only manage Staff users."}
                )
        if "branch" in attrs and attrs["branch"] != actor.branch:
            raise serializers.ValidationError(
                {"branch": "You can only manage users in your own branch."}
            )
        if self.instance is None:  # creating
            attrs["role"] = Role.STAFF
            attrs["branch"] = actor.branch
        return attrs

    def validate(self, attrs):
        attrs = super().validate(attrs)
        attrs = self._apply_actor_rules(attrs)

        role = attrs.get("role", getattr(self.instance, "role", Role.STAFF))
        if "branch" in attrs:
            branch = attrs["branch"]
        else:
            branch = getattr(self.instance, "branch", None)

        if role == Role.SUPER_ADMIN and branch is not None:
            raise serializers.ValidationError(
                {"branch": "Super Admins cannot be assigned to a branch."}
            )
        if role != Role.SUPER_ADMIN and branch is None:
            raise serializers.ValidationError(
                {"branch": "Branch Admins and Staff must be assigned to a branch."}
            )
        return attrs


class UserSerializer(BranchRuleMixin, serializers.ModelSerializer):
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)

    class Meta:
        model = User
        fields = [
            "id", "email", "first_name", "last_name",
            "role", "branch", "branch_name", "is_active",
        ]
        read_only_fields = ["id"]


class UserCreateSerializer(BranchRuleMixin, serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, style={"input_type": "password"})

    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name", "role", "branch", "password"]
        read_only_fields = ["id"]

    def validate_email(self, value):
        value = value.lower()
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("A user with this email already exists.")
        return value

    def validate_password(self, value):
        validate_password(value)
        return value

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["role"] = user.role
        token["email"] = user.email
        token["branch_id"] = user.branch_id
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        branch = self.user.branch
        if branch is not None and not branch.is_active:
            raise AuthenticationFailed(
                "Your branch has been deactivated.", code="branch_inactive"
            )
        data["user"] = UserSerializer(self.user).data
        return data