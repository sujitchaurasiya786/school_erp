from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from apps.library.models import BookCopy, BookCopyStatus, BookIssueRecord
from common.exceptions import SchoolERPException


@transaction.atomic
def issue_book(*, book_copy, borrower, due_date, **fine_details):
    if due_date < timezone.localdate():
        raise SchoolERPException('Choose a due date on or after the issue date.')

    copy = get_object_or_404(BookCopy.objects.select_for_update(), pk=book_copy.pk)
    if copy.status != BookCopyStatus.AVAILABLE or copy.issue_history.filter(return_date__isnull=True).exists():
        raise SchoolERPException('This book copy is currently not available for issue.')

    record = BookIssueRecord.objects.create(
        book_copy=copy, borrower=borrower, due_date=due_date, **fine_details,
    )
    copy.status = BookCopyStatus.ISSUED
    copy.save(update_fields=['status', 'updated_at'])
    return record


@transaction.atomic
def return_book(issue_record):
    copy = BookCopy.objects.select_for_update().get(pk=issue_record.book_copy_id)
    record = BookIssueRecord.objects.select_for_update().get(pk=issue_record.pk)
    if record.return_date is not None:
        raise SchoolERPException('This book has already been returned.')

    record.return_date = timezone.localdate()
    record.save(update_fields=['return_date', 'updated_at'])

    # Keep lost or damaged copies off the shelf, and honor any older open loans.
    if copy.status == BookCopyStatus.ISSUED and not copy.issue_history.filter(return_date__isnull=True).exists():
        copy.status = BookCopyStatus.AVAILABLE
        copy.save(update_fields=['status', 'updated_at'])
    return record
