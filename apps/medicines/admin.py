from django.contrib import admin

from .models import Batch, Category, Medicine


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    search_fields = ("name",)


@admin.register(Medicine)
class MedicineAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "price", "is_active")
    list_filter = ("category", "is_active")
    search_fields = ("name", "generic_name")


@admin.register(Batch)
class BatchAdmin(admin.ModelAdmin):
    list_display = ("medicine", "batch_number", "expiry_date")
    list_filter = ("expiry_date",)
    search_fields = ("batch_number", "medicine__name")