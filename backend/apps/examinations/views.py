from django.db import transaction
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from apps.examinations.models import ExamTerm, Assessment, ExamMark, ResultStatus
from apps.examinations.serializers import (
    ExamTermSerializer, AssessmentSerializer, ExamMarkSerializer
)
from apps.rbac.permissions import HasDynamicPermission
from apps.rbac.services import RBACService
from apps.audit.services import AuditService
from apps.audit.models import AuditAction
from common.exceptions import BusinessConflictError


class ExamTermViewSet(viewsets.ModelViewSet):
    queryset = ExamTerm.objects.select_related('academic_year').all()
    serializer_class = ExamTermSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'examinations'
    filterset_fields = ['academic_year', 'exam_type', 'status']
    action_permission_map = {
        'approve': 'exams.results.approve',
        'publish': 'exams.results.publish',
    }

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action in ('approve', 'publish', 'update', 'partial_update'):
            return queryset.select_related(None).select_for_update()
        return queryset

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        return super().update(request, *args, **kwargs)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        return self._transition_results(
            request, ResultStatus.DRAFT, ResultStatus.APPROVED, 'Term results approved',
            'Only draft results can be approved.',
        )

    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        return self._transition_results(
            request, ResultStatus.APPROVED, ResultStatus.PUBLISHED,
            'Term results published to parents/students',
            'Results must be approved before publication.',
        )

    @transaction.atomic
    def _transition_results(self, request, previous_status, new_status, reason, conflict_message):
        if not request.user.is_superuser and not RBACService.has_global_role_permission(
            request.user, self.action_permission_map[self.action],
        ):
            raise PermissionDenied('Result approval and publication require a school-wide assignment.')
        term = self.get_object()
        if term.status == new_status:
            return Response({'status': 'success', 'term_status': term.status})
        if term.status != previous_status:
            raise BusinessConflictError(conflict_message)

        term.status = new_status
        term.save(update_fields=['status', 'updated_at'])
        AuditService.log(
            AuditAction.APPROVE, 'examinations', 'ExamTerm', term.pk, request.user, reason,
            changes={'status': {'old': previous_status, 'new': new_status}},
        )
        return Response({'status': 'success', 'term_status': term.status})


class AssessmentViewSet(viewsets.ModelViewSet):
    queryset = Assessment.objects.select_related('term', 'subject').all()
    serializer_class = AssessmentSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'examinations'
    filterset_fields = ['term', 'class_name', 'subject']


class ExamMarkViewSet(viewsets.ModelViewSet):
    queryset = ExamMark.objects.select_related('assessment', 'student').all()
    serializer_class = ExamMarkSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'examinations'
    filterset_fields = ['assessment', 'is_absent']

    def perform_create(self, serializer):
        serializer.save(entered_by=self.request.user)
