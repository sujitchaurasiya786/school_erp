from decimal import Decimal

from django import forms

from apps.academics.models import SchoolClass
from apps.finance.models import FeeFrequency, FeeHead, FeeStructure, LateFineRule, PaymentMode
from apps.school_config.models import AcademicYear


class FeeHeadForm(forms.ModelForm):
    class Meta:
        model = FeeHead
        fields = ('name', 'code', 'description')
        widgets = {'description': forms.Textarea(attrs={'rows': 3})}


class FeeStructureForm(forms.ModelForm):
    amount = forms.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal('0.00'), required=False,
        label='Fixed amount', help_text='Leave blank when using the verified route stop fare.',
    )

    class Meta:
        model = FeeStructure
        fields = ('academic_year', 'class_name', 'fee_head', 'frequency', 'uses_transport_fare', 'amount')
        labels = {'uses_transport_fare': 'Use verified route stop fares'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        names = list(SchoolClass.objects.order_by('order', 'name').values_list('name', flat=True))
        if self.instance.pk and self.instance.class_name not in names:
            names.append(self.instance.class_name)
        self.fields['class_name'] = forms.ChoiceField(
            label='Class', choices=[('', 'Select a class'), *((name, name) for name in names)],
        )

    def clean_amount(self):
        amount = self.cleaned_data['amount']
        if self.cleaned_data.get('uses_transport_fare'):
            return Decimal('0.00')
        if amount is None:
            raise forms.ValidationError('Enter a fixed amount or use verified route stop fares.')
        return amount


class LateFineRuleForm(forms.ModelForm):
    class Meta:
        model = LateFineRule
        fields = ('academic_year', 'amount', 'grace_days', 'is_active')
        labels = {'amount': 'Flat charge (₹)', 'grace_days': 'Grace period (days)', 'is_active': 'Enable this rule'}
        help_texts = {'grace_days': 'Post once per outstanding invoice after this many days beyond the due date.'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields['academic_year'].disabled = True


class FeeStructureFilterForm(forms.Form):
    academic_year = forms.ModelChoiceField(queryset=AcademicYear.objects.all(), required=False, empty_label='All')
    class_name = forms.ChoiceField(label='Class', required=False)
    fee_head = forms.ModelChoiceField(queryset=FeeHead.objects.order_by('name'), required=False, empty_label='All')
    frequency = forms.ChoiceField(choices=[('', 'All'), *FeeFrequency.choices], required=False)

    def __init__(self, *args, queryset, **kwargs):
        super().__init__(*args, **kwargs)
        # Use visible structure names so staff can also filter older class names.
        names = queryset.order_by('class_name').values_list('class_name', flat=True).distinct()
        self.fields['class_name'].choices = [('', 'All'), *((name, name) for name in names if name)]
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-select'


class DuesFilterForm(forms.Form):
    year = forms.ModelChoiceField(
        label='Academic year', queryset=AcademicYear.objects.all(), required=False, empty_label='All',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    def __init__(self, *args, class_names, unassigned, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['class'] = forms.ChoiceField(
            label='Class', required=False, widget=forms.Select(attrs={'class': 'form-select'}),
            choices=[('', 'Unassigned class' if unassigned else 'All'), *((name, name) for name in class_names if name)],
        )


class BillingForm(forms.Form):
    structure = forms.ModelChoiceField(queryset=FeeStructure.objects.none(), label='Fee structure')
    billing_date = forms.DateField(
        label='Billing period', widget=forms.DateInput(attrs={'type': 'date'}),
        help_text='Choose a date within the period. The fee frequency determines the period start.',
    )
    due_date = forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}))
    admission_number = forms.CharField(
        label='Student', required=False, max_length=30, widget=forms.TextInput(attrs={'list': 'billing-students'}),
        help_text='Select a student or enter an admission number. Leave blank to bill all active students in the class.',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['structure'].queryset = FeeStructure.objects.select_related('academic_year', 'fee_head').order_by(
            '-academic_year__start_date', 'class_name', 'fee_head__name',
        )
        self.fields['structure'].label_from_instance = lambda structure: (
            f'{structure.academic_year.name} | {structure}'
        )

    def clean(self):
        cleaned = super().clean()
        structure = cleaned.get('structure')
        billing_date = cleaned.get('billing_date')
        due_date = cleaned.get('due_date')
        if structure and billing_date:
            year = structure.academic_year
            if not year.start_date <= billing_date <= year.end_date:
                self.add_error('billing_date', 'Choose a date inside the academic year of the fee structure.')
        if due_date and billing_date and due_date < billing_date:
            self.add_error('due_date', 'Choose a due date on or after the billing date.')
        return cleaned


class PaymentForm(forms.Form):
    amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0.01'))
    payment_mode = forms.ChoiceField(choices=PaymentMode.choices, initial=PaymentMode.CASH)
    reference_number = forms.CharField(required=False, max_length=100, help_text='Required for non-cash payments.')
    submission_id = forms.UUIDField(widget=forms.HiddenInput)


class ReversalForm(forms.Form):
    reason = forms.CharField(max_length=1000, widget=forms.Textarea(attrs={'rows': 3}))


class AdjustmentForm(ReversalForm):
    amount = forms.DecimalField(
        label='New total adjustment', max_digits=10, decimal_places=2, min_value=Decimal('0.00'),
        help_text='Enter the total amount to apply. Enter zero to remove the adjustment.',
    )
    field_order = ('amount', 'reason')
