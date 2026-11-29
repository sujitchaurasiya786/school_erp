from django.db import migrations


def update_student_ids_with_year(apps, schema_editor):
    Student = apps.get_model('students', 'Student')
    AdmissionApplication = apps.get_model('admissions', 'AdmissionApplication')
    IDSequence = apps.get_model('school_config', 'IDSequence')
    User = apps.get_model('identity', 'User')

    stu_year_max = {}
    adm_year_max = {}

    for s in Student.objects.order_by('id'):
        yr = s.admission_date.year if s.admission_date else 2026
        # Check admission_number e.g. ADM-2026-0001
        adm = (s.admission_number or '').strip().upper()
        parts_adm = adm.split('-')
        if len(parts_adm) == 3 and parts_adm[0] == 'ADM' and parts_adm[1].isdigit() and parts_adm[2].isdigit():
            adm_yr = int(parts_adm[1])
            adm_seq = int(parts_adm[2])
            adm_year_max[adm_yr] = max(adm_year_max.get(adm_yr, 0), adm_seq)

        # Convert STU0001 -> STU-2026-0001 if not already year-prefixed
        old_stu = (s.student_id or '').strip().upper()
        if old_stu.startswith('STU') and '-' not in old_stu and old_stu[3:].isdigit():
            seq_num = int(old_stu[3:])
            new_stu = f"STU-{yr}-{seq_num:04d}"
            while Student.objects.filter(student_id=new_stu).exists():
                seq_num += 1
                new_stu = f"STU-{yr}-{seq_num:04d}"
            s.student_id = new_stu
            s.save(update_fields=['student_id'])
            stu_year_max[yr] = max(stu_year_max.get(yr, 0), seq_num)

            if s.user_account_id:
                user = User.objects.filter(pk=s.user_account_id).first()
                if user and user.username == old_stu:
                    if not User.objects.filter(username__iexact=new_stu).exclude(pk=user.pk).exists():
                        user.username = new_stu
                        user.save(update_fields=['username'])

            AdmissionApplication.objects.filter(
                converted_student_id__in=[old_stu, s.admission_number]
            ).update(converted_student_id=new_stu)
        elif old_stu.startswith('STU-') and len(old_stu.split('-')) == 3:
            p = old_stu.split('-')
            if p[1].isdigit() and p[2].isdigit():
                stu_year_max[int(p[1])] = max(stu_year_max.get(int(p[1]), 0), int(p[2]))

    for yr, val in stu_year_max.items():
        key = f"STU-{yr}"
        seq, created = IDSequence.objects.get_or_create(
            prefix=key,
            defaults={'last_value': val, 'padding': 4}
        )
        if not created and seq.last_value < val:
            seq.last_value = val
            seq.save(update_fields=['last_value'])

    for yr, val in adm_year_max.items():
        key = f"ADM-{yr}"
        seq, created = IDSequence.objects.get_or_create(
            prefix=key,
            defaults={'last_value': val, 'padding': 4}
        )
        if not created and seq.last_value < val:
            seq.last_value = val
            seq.save(update_fields=['last_value'])


def reverse_noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('students', '0004_backfill_student_parent_ids'),
        ('admissions', '0005_admissionapplication_student_email'),
        ('school_config', '0005_idsequence'),
        ('identity', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(update_student_ids_with_year, reverse_noop),
    ]
