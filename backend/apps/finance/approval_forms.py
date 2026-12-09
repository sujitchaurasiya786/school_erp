from decimal import Decimal

from django import forms

from apps.finance.models import AdjustmentKind, ConcessionCategory, PaymentMode


class AdjustmentRequestForm(forms.Form):
    amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0.01'))
    category = forms.ChoiceField(choices=[('', 'Select a category'), *ConcessionCategory.choices])
    reason = forms.CharField(max_length=1000, widget=forms.Textarea(attrs={'rows': 4}))
    submission_id = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args, kind, **kwargs):
        super().__init__(*args, **kwargs)
        if kind == AdjustmentKind.REFUND:
            del self.fields['category']


class AdjustmentReviewForm(forms.Form):
    decision = forms.ChoiceField(choices=[('approve', 'Approve'), ('reject', 'Reject')], widget=forms.HiddenInput)
    decision_note = forms.CharField(
        label='Review note', max_length=1000, required=False, widget=forms.Textarea(attrs={'rows': 3}),
        help_text='Required when rejecting a request.',
    )
    disbursement_reference = forms.CharField(
        max_length=100, required=False, label='Refund reference',
        help_text='Enter the bank or cheque reference for an offline refund.',
    )

    def __init__(self, *args, payment, **kwargs):
        super().__init__(*args, **kwargs)
        if not payment or payment.payment_mode == PaymentMode.CASH:
            del self.fields['disbursement_reference']

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('decision') == 'reject' and not cleaned.get('decision_note'):
            self.add_error('decision_note', 'Enter the reason for rejection.')
        if 'disbursement_reference' in self.fields and cleaned.get('decision') == 'approve':
            if not cleaned.get('disbursement_reference'):
                self.add_error('disbursement_reference', 'Enter the reference for the completed offline refund.')
        return cleaned
