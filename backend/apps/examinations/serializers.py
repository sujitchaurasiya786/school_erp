from rest_framework import serializers
from apps.examinations.models import ExamTerm, Assessment, ExamMark


class ExamTermSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExamTerm
        fields = ['id', 'academic_year', 'title', 'exam_type', 'start_date', 'end_date', 'status']
        read_only_fields = ['status']


class AssessmentSerializer(serializers.ModelSerializer):
    subject_name = serializers.ReadOnlyField(source='subject.name')

    class Meta:
        model = Assessment
        fields = ['id', 'term', 'class_name', 'subject', 'subject_name', 'maximum_marks', 'weightage_percent']


class ExamMarkSerializer(serializers.ModelSerializer):
    student_name = serializers.ReadOnlyField(source='student.full_name')
    admission_number = serializers.ReadOnlyField(source='student.admission_number')

    class Meta:
        model = ExamMark
        fields = [
            'id', 'assessment', 'student', 'student_name', 'admission_number',
            'marks_obtained', 'is_absent', 'is_exempt', 'entered_by'
        ]
        read_only_fields = ['id', 'entered_by']

    def validate(self, attrs):
        assessment = attrs.get('assessment', getattr(self.instance, 'assessment', None))
        marks = attrs.get('marks_obtained', getattr(self.instance, 'marks_obtained', None))
        is_absent = attrs.get('is_absent', getattr(self.instance, 'is_absent', False))
        is_exempt = attrs.get('is_exempt', getattr(self.instance, 'is_exempt', False))

        if is_absent and is_exempt:
            raise serializers.ValidationError({'is_exempt': 'A student cannot be both absent and exempt.'})
        if marks is not None:
            if is_absent or is_exempt:
                raise serializers.ValidationError({'marks_obtained': 'Clear marks when marking a student absent or exempt.'})
            if not 0 <= marks <= assessment.maximum_marks:
                raise serializers.ValidationError({'marks_obtained': f'Enter marks between 0 and {assessment.maximum_marks}.'})
        return attrs
