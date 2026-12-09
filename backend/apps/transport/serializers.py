from rest_framework import serializers
from apps.students.models import ClassEnrollment
from apps.transport.models import Vehicle, Driver, Route, RouteStop, StudentTransportAllocation


class VehicleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Vehicle
        fields = '__all__'


class DriverSerializer(serializers.ModelSerializer):
    class Meta:
        model = Driver
        fields = '__all__'


class RouteStopSerializer(serializers.ModelSerializer):
    class Meta:
        model = RouteStop
        fields = '__all__'


class RouteSerializer(serializers.ModelSerializer):
    stops = RouteStopSerializer(many=True, read_only=True)
    vehicle_number = serializers.ReadOnlyField(source='vehicle.registration_number')
    driver_name = serializers.ReadOnlyField(source='driver.name')

    class Meta:
        model = Route
        fields = ['id', 'name', 'vehicle', 'vehicle_number', 'driver', 'driver_name', 'stops']


class StudentTransportAllocationSerializer(serializers.ModelSerializer):
    student_name = serializers.ReadOnlyField(source='student.full_name')
    stop_name = serializers.ReadOnlyField(source='route_stop.stop_name')
    route_name = serializers.ReadOnlyField(source='route_stop.route.name')

    class Meta:
        model = StudentTransportAllocation
        fields = [
            'id', 'student', 'student_name', 'route_stop', 'stop_name', 'route_name',
            'academic_year', 'is_active', 'created_at',
        ]

    def validate(self, attrs):
        student = attrs.get('student', getattr(self.instance, 'student', None))
        year = attrs.get('academic_year', getattr(self.instance, 'academic_year', None))
        if self.instance is not None and student.pk != self.instance.student_id:
            raise serializers.ValidationError({'student': 'Create a separate allocation for another student.'})
        enrollments = ClassEnrollment.objects.filter(student=student, is_active=True)
        verifying_year = 'academic_year' in attrs or attrs.get('is_active') is True
        if verifying_year and year is not None and not enrollments.filter(academic_year=year).exists():
            raise serializers.ValidationError({'academic_year': 'Select an enrollment year for this student.'})
        if year is None and 'academic_year' not in attrs and self.instance is None:
            current_enrollment = enrollments.filter(academic_year__is_current=True).select_related('academic_year').first()
            if current_enrollment is not None:
                attrs['academic_year'] = current_enrollment.academic_year
        return attrs
