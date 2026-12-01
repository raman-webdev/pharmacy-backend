from rest_framework.routers import DefaultRouter

from .views import BranchStockViewSet, StockMovementViewSet

router = DefaultRouter()
router.register("inventory/stock", BranchStockViewSet, basename="stock")
router.register("inventory/movements", StockMovementViewSet, basename="stock-movement")

urlpatterns = router.urls