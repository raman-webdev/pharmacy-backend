from rest_framework import serializers

from .models import Branch


class BranchSerializer(serializers.ModelSerializer):
    user_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Branch
        fields = ["id", "name", "code", "address", "phone", "is_active", "user_count"]
        read_only_fields = ["id"]

    def validate_code(self, value):
        value = value.strip().upper()
        qs = Branch.objects.filter(code=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A branch with this code already exists.")
        return value