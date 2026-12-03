from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response


@api_view(['GET'])
@permission_classes([AllowAny])
def api_root(request):
    """
    Root endpoint for School ERP REST API v1.
    """
    return Response({
        'status': 'online',
        'system': 'CBSE School ERP System',
        'api_version': 'v1',
        'endpoints': {
            'identity': '/api/v1/identity/',
            'rbac': '/api/v1/rbac/',
            'school_config': '/api/v1/school-config/',
            'admissions': '/api/v1/admissions/',
            'students': '/api/v1/students/',
            'academics': '/api/v1/academics/',
            'attendance': '/api/v1/attendance/',
            'finance': '/api/v1/finance/',
            'examinations': '/api/v1/examinations/',
            'hrms': '/api/v1/hrms/',
            'library': '/api/v1/library/',
            'transport': '/api/v1/transport/',
            'inventory': '/api/v1/inventory/',
            'helpdesk': '/api/v1/helpdesk/',
            'analytics': '/api/v1/analytics/',
        }
    })


# API v1 URLs
api_v1_patterns = [
    path('', api_root, name='api-root'),
    path('identity/', include('apps.identity.urls')),
    path('rbac/', include('apps.rbac.urls')),
    path('school-config/', include('apps.school_config.urls')),
    path('admissions/', include('apps.admissions.urls')),
    path('students/', include('apps.students.urls')),
    path('academics/', include('apps.academics.urls')),
    path('attendance/', include('apps.attendance.urls')),
    path('finance/', include('apps.finance.urls')),
    path('examinations/', include('apps.examinations.urls')),
    path('hrms/', include('apps.hrms.urls')),
    path('library/', include('apps.library.urls')),
    path('transport/', include('apps.transport.urls')),
    path('inventory/', include('apps.inventory.urls')),
    path('helpdesk/', include('apps.helpdesk.urls')),
    path('analytics/', include('apps.analytics.urls')),
]

from config.views import dashboard_view, teacher_dashboard_view, student_dashboard_view, my_profile_view
from common.media_views import serve_private_media
from apps.identity.auth_views import login_view, logout_view, password_change_view
from apps.rbac.web_views import users_list_view

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', dashboard_view, name='home-dashboard'),
    path('dashboard/teacher/', teacher_dashboard_view, name='teacher-dashboard'),
    path('dashboard/student/', student_dashboard_view, name='student-dashboard'),
    path('profile/', my_profile_view, name='my-profile'),
    path('login/', login_view, name='login'),
    path('logout/', logout_view, name='logout'),
    path('password-change/', password_change_view, name='password-change'),
    path('dashboard/rbac/', include('apps.rbac.web_urls')),
    path('dashboard/academics/', include('apps.academics.web_urls')),
    path('dashboard/attendance/', include('apps.attendance.web_urls')),
    path('dashboard/admissions/', include('apps.admissions.web_urls')),
    path('dashboard/students/', include('apps.students.web_urls')),
    path('dashboard/finance/', include('apps.finance.web_urls')),
    path('dashboard/users/', users_list_view, name='identity-users-direct'),
    path('api/v1/', include(api_v1_patterns)),
    path('media/<path:file_path>', serve_private_media, name='private-media'),
]

if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
