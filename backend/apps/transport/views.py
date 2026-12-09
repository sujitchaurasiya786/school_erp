from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404
from rest_framework import viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from apps.transport.models import Vehicle, Driver, Route, RouteStop, StudentTransportAllocation
from apps.transport.serializers import (
    VehicleSerializer, DriverSerializer, RouteSerializer,
    RouteStopSerializer, StudentTransportAllocationSerializer
)
from apps.rbac.permissions import HasDynamicPermission
from apps.rbac.services import RBACService
from common.exceptions import BusinessConflictError


class VehicleViewSet(viewsets.ModelViewSet):
    queryset = Vehicle.objects.all()
    serializer_class = VehicleSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'transport'
    search_fields = ['registration_number', 'vehicle_model']


class DriverViewSet(viewsets.ModelViewSet):
    queryset = Driver.objects.all()
    serializer_class = DriverSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'transport'
    search_fields = ['name', 'phone', 'license_number']


class RouteViewSet(viewsets.ModelViewSet):
    queryset = Route.objects.select_related('vehicle', 'driver').prefetch_related('stops').all()
    serializer_class = RouteSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'transport'


class RouteStopViewSet(viewsets.ModelViewSet):
    queryset = RouteStop.objects.select_related('route').all()
    serializer_class = RouteStopSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'transport'
    filterset_fields = ['route']


class StudentTransportAllocationViewSet(viewsets.ModelViewSet):
    queryset = StudentTransportAllocation.objects.select_related('student', 'route_stop__route', 'academic_year')
    serializer_class = StudentTransportAllocationSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'transport'
    action_permission_map = dict.fromkeys(('create', 'update', 'partial_update', 'destroy'), 'transport.routes.manage')

    def check_permissions(self, request):
        super().check_permissions(request)
        if self.action in self.action_permission_map and not (
            request.user.is_superuser
            or RBACService.has_global_role_permission(request.user, self.action_permission_map[self.action])
        ):
            raise PermissionDenied('Transport allocation changes require a school-wide assignment.')

    @transaction.atomic
    def perform_update(self, serializer):
        serializer.instance = get_object_or_404(
            StudentTransportAllocation.objects.select_for_update(), pk=serializer.instance.pk,
        )
        serializer.save()

    @transaction.atomic
    def perform_destroy(self, instance):
        allocation = get_object_or_404(StudentTransportAllocation.objects.select_for_update(), pk=instance.pk)
        try:
            allocation.delete()
        except ProtectedError as exc:
            raise BusinessConflictError('Deactivate this allocation to preserve its billed history.') from exc
