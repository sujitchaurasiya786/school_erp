from django.db import transaction
from django.utils import timezone
from apps.school_config.models import IDSequence


class IDSequenceService:
    """
    Concurrency-safe sequential identifier generator for:
      - Student ID: STU-2026-0001
      - Admission Number: ADM-2026-0001
      - Parent ID: PAR0001
    Uses MySQL/InnoDB row-level locking (SELECT ... FOR UPDATE).
    """
    PREFIX_STUDENT = 'STU'
    PREFIX_ADMISSION = 'ADM'
    PREFIX_PARENT = 'PAR'

    @classmethod
    @transaction.atomic
    def next_id(cls, prefix: str, padding: int = 4, year: int = None) -> str:
        clean_prefix = str(prefix).strip().upper()
        seq_key = f"{clean_prefix}-{year}" if year is not None else clean_prefix
        seq, _ = IDSequence.objects.select_for_update().get_or_create(
            prefix=seq_key,
            defaults={'last_value': 0, 'padding': padding},
        )
        seq.last_value += 1
        seq.save(update_fields=['last_value', 'updated_at'])
        pad = seq.padding or padding
        if year is not None:
            return f"{clean_prefix}-{year}-{seq.last_value:0{pad}d}"
        return f"{clean_prefix}{seq.last_value:0{pad}d}"

    @classmethod
    def next_student_id(cls, year: int = None) -> str:
        yr = year or timezone.now().year
        return cls.next_id(cls.PREFIX_STUDENT, padding=4, year=yr)

    @classmethod
    def next_admission_number(cls, year: int = None) -> str:
        yr = year or timezone.now().year
        return cls.next_id(cls.PREFIX_ADMISSION, padding=4, year=yr)

    @classmethod
    def next_parent_id(cls) -> str:
        return cls.next_id(cls.PREFIX_PARENT, padding=4)
