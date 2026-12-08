from django import forms

from apps.academics.models import SchoolClass
from apps.admissions.models import AdmissionApplication
from apps.school_config.models import AcademicYear


class AdmissionApplicationEditForm(forms.ModelForm):
    class Meta:
        model = AdmissionApplication
        fields = (
            'academic_year', 'applying_class', 'first_name', 'last_name', 'date_of_birth', 'gender',
            'student_photo', 'aadhaar_number', 'blood_group', 'religion', 'mother_tongue', 'student_email',
            'father_name', 'mother_name', 'guardian_relation', 'guardian_phone', 'alternate_phone',
            'guardian_email', 'father_occupation', 'mother_occupation', 'address', 'city', 'district',
            'state', 'pincode', 'same_as_current_address', 'permanent_address', 'permanent_city',
            'permanent_district', 'permanent_state', 'permanent_pincode', 'previous_school',
            'previous_class', 'previous_percentage', 'category', 'needs_transport', 'needs_hostel',
            'has_sibling_in_school', 'sibling_details', 'medical_conditions', 'declaration_accepted',
        )
        widgets = {
            'date_of_birth': forms.DateInput(attrs={'type': 'date'}),
            'address': forms.Textarea(attrs={'rows': 2}),
            'permanent_address': forms.Textarea(attrs={'rows': 2}),
            'medical_conditions': forms.Textarea(attrs={'rows': 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['academic_year'].queryset = AcademicYear.objects.order_by('-start_date')
        self.fields['mother_name'].required = False
        class_names = list(SchoolClass.objects.order_by('order').values_list('name', flat=True))
        if self.instance.applying_class and self.instance.applying_class not in class_names:
            class_names.append(self.instance.applying_class)
        self.fields['applying_class'] = forms.ChoiceField(
            label='Applying for class', choices=[('', 'Select class'), *((name, name) for name in class_names)],
        )
        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs['class'] = 'form-check-input'
            else:
                field.widget.attrs['class'] = 'form-control' if isinstance(field.widget, (forms.TextInput, forms.Textarea, forms.DateInput, forms.EmailInput, forms.FileInput, forms.NumberInput)) else 'form-select'
