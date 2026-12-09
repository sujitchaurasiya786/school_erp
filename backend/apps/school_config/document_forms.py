from pathlib import Path

from django import forms

from apps.school_config.models import DocumentTemplate, SchoolProfile
from apps.school_config.print_documents import validate_document_text


class SchoolDocumentHeaderForm(forms.ModelForm):
    class Meta:
        model = SchoolProfile
        fields = (
            'school_name', 'logo', 'board', 'affiliation_number', 'school_code',
            'address', 'city', 'state', 'pincode', 'phone', 'email', 'website',
        )
        labels = {'pincode': 'Postal code', 'logo': 'School logo', 'affiliation_number': 'Affiliation number'}
        widgets = {
            'address': forms.Textarea(attrs={'rows': 2}),
            'logo': forms.ClearableFileInput(attrs={'accept': 'image/png,image/jpeg,image/webp'}),
        }
        help_texts = {'logo': 'PNG, JPEG or WebP, up to 2 MB and 4,096 pixels on each side.'}

    def clean_logo(self):
        logo = self.cleaned_data['logo']
        if not logo or not hasattr(logo, 'image'):
            return logo

        allowed_extensions = {'PNG': {'.png'}, 'JPEG': {'.jpg', '.jpeg'}, 'WEBP': {'.webp'}}
        image = logo.image
        extensions = allowed_extensions.get(image.format, set())
        if Path(logo.name).suffix.lower() not in extensions:
            raise forms.ValidationError('Upload a PNG, JPEG or WebP image with its matching extension.')
        if logo.size > 2 * 1024 * 1024 or max(image.size) > 4096:
            raise forms.ValidationError('Use an image no larger than 2 MB and 4,096 pixels on each side.')
        return logo


class DocumentTemplateForm(forms.ModelForm):
    class Meta:
        model = DocumentTemplate
        fields = ('title', 'intro', 'footer', 'signatory', 'show_logo', 'header_alignment')
        labels = {'intro': 'Opening text', 'footer': 'Footer text', 'signatory': 'Signature titles'}
        widgets = {
            'intro': forms.Textarea(attrs={'rows': 4}),
            'footer': forms.Textarea(attrs={'rows': 3}),
            'signatory': forms.Textarea(attrs={'rows': 2}),
        }
        help_texts = {
            'intro': 'Insert a listed placeholder to use a value from the official record.',
            'signatory': 'Use one signature title per line, such as Principal or Accounts Officer.',
        }

    def __init__(self, *args, definition, **kwargs):
        super().__init__(*args, **kwargs)
        self.definition = definition
        for token, label in definition.fields.items():
            self.fields[f'label_{token}'] = forms.CharField(
                label=label, required=False, max_length=120,
                initial=self.instance.field_labels.get(token, label),
            )

    @property
    def content_fields(self):
        return [self[name] for name in ('title', 'intro', 'footer', 'signatory')]

    @property
    def header_fields(self):
        return [self[name] for name in ('show_logo', 'header_alignment')]

    @property
    def label_fields(self):
        return [self[f'label_{token}'] for token in self.definition.fields]

    def clean_intro(self):
        intro = self.cleaned_data['intro']
        validate_document_text(intro, self.definition)
        return intro

    def clean_footer(self):
        footer = self.cleaned_data['footer']
        validate_document_text(footer, self.definition)
        return footer

    def configured_template(self):
        instance = self.save(commit=False)
        instance.field_labels = {
            token: self.cleaned_data[f'label_{token}']
            for token, default in self.definition.fields.items()
            if self.cleaned_data[f'label_{token}'] not in ('', default)
        }
        return instance
