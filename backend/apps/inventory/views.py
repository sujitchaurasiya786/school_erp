from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import mixins, viewsets
from rest_framework.permissions import IsAuthenticated
from apps.inventory.models import Vendor, InventoryItem, StockMovement, StockMovementType
from apps.inventory.serializers import (
    VendorSerializer, InventoryItemSerializer, StockMovementSerializer
)
from apps.rbac.permissions import HasDynamicPermission
from common.exceptions import BusinessConflictError, SchoolERPException


class VendorViewSet(viewsets.ModelViewSet):
    queryset = Vendor.objects.all()
    serializer_class = VendorSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'inventory'
    search_fields = ['name', 'contact_person', 'phone', 'gstin']


class InventoryItemViewSet(viewsets.ModelViewSet):
    queryset = InventoryItem.objects.all()
    serializer_class = InventoryItemSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'inventory'
    filterset_fields = ['category']
    search_fields = ['name', 'code']

    @transaction.atomic
    def perform_update(self, serializer):
        serializer.instance = get_object_or_404(InventoryItem.objects.select_for_update(), pk=serializer.instance.pk)
        serializer.save()

    @transaction.atomic
    def perform_destroy(self, instance):
        item = get_object_or_404(InventoryItem.objects.select_for_update(), pk=instance.pk)
        if item.current_stock or item.movements.exists():
            raise BusinessConflictError('An item with stock or stock movement history cannot be deleted.')
        item.delete()


class StockMovementViewSet(
    mixins.CreateModelMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet,
):
    queryset = StockMovement.objects.select_related('item', 'actor').all()
    serializer_class = StockMovementSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'inventory'
    filterset_fields = ['item', 'movement_type']
    action_permission_map = {'create': 'inventory.assets.manage'}

    @transaction.atomic
    def perform_create(self, serializer):
        qty = serializer.validated_data['quantity']
        mtype = serializer.validated_data['movement_type']

        if qty <= 0:
            raise SchoolERPException("Movement quantity must be positive.")

        item = get_object_or_404(
            InventoryItem.objects.select_for_update(), pk=serializer.validated_data['item'].pk,
        )
        if mtype in (StockMovementType.PURCHASE, StockMovementType.RETURN):
            item.current_stock += qty
            try:
                InventoryItem._meta.get_field('current_stock').run_validators(item.current_stock)
            except ValidationError as exc:
                raise SchoolERPException('This movement would exceed the supported stock limit.') from exc
        elif mtype in (StockMovementType.ISSUE, StockMovementType.DISPOSAL):
            if item.current_stock < qty:
                raise SchoolERPException(f"Insufficient stock. Available: {item.current_stock}, Requested: {qty}")
            item.current_stock -= qty

        item.save(update_fields=['current_stock', 'updated_at'])
        serializer.save(item=item, actor=self.request.user)
