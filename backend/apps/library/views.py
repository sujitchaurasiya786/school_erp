from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from apps.library.models import BookCatalog, BookCopy, BookIssueRecord
from apps.library.serializers import (
    BookCatalogSerializer, BookCopySerializer, BookIssueRecordSerializer, IssueBookSerializer,
)
from apps.library.services import issue_book, return_book
from apps.rbac.permissions import HasDynamicPermission


class BookCatalogViewSet(viewsets.ModelViewSet):
    queryset = BookCatalog.objects.prefetch_related('copies').all()
    serializer_class = BookCatalogSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'library'
    search_fields = ['title', 'author', 'isbn', 'category']


class BookCopyViewSet(viewsets.ModelViewSet):
    queryset = BookCopy.objects.select_related('catalog').all()
    serializer_class = BookCopySerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'library'
    filterset_fields = ['status', 'catalog']
    search_fields = ['accession_number']


class BookIssueRecordViewSet(
    mixins.CreateModelMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin, viewsets.GenericViewSet,
):
    queryset = BookIssueRecord.objects.select_related('book_copy__catalog', 'borrower').all()
    serializer_class = BookIssueRecordSerializer
    permission_classes = [IsAuthenticated, HasDynamicPermission]
    module_name = 'library'
    filterset_fields = ['borrower', 'fine_paid']
    action_permission_map = {
        'create': 'library.circulation.manage',
        'update': 'library.circulation.manage',
        'partial_update': 'library.circulation.manage',
        'issue_book': 'library.circulation.manage',
        'return_book': 'library.circulation.manage',
    }

    @action(detail=False, methods=['post'])
    def issue_book(self, request):
        serializer = IssueBookSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        record = issue_book(**serializer.validated_data)
        return Response(self.get_serializer(record).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def return_book(self, request, pk=None):
        record = return_book(self.get_object())
        return Response(self.get_serializer(record).data)
