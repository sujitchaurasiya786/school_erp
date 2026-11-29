from django.db import migrations


def backfill_student_and_parent_ids(apps, schema_editor):
    Student = apps.get_model('students', 'Student')
    Guardian = apps.get_model('students', 'Guardian')
    StudentGuardian = apps.get_model('students', 'StudentGuardian')
    IDSequence = apps.get_model('school_config', 'IDSequence')
    User = apps.get_model('identity', 'User')

    # 1. Backfill Student IDs
    stu_counter = 0
    for s in Student.objects.order_by('id'):
        if s.student_id and s.student_id.startswith('STU') and s.student_id[3:].isdigit():
            stu_counter = max(stu_counter, int(s.student_id[3:]))

    for s in Student.objects.filter(student_id__isnull=True).order_by('id'):
        stu_counter += 1
        candidate = f"STU{stu_counter:04d}"
        while Student.objects.filter(student_id=candidate).exists():
            stu_counter += 1
            candidate = f"STU{stu_counter:04d}"
        s.student_id = candidate
        s.save(update_fields=['student_id'])

        # Migrate linked student User username from old admission_number -> STU0001
        if s.user_account_id:
            user = User.objects.filter(pk=s.user_account_id).first()
            if user and user.username == s.admission_number:
                if not User.objects.filter(username__iexact=candidate).exclude(pk=user.pk).exists():
                    user.username = candidate
                    user.save(update_fields=['username'])

    # 2. Backfill Parent IDs
    par_counter = 0
    for g in Guardian.objects.order_by('id'):
        if g.parent_id and g.parent_id.startswith('PAR') and g.parent_id[3:].isdigit():
            par_counter = max(par_counter, int(g.parent_id[3:]))

    for g in Guardian.objects.filter(parent_id__isnull=True).order_by('id'):
        par_counter += 1
        candidate = f"PAR{par_counter:04d}"
        while Guardian.objects.filter(parent_id=candidate).exists():
            par_counter += 1
            candidate = f"PAR{par_counter:04d}"
        g.parent_id = candidate
        g.save(update_fields=['parent_id'])

    # 3. Populate StudentGuardian links from primary_guardian / secondary_guardian
    for s in Student.objects.select_related('primary_guardian', 'secondary_guardian').all():
        if s.primary_guardian_id:
            StudentGuardian.objects.get_or_create(
                student=s,
                guardian=s.primary_guardian,
                defaults={
                    'relationship': s.primary_guardian.relationship or 'Father',
                    'is_primary': True,
                    'can_pickup': True,
                    'receives_notifications': True,
                }
            )
        if s.secondary_guardian_id and s.secondary_guardian_id != s.primary_guardian_id:
            StudentGuardian.objects.get_or_create(
                student=s,
                guardian=s.secondary_guardian,
                defaults={
                    'relationship': s.secondary_guardian.relationship or 'Mother',
                    'is_primary': False,
                    'can_pickup': True,
                    'receives_notifications': True,
                }
            )

    # 4. Initialize IDSequence counters
    adm_counter = Student.objects.count()
    for s in Student.objects.only('admission_number'):
        adm = (s.admission_number or '').strip().upper()
        if adm.startswith('ADM') and adm[3:].isdigit():
            adm_counter = max(adm_counter, int(adm[3:]))

    for prefix, val in [('STU', stu_counter), ('ADM', adm_counter), ('PAR', par_counter)]:
        seq, created = IDSequence.objects.get_or_create(
            prefix=prefix,
            defaults={'last_value': val, 'padding': 4}
        )
        if not created and seq.last_value < val:
            seq.last_value = val
            seq.save(update_fields=['last_value'])


def reverse_backfill(apps, schema_editor):
    # Non-destructive reverse: leave generated IDs intact
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('students', '0003_guardian_parent_id_student_student_id_and_more'),
        ('school_config', '0005_idsequence'),
        ('identity', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(backfill_student_and_parent_ids, reverse_backfill),
    ]
