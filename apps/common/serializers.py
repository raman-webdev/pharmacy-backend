from rest_framework import serializers


class ApiErrorSerializer(serializers.Serializer):
    status_code = serializers.IntegerField()
    code = serializers.CharField()
    detail = serializers.CharField()
    errors = serializers.JSONField(
        required=False, help_text="Per-field messages, only for validation errors."
    )