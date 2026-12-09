from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from apps.finance.models import LateFineRule
from apps.finance.policies import LATE_FINE_MANAGE, apply_late_fines, late_fine_candidates
from apps.finance.web_actions import require_global_management
from common.exceptions import SchoolERPException


@never_cache
@login_required(login_url='login')
@require_safe
def late_fine_rules(request):
    require_global_management(request, LATE_FINE_MANAGE)
    rules = list(LateFineRule.objects.select_related('academic_year').order_by('-academic_year__start_date'))
    selected = request.GET.get('rule')
    rule = next((item for item in rules if str(item.pk) == selected), rules[0] if rules else None)
    candidates = late_fine_candidates(rule).select_related('student').order_by('due_date', 'pk') if rule else None
    eligible_count = candidates.count() if candidates is not None else 0
    return render(request, 'dashboard/finance/late_fines.html', {
        'rules': rules, 'selected_rule': rule, 'eligible_count': eligible_count,
        'candidates': candidates[:8] if candidates is not None else (),
        'preview_total': eligible_count * rule.amount if rule else 0,
    })


@never_cache
@login_required(login_url='login')
@require_POST
def post_late_fines(request, pk):
    require_global_management(request, LATE_FINE_MANAGE)
    rule = get_object_or_404(LateFineRule, pk=pk)
    try:
        count = apply_late_fines(rule, request.user)
    except SchoolERPException as exc:
        messages.error(request, str(exc.detail))
    else:
        if count:
            messages.success(request, f'Late fines posted to {count} invoice{"s" if count != 1 else ""}.')
        else:
            messages.info(request, 'No outstanding invoices are eligible for a new late fine.')
    return redirect(reverse('finance-late-fines', query={'rule': pk}))
