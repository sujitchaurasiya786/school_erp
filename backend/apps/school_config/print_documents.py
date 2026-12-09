import re
from dataclasses import dataclass

from django.core.exceptions import ValidationError

from apps.school_config.models import DocumentTemplate, SchoolProfile


@dataclass(frozen=True)
class DocumentType:
    label: str
    category: str
    description: str
    title: str
    fields: dict
    sample: dict
    intro: str = ''
    footer: str = ''
    signatory: str = 'Authorized Signatory'
    live: bool = True
    columns: tuple = ()
    sample_rows: tuple = ()


_STUDENT_LABELS = {'student_name': 'Student name', 'admission_number': 'Admission number'}
_STUDENT_SAMPLE = {'student_name': 'Aarav Sharma', 'admission_number': 'ADM-0124'}

DOCUMENT_TYPES = {
    'admission-application': DocumentType(
        label='Admission Application', category='Admissions',
        description='Print an application summary for the admissions office.', title='Admission Application',
        fields={
            'application_number': 'Application number', 'student_name': 'Applicant name', 'academic_year': 'Academic year',
            'class_name': 'Applying for', 'status': 'Application status', 'date_of_birth': 'Date of birth', 'gender': 'Gender',
            'father_name': 'Father’s name', 'mother_name': 'Mother’s name', 'guardian_phone': 'Guardian phone',
            'guardian_email': 'Guardian email', 'address': 'Correspondence address', 'previous_school': 'Previous school',
            'previous_class': 'Previous class', 'submitted_date': 'Submitted on',
        },
        sample={
            'application_number': 'APP-0026', 'student_name': 'Aarav Sharma', 'academic_year': '2026–2027',
            'class_name': 'Class 6', 'status': 'Submitted', 'date_of_birth': '12 Aug 2015', 'gender': 'Male',
            'father_name': 'Vikram Sharma', 'mother_name': 'Maya Sharma', 'guardian_phone': '+91 00000 00000',
            'guardian_email': 'guardian@example.test', 'address': '12 Sample Lane, New Delhi',
            'previous_school': 'Example Primary School', 'previous_class': 'Class 5', 'submitted_date': '12 Mar 2026',
        },
        signatory='Admissions Officer',
    ),
    'transfer-certificate': DocumentType(
        label='Transfer Certificate', category='Students',
        description='Print a transfer certificate from the student’s issued certificate record.', title='TRANSFER CERTIFICATE',
        fields={
            'certificate_number': 'Certificate number', **_STUDENT_LABELS,
            'guardian_name': 'Parent or guardian name', 'secondary_guardian_name': 'Secondary parent or guardian',
            'date_of_birth': 'Date of birth', 'class_name': 'Last class attended', 'dues_status': 'School dues',
            'application_date': 'Application date', 'issue_date': 'Issue date',
            'leaving_reason': 'Reason for leaving', 'conduct': 'General conduct',
        },
        sample={
            'certificate_number': 'TC-0040', **_STUDENT_SAMPLE, 'guardian_name': 'Vikram Sharma',
            'secondary_guardian_name': 'Maya Sharma', 'date_of_birth': '12 Aug 2015', 'class_name': 'Class 6',
            'dues_status': 'All dues cleared', 'application_date': '12 Mar 2026', 'issue_date': '15 Mar 2026',
            'leaving_reason': 'Relocation', 'conduct': 'Good',
        },
        signatory='Class Teacher\nChecked by\nPrincipal / School Seal',
    ),
    'bonafide-certificate': DocumentType(
        label='Bonafide Certificate', category='Students',
        description='Confirm a student’s enrollment for the purpose on the issued certificate.', title='Bonafide Certificate',
        fields={
            'certificate_number': 'Certificate number', 'issue_date': 'Issue date', **_STUDENT_LABELS,
            'guardian_name': 'Parent or guardian name', 'class_name': 'Class', 'section': 'Section', 'academic_year': 'Academic year',
            'date_of_birth': 'Date of birth', 'conduct': 'General conduct', 'purpose': 'Purpose',
        },
        sample={
            'certificate_number': 'BON-0012', 'issue_date': '15 Mar 2026', **_STUDENT_SAMPLE,
            'guardian_name': 'Vikram Sharma', 'class_name': 'Class 6', 'section': 'A', 'academic_year': '2026–2027',
            'date_of_birth': '12 Aug 2015', 'conduct': 'Good', 'purpose': 'Scholarship application',
        },
        intro='TO WHOMSOEVER IT MAY CONCERN\n\nThis is to certify that {student_name} is a bonafide student of this school.',
        signatory='Principal / School Seal',
    ),
    'fee-invoice': DocumentType(
        label='Fee Invoice', category='Finance', description='Print fee charges, adjustments and the amount due.', title='Fee Invoice',
        fields={
            'invoice_number': 'Invoice number', 'invoice_title': 'Fee description', **_STUDENT_LABELS, 'academic_year': 'Academic year',
            'due_date': 'Due date', 'base_amount': 'Base amount', 'concession_amount': 'Concession', 'fine_amount': 'Fine',
            'paid_amount': 'Net paid', 'balance_due': 'Balance due', 'invoice_status': 'Status', 'late_fine_date': 'Late fine posted on',
            'route_name': 'Transport route', 'stop_name': 'Transport stop', 'monthly_fare': 'Monthly fare', 'cycle_months': 'Months billed',
        },
        sample={
            'invoice_number': 'INV-0108', 'invoice_title': 'Term tuition', **_STUDENT_SAMPLE, 'academic_year': '2026–2027',
            'due_date': '15 Jul 2026', 'base_amount': '₹5,200.00', 'concession_amount': '₹200.00', 'fine_amount': '₹0.00',
            'paid_amount': '₹2,000.00', 'balance_due': '₹3,000.00', 'invoice_status': 'Partially paid',
        },
        signatory='Accounts Office',
    ),
    'fee-receipt': DocumentType(
        label='Payment Receipt', category='Finance', description='Print the original fee payment and any recorded refund or reversal.',
        title='Payment Receipt',
        fields={
            'receipt_number': 'Receipt number', **_STUDENT_LABELS, 'academic_year': 'Academic year', 'invoice_number': 'Invoice number',
            'invoice_title': 'Fee description', 'payment_date': 'Payment date', 'payment_mode': 'Payment method', 'reference_number': 'Reference',
            'amount_paid': 'Payment amount', 'refunded_amount': 'Refunds posted', 'payment_status': 'Payment status', 'reversal_reason': 'Reversal reason',
        },
        sample={
            'receipt_number': 'REC-0120', **_STUDENT_SAMPLE, 'academic_year': '2026–2027', 'invoice_number': 'INV-0108',
            'invoice_title': 'Term tuition', 'payment_date': '14 Jul 2026', 'payment_mode': 'UPI', 'reference_number': 'SAMPLE-105',
            'amount_paid': '₹2,000.00', 'refunded_amount': '₹200.00', 'payment_status': 'Recorded',
        },
        signatory='Accounts Office',
    ),
    'report-card': DocumentType(
        label='Report Card', category='Examinations', description='Set the report card layout for the published-results workflow.',
        title='Academic Report Card', live=False,
        fields={
            **_STUDENT_LABELS, 'class_name': 'Class', 'section': 'Section', 'roll_number': 'Roll number', 'academic_year': 'Academic year',
            'term': 'Term', 'attendance': 'Attendance', 'result': 'Result', 'remarks': 'Class teacher’s remarks',
            'subject': 'Subject', 'maximum_marks': 'Maximum', 'marks': 'Marks', 'grade': 'Grade',
        },
        sample={
            **_STUDENT_SAMPLE, 'class_name': 'Class 6', 'section': 'A', 'roll_number': '14', 'academic_year': '2026–2027',
            'term': 'Term 1', 'attendance': '92 of 96 days', 'result': 'Satisfactory', 'remarks': 'Consistent progress throughout the term.',
        },
        columns=('subject', 'maximum_marks', 'marks', 'grade'),
        sample_rows=(('English', '100', '86', 'A'), ('Mathematics', '100', '94', 'A+'), ('Science', '100', '90', 'A+')),
        signatory='Class Teacher\nPrincipal',
    ),
    'payslip': DocumentType(
        label='Payslip', category='HR & Payroll', description='Prepare the staff salary slip layout using sample payroll data.', title='Payslip', live=False,
        fields={
            'staff_name': 'Employee name', 'employee_id': 'Employee number', 'department': 'Department', 'designation': 'Designation',
            'pay_period': 'Pay period', 'net_pay': 'Net pay', 'component': 'Salary component', 'earnings': 'Earnings', 'deductions': 'Deductions',
        },
        sample={
            'staff_name': 'Meera Sen', 'employee_id': 'EMP-014', 'department': 'Academics', 'designation': 'Teacher',
            'pay_period': 'July 2026', 'net_pay': '₹42,500.00',
        },
        columns=('component', 'earnings', 'deductions'),
        sample_rows=(('Basic pay', '₹40,000.00', '—'), ('Allowances', '₹5,000.00', '—'), ('Deductions', '—', '₹2,500.00')),
        signatory='Payroll Officer',
    ),
    'purchase-order': DocumentType(
        label='Purchase Order', category='Inventory', description='Prepare the order layout for purchasing and stock workflows.', title='Purchase Order',
        live=False,
        fields={
            'order_number': 'Order number', 'order_date': 'Order date', 'vendor': 'Supplier', 'delivery_address': 'Delivery address',
            'delivery_by': 'Required by', 'total': 'Order total', 'item': 'Item', 'quantity': 'Quantity',
            'unit_price': 'Unit price', 'line_total': 'Line total',
        },
        sample={
            'order_number': 'PO-0014', 'order_date': '14 Jul 2026', 'vendor': 'Example Stationery Supply',
            'delivery_address': 'School reception', 'delivery_by': '21 Jul 2026', 'total': '₹3,900.00',
        },
        columns=('item', 'quantity', 'unit_price', 'line_total'),
        sample_rows=(('A4 notebooks', '60', '₹50.00', '₹3,000.00'), ('Graph pads', '30', '₹30.00', '₹900.00')),
    ),
}

_TOKEN = re.compile(r'\{([a-z][a-z0-9_]*)\}')


def validate_document_text(text, definition):
    unknown = sorted(set(_TOKEN.findall(text or '')) - (definition.fields.keys() - set(definition.columns)))
    if unknown:
        raise ValidationError('Unknown field(s): %(fields)s.', params={'fields': ', '.join(unknown)})


def document_context(key, values=None, *, settings=None, profile=None):
    """Build escaped-by-template content from trusted source values or a synthetic sample."""
    definition = DOCUMENT_TYPES[key]
    if settings is None:
        settings = DocumentTemplate.objects.filter(key=key).first()
    if profile is None:
        profile = SchoolProfile.objects.first() or SchoolProfile(school_name='School ERP')
    sample = values is None
    values = definition.sample if sample else values

    def setting(name, default):
        if isinstance(settings, dict):
            return settings.get(name, default)
        return getattr(settings, name, default)

    def field_label(name):
        return labels.get(name) or definition.fields[name]

    def substitute(text):
        return _TOKEN.sub(lambda match: str(values.get(match[1]) or '—'), text)

    labels = setting('field_labels', {})
    signatory = setting('signatory', definition.signatory)
    return {
        'profile': profile,
        'document': {
            'title': setting('title', definition.title),
            'intro': substitute(setting('intro', definition.intro)),
            'footer': substitute(setting('footer', definition.footer)),
            'signatory': signatory,
            'signatures': [line.strip() for line in signatory.splitlines() if line.strip()],
            'show_logo': setting('show_logo', True),
            'header_alignment': setting('header_alignment', 'center'),
            'rows': [(field_label(name), values[name]) for name in definition.fields if values.get(name) not in (None, '')],
            'table_headings': [field_label(name) for name in definition.columns],
            'table_rows': definition.sample_rows if sample else (),
        },
    }
