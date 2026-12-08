from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers

from apps.library.models import BookCatalog, BookCopy, BookCopyStatus, BookIssueRecord
from apps.library.services import issue_book


class BookCatalogSerializer(serializers.ModelSerializer):
    available_copies_count = serializers.SerializerMethodField()

    class Meta:
        model = BookCatalog
        fields = ['id', 'title', 'author', 'isbn', 'publisher', 'edition', 'category', 'available_copies_count']

    def get_available_copies_count(self, obj):
        return obj.copies.filter(status='AVAILABLE').count()


class BookCopySerializer(serializers.ModelSerializer):
    book_title = serializers.ReadOnlyField(source='catalog.title')

    class Meta:
        model = BookCopy
        fields = ['id', 'catalog', 'book_title', 'accession_number', 'status', 'shelf_location']

    def validate_status(self, value):
        if self.instance is None and value == BookCopyStatus.ISSUED:
            raise serializers.ValidationError('Use checkout to issue this book copy.')
        return value

    @transaction.atomic
    def update(self, instance, validated_data):
        copy = get_object_or_404(BookCopy.objects.select_for_update(), pk=instance.pk)
        new_status = validated_data.get('status')
        if new_status == BookCopyStatus.ISSUED and copy.status != BookCopyStatus.ISSUED:
            raise serializers.ValidationError({'status': 'Use checkout to issue this book copy.'})
        if new_status == BookCopyStatus.AVAILABLE and copy.issue_history.filter(return_date__isnull=True).exists():
            raise serializers.ValidationError({'status': 'Return the open loan before making this copy available.'})
        return super().update(copy, validated_data)


class BookIssueRecordSerializer(serializers.ModelSerializer):
    book_title = serializers.ReadOnlyField(source='book_copy.catalog.title')
    borrower_name = serializers.ReadOnlyField(source='borrower.get_full_name')

    class Meta:
        model = BookIssueRecord
        fields = [
            'id', 'book_copy', 'book_title', 'borrower', 'borrower_name',
            'issue_date', 'due_date', 'return_date', 'fine_amount', 'fine_paid'
        ]
        read_only_fields = ['id', 'issue_date', 'return_date']

    def get_fields(self):
        fields = super().get_fields()
        if self.instance is not None:
            fields['book_copy'].read_only = True
            fields['borrower'].read_only = True
        return fields

    def create(self, validated_data):
        return issue_book(**validated_data)

    def update(self, instance, validated_data):
        # A loan detail edit must preserve a return saved by a concurrent request.
        for field, value in validated_data.items():
            setattr(instance, field, value)
        if validated_data:
            instance.save(update_fields=[*validated_data, 'updated_at'])
        return instance


class IssueBookSerializer(serializers.Serializer):
    book_copy_id = serializers.PrimaryKeyRelatedField(source='book_copy', queryset=BookCopy.objects.all())
    borrower_id = serializers.PrimaryKeyRelatedField(source='borrower', queryset=get_user_model().objects.all())
    due_date = serializers.DateField()
