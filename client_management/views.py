from django.views.generic import TemplateView
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib import messages
from django.core.paginator import Paginator
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.models import User
from django.http import JsonResponse, HttpResponse
from django.db.models import Sum, Count, F, DecimalField, Max, Q
from django.db.models.functions import Coalesce
from datetime import timedelta
from django.core.paginator import Paginator
from django.utils.timezone import now
from django.urls import reverse

from .models import *
from finance_management.models import Invoice, InvoiceItem
from .forms import *
from master.models import State, Area, District, VehicleType
from service_management.models import Service
from core.functions import get_auto_id
import json


def _index_to_invoice_prefix(index):
    index = max(index, 0)
    chars = []

    while True:
        index, remainder = divmod(index, 26)
        chars.append(chr(65 + remainder))
        if index == 0:
            break
        index -= 1

    return ''.join(reversed(chars))


def _next_branch_invoice_prefix(company):
    branches = Branch.objects.filter(
        company=company,
    ).order_by('date_added', 'auto_id')

    used_prefixes = {
        (prefix or '').strip().upper()
        for prefix in branches.values_list('invoice_prefix', flat=True)
        if (prefix or '').strip()
    }

    next_index = branches.count()
    prefix = _index_to_invoice_prefix(next_index)
    while prefix in used_prefixes:
        next_index += 1
        prefix = _index_to_invoice_prefix(next_index)

    return prefix


@login_required
def client_list(request):
    search = request.GET.get('search', '').strip()
    queryset = Client.objects.filter(is_deleted=False)
    if search:
        search_filter = (
            Q(company_name__icontains=search) |
            Q(owner_name__icontains=search) |
            Q(phone__icontains=search) |
            Q(email__icontains=search) |
            Q(client_code__icontains=search)
        )
        if search.isdigit():
            search_filter |= Q(auto_id=int(search))
        elif search.upper().startswith('CL-') and search[3:].isdigit():
            search_filter |= Q(auto_id=int(search[3:]))
        elif search.upper().startswith('CL') and search[2:].isdigit():
            search_filter |= Q(auto_id=int(search[2:]))
        queryset = queryset.filter(search_filter)
    paginator = Paginator(queryset.order_by('-date_added'), 10)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'client/list.html', {
        'page_obj': page_obj,
        'search': search
    })


@login_required
def client_activity_list(request):
    from django.utils import timezone
    from core.models import UserProfile
    from datetime import timedelta

    today = timezone.now().date()

    status_filter = request.GET.get('status', 'all').strip().lower()
    days_threshold_str = request.GET.get('days_threshold', '3').strip()
    try:
        days_threshold = int(days_threshold_str)
        if days_threshold < 1:
            days_threshold = 3
    except ValueError:
        days_threshold = 3

    search = request.GET.get('search', '').strip()
    selected_client_id = request.GET.get('client_id', '').strip()

    all_clients = Client.objects.filter(is_deleted=False).select_related('country', 'state')

    activity_data = []
    active_options = []
    inactive_options = []

    for client in all_clients:
        last_app = UserProfile.objects.filter(
            company=client, last_app_open__isnull=False
        ).aggregate(m=Max('last_app_open'))['m']
        last_app_date = last_app.date() if last_app else None

        last_inv_date = Invoice.objects.filter(
            branch__company=client, is_deleted=False
        ).aggregate(m=Max('date'))['m']

        created_date = client.date_added.date() if hasattr(client, 'date_added') and client.date_added else None

        candidates = [d for d in [last_app_date, last_inv_date, created_date] if d is not None]
        latest_activity = max(candidates) if candidates else None

        days_inactive = 999
        is_active = False
        if latest_activity:
            days_inactive = (today - latest_activity).days
            is_active = days_inactive <= days_threshold

        branch_count = client.branches.filter(is_deleted=False).count()

        item = {
            'client': client,
            'company_name': client.company_name,
            'owner_name': client.owner_name,
            'phone': client.phone or '',
            'email': client.email or '',
            'branch_count': branch_count,
            'last_activity': latest_activity,
            'days_inactive': days_inactive,
            'is_active': is_active,
            'last_app_date': last_app_date,
            'last_inv_date': last_inv_date,
        }

        activity_data.append(item)
        if is_active:
            active_options.append({'id': str(client.id), 'name': client.company_name})
        else:
            inactive_options.append({'id': str(client.id), 'name': client.company_name})

    active_options.sort(key=lambda x: x['name'].lower())
    inactive_options.sort(key=lambda x: x['name'].lower())

    filtered_data = activity_data
    if search:
        search_lower = search.lower()
        filtered_data = [
            x for x in filtered_data
            if search_lower in x['company_name'].lower()
            or search_lower in x['owner_name'].lower()
            or search_lower in x['phone'].lower()
            or search_lower in x['email'].lower()
        ]

    if selected_client_id:
        filtered_data = [x for x in filtered_data if str(x['client'].id) == selected_client_id]

    active_list = [x for x in filtered_data if x['is_active']]
    inactive_list = [x for x in filtered_data if not x['is_active']]

    active_list.sort(key=lambda x: (x['days_inactive'], x['company_name'].lower()))
    inactive_list.sort(key=lambda x: (-x['days_inactive'], x['company_name'].lower()))

    total_active_count = sum(1 for x in activity_data if x['is_active'])
    total_inactive_count = sum(1 for x in activity_data if not x['is_active'])
    total_clients_count = len(activity_data)

    context = {
        'active_list': active_list,
        'inactive_list': inactive_list,
        'active_options': active_options,
        'inactive_options': inactive_options,
        'total_active_count': total_active_count,
        'total_inactive_count': total_inactive_count,
        'total_clients_count': total_clients_count,
        'filtered_active_count': len(active_list),
        'filtered_inactive_count': len(inactive_list),
        'status_filter': status_filter,
        'days_threshold': days_threshold,
        'search': search,
        'selected_client_id': selected_client_id,
    }
    return render(request, 'client/activity_list.html', context)


@login_required
def client_create(request):
    form = ClientForm(request.POST or None, request.FILES or None)
    if request.method == 'POST':
        if form.is_valid():
            instance = form.save(commit=False)   
            instance.auto_id = get_auto_id(Client)
            if not instance.client_code:
                instance.client_code = f"CL-{instance.auto_id:03d}"
            instance.creator = request.user
            instance.save()
            form.save_m2m()
            
            # Automatically create default 'Purchase' and 'Salary' expense heads
            try:
                from master.models import ExpenseHead
                for head_name in ['Purchase', 'Salary']:
                    ExpenseHead.objects.create(
                        company=instance,
                        name=head_name,
                        auto_id=get_auto_id(ExpenseHead),
                        creator=request.user
                    )
            except Exception as e:
                pass
            
            # Automatically activate 1-month subscription
            try:
                today = now().date()
                Subscription.objects.create(
                    company=instance,
                    start_date=today,
                    end_date=today + timedelta(days=30),
                    usage_fee=instance.monthly_tariff or 0,
                    no_of_licenses=instance.licenses_count or 1,
                    auto_id=get_auto_id(Subscription),
                    creator=request.user
                )
                messages.success(request, "Client created, 1-month subscription activated, and default expense heads configured successfully.")
            except Exception as e:
                messages.warning(request, f"Client created, but failed to auto-activate subscription: {str(e)}")
                
            return redirect('client_list')

    selected_country_id = request.POST.get('country', '') if request.method == 'POST' else ''
    selected_state_id = request.POST.get('state', '') if request.method == 'POST' else ''
    selected_district_id = request.POST.get('district', '') if request.method == 'POST' else ''
    selected_area_id = request.POST.get('area', '') if request.method == 'POST' else ''

    return render(request, 'client/create.html', {
        'form': form,
        'title': 'Create Client',
        'selected_country_id': selected_country_id,
        'selected_state_id': selected_state_id,
        'selected_district_id': selected_district_id,
        'selected_area_id': selected_area_id,
    })


@login_required
def client_edit(request, id):
    instance = get_object_or_404(Client, id=id, is_deleted=False)
    form = ClientForm(request.POST or None, request.FILES or None, instance=instance)
    if request.method == 'POST':
        if form.is_valid():
            instance = form.save(commit=False)
            if not instance.client_code and instance.auto_id:
                instance.client_code = f"CL-{instance.auto_id:03d}"
            instance.updater = request.user
            instance.save()
            form.save_m2m()
            messages.success(request, "Client updated successfully")
            return redirect('client_list')

    selected_country_id = request.POST.get('country') if request.method == 'POST' else (str(instance.country_id) if instance.country_id else '')
    selected_state_id = request.POST.get('state') if request.method == 'POST' else (str(instance.state_id) if instance.state_id else '')
    selected_district_id = request.POST.get('district') if request.method == 'POST' else (str(instance.district_id) if instance.district_id else '')
    selected_area_id = request.POST.get('area') if request.method == 'POST' else (str(instance.area_id) if instance.area_id else '')

    return render(request, 'client/create.html', {
        'form': form,
        'title': 'Edit Client',
        'selected_country_id': selected_country_id,
        'selected_state_id': selected_state_id,
        'selected_district_id': selected_district_id,
        'selected_area_id': selected_area_id,
    })


@login_required
def company_profile_edit(request):
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "Company profile not found.")
        return redirect('dashboard')

    if not company:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    form = CompanyProfileForm(request.POST or None, request.FILES or None, instance=company)
    if request.method == 'POST':
        if form.is_valid():
            inst = form.save(commit=False)
            inst.updater = request.user
            inst.save()
            messages.success(request, "Company Profile updated successfully.")
            return redirect('company_profile_edit')
        else:
            messages.error(request, "Please correct the errors below.")

    return render(request, 'client/profile_edit.html', {
        'form': form,
        'company': company,
        'title': 'Edit Company Profile'
    })


@login_required
def client_delete(request, id):
    instance = get_object_or_404(Client, id=id)
    instance.is_deleted = True
    instance.save()
    messages.success(request, "Client deleted successfully")
    return redirect('client_list')


def ajax_get_states(request):
    country_id = request.GET.get('country_id')
    states = State.objects.filter(country_id=country_id, is_deleted=False).values('id', 'name')
    return JsonResponse({'states': list(states)})


@login_required
def ajax_get_areas(request):

    district_id = request.GET.get('district_id')

    areas = Area.objects.filter(
        district_id=district_id,
        is_deleted=False
    ).values('id', 'name')

    return JsonResponse({
        'areas': list(areas)
    })

@login_required
def ajax_get_districts(request):

    state_id = request.GET.get('state_id')

    districts = District.objects.filter(
        state_id=state_id,
        is_deleted=False
    ).values('id', 'name')

    return JsonResponse({
        'districts': list(districts)
    })
# ─── Subscription Views ───────────────────────────────────────────────────────

def _soft_delete_superseded_subscriptions(company, keep_id, user, zero_fee_only=False):
    """Soft-delete older transactionless subscriptions superseded by a new subscription."""
    qs = Subscription.objects.filter(
        company=company,
        is_deleted=False,
        renewal_transactions__isnull=True,
    ).exclude(id=keep_id)
    if zero_fee_only:
        qs = qs.filter(usage_fee=0)
    stale_ids = list(qs.values_list('id', flat=True))
    if stale_ids:
        Subscription.objects.filter(id__in=stale_ids).update(is_deleted=True, updater=user)


@login_required
def subscription_list(request):
    search = request.GET.get('search', '')
    queryset = Subscription.objects.filter(
        id__in=Subscription.latest_ids_per_company(),
        is_deleted=False,
    ).select_related('company')
    if search:
        queryset = queryset.filter(company__company_name__icontains=search)
    paginator = Paginator(queryset.order_by('-date_added'), 10)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'subscription/list.html', {
        'page_obj': page_obj,
        'search': search,
    })


@login_required
def subscription_create(request):
    form = SubscriptionForm(request.POST or None)
    if request.method == 'POST':
        if form.is_valid():
            instance = form.save(commit=False)
            instance.auto_id = get_auto_id(Subscription)
            instance.creator = request.user
            instance.save()
            _soft_delete_superseded_subscriptions(
                instance.company, instance.id, request.user
            )
            messages.success(request, "Subscription created successfully")
            return redirect('subscription_list')
    return render(request, 'subscription/create.html', {
        'form': form,
        'title': 'Create Subscription',
    })


@login_required
def subscription_edit(request, id):
    instance = get_object_or_404(Subscription, id=id, is_deleted=False)
    form = SubscriptionForm(request.POST or None, instance=instance)
    if request.method == 'POST':
        if form.is_valid():
            instance = form.save(commit=False)
            instance.updater = request.user
            instance.save()
            messages.success(request, "Subscription updated successfully")
            return redirect('subscription_list')
    return render(request, 'subscription/create.html', {
        'form': form,
        'title': 'Edit Subscription',
    })


@login_required
def subscription_delete(request, id):
    instance = get_object_or_404(Subscription, id=id, is_deleted=False)
    instance.is_deleted = True
    instance.save()
    messages.success(request, "Subscription deleted successfully")
    return redirect('subscription_list')


@login_required
def subscription_expired_list(request):
    from django.utils import timezone
    search = request.GET.get('search', '')
    today = timezone.now().date()
    
    active_sub_company_ids = Subscription.objects.filter(
        start_date__lte=today,
        end_date__gte=today,
        is_deleted=False
    ).values_list('company_id', flat=True)
    
    queryset = Client.objects.filter(is_deleted=False).exclude(id__in=active_sub_company_ids)
    
    if search:
        queryset = queryset.filter(company_name__icontains=search)
        
    paginator = Paginator(queryset.order_by('company_name'), 10)
    page_obj = paginator.get_page(request.GET.get('page'))
    
    expired_companies_data = []
    for client in page_obj:
        last_sub = Subscription.objects.filter(company=client, is_deleted=False).order_by('-end_date').first()
        days_expired = None
        if last_sub:
            days_expired = (today - last_sub.end_date).days
        expired_companies_data.append({
            'client': client,
            'last_subscription': last_sub,
            'days_expired': days_expired
        })
        
    return render(request, 'subscription/expired_list.html', {
        'page_obj': page_obj,
        'expired_companies_data': expired_companies_data,
        'search': search,
    })


@login_required
def subscription_renew(request, client_id):
    from django.utils import timezone
    client = get_object_or_404(Client, id=client_id, is_deleted=False)
    last_sub = Subscription.objects.filter(company=client, is_deleted=False).order_by('-end_date').first()
    
    today = timezone.now().date()
    
    if last_sub:
        initial_data = {
            'start_date': max(last_sub.end_date + timedelta(days=1), today),
            'end_date': max(last_sub.end_date + timedelta(days=1), today) + timedelta(days=365),
            'usage_fee': last_sub.usage_fee,
            'no_of_licenses': last_sub.no_of_licenses,
            'whatsapp_integration': last_sub.whatsapp_integration,
            'bulk_sms': last_sub.bulk_sms,
            'email_integration': last_sub.email_integration,
            'bluetooth_printing': last_sub.bluetooth_printing,
            'tally_integration': last_sub.tally_integration,
            'payment_method': 'UPI',
            'amount_paid': last_sub.usage_fee,
        }
    else:
        initial_data = {
            'start_date': today,
            'end_date': today + timedelta(days=365),
            'usage_fee': client.monthly_tariff or 0,
            'no_of_licenses': client.licenses_count or 1,
            'whatsapp_integration': False,
            'bulk_sms': False,
            'email_integration': False,
            'bluetooth_printing': False,
            'tally_integration': False,
            'payment_method': 'UPI',
            'amount_paid': client.monthly_tariff or 0,
        }
        
    form = RenewalForm(request.POST or None, initial=initial_data)
    if request.method == 'POST':
        if form.is_valid():
            subscription = Subscription.objects.create(
                company=client,
                start_date=form.cleaned_data['start_date'],
                end_date=form.cleaned_data['end_date'],
                usage_fee=form.cleaned_data['usage_fee'],
                no_of_licenses=form.cleaned_data['no_of_licenses'],
                whatsapp_integration=form.cleaned_data['whatsapp_integration'],
                bulk_sms=form.cleaned_data['bulk_sms'],
                email_integration=form.cleaned_data['email_integration'],
                bluetooth_printing=form.cleaned_data['bluetooth_printing'],
                tally_integration=form.cleaned_data['tally_integration'],
                auto_id=get_auto_id(Subscription),
                creator=request.user
            )
            
            RenewalTransaction.objects.create(
                company=client,
                subscription=subscription,
                payment_method=form.cleaned_data['payment_method'],
                amount_paid=form.cleaned_data['amount_paid'],
                transaction_id=form.cleaned_data['transaction_id'],
                remarks=form.cleaned_data['remarks'],
                auto_id=get_auto_id(RenewalTransaction),
                creator=request.user
            )
            _soft_delete_superseded_subscriptions(
                client, subscription.id, request.user, zero_fee_only=True
            )
            
            messages.success(request, f"Subscription renewed successfully for {client.company_name}.")
            return redirect('subscription_expired_list')
            
    return render(request, 'subscription/renew.html', {
        'form': form,
        'client': client,
        'last_sub': last_sub,
        'title': f"Renew Subscription - {client.company_name}"
    })


@login_required
def renewal_transaction_list(request):
    search = request.GET.get('search', '')
    queryset = RenewalTransaction.objects.filter(is_deleted=False).select_related('company', 'subscription')
    
    if search:
        queryset = queryset.filter(company__company_name__icontains=search)
        
    paginator = Paginator(queryset.order_by('-date_added'), 10)
    page_obj = paginator.get_page(request.GET.get('page'))
    
    return render(request, 'subscription/transaction_list.html', {
        'page_obj': page_obj,
        'search': search,
    })


# ==========================================
# BRANCH MANAGEMENT
# ==========================================

@login_required
def branch_list(request):
    search = request.GET.get('search', '')
    
    # Restrict to Company Admin's company
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')
        
    branches = Branch.objects.filter(is_deleted=False, company=company).order_by('-date_added')
    
    if search:
        branches = branches.filter(name__icontains=search)
        
    paginator = Paginator(branches, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    
    return render(request, 'branch/list.html', {
        'page_obj': page_obj,
        'search': search,
        'title': 'Branches',
    })

@login_required
def branch_create(request):
    form = BranchForm(request.POST or None, request.FILES or None, request=request)
    if request.method == 'POST':
        if form.is_valid():
            branch = form.save(commit=False)
            branch.auto_id = get_auto_id(Branch)
            branch.creator = request.user

            # Auto-assign the next available branch invoice prefix.
            try:
                company = request.user.profile.company
                branch.invoice_prefix = _next_branch_invoice_prefix(company)
            except Exception:
                pass

            branch.save()
            form.save_m2m()
            messages.success(request, "Branch created successfully")
            return redirect('branch_list')
        else:
            messages.error(request, "Please correct the errors below.")
            
    return render(request, 'branch/create.html', {
        'form': form,
        'title': 'Create Branch',
    })

@login_required
def branch_edit(request, id):
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    instance = get_object_or_404(Branch, id=id, company=company, is_deleted=False)
    form = BranchForm(request.POST or None, request.FILES or None, instance=instance, request=request)
    
    if request.method == 'POST':
        if form.is_valid():
            branch = form.save(commit=False)
            branch.updater = request.user
            branch.save()
            form.save_m2m()
            messages.success(request, "Branch updated successfully")
            return redirect('branch_list')
        else:
            messages.error(request, "Please correct the errors below.")
            
    return render(request, 'branch/create.html', {
        'form': form,
        'title': 'Edit Branch',
        'is_edit': True,
    })

@login_required
def branch_delete(request, id):
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    instance = get_object_or_404(Branch, id=id, company=company, is_deleted=False)
    instance.is_deleted = True
    instance.save()
    messages.success(request, "Branch deleted successfully")
    return redirect('branch_list')


@login_required
def branch_services_configure(request, id=None):
    from django.urls import reverse
    company = getattr(getattr(request.user, 'profile', None), 'company', None)
    role = getattr(getattr(request.user.profile, 'role', None), 'name', '')

    branches = None
    if role == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch') and request.user.managed_branch:
        instance = request.user.managed_branch
    else:
        if company:
            branches = Branch.objects.filter(is_deleted=False, company=company).order_by('name')
        else:
            branches = Branch.objects.filter(is_deleted=False).order_by('name')
            
        if id:
            instance = get_object_or_404(Branch, id=id, is_deleted=False)
        else:
            selected_branch_id = request.GET.get('branch_id') or request.POST.get('branch_id')
            if selected_branch_id:
                instance = get_object_or_404(Branch, id=selected_branch_id, is_deleted=False)
            elif branches and branches.exists():
                instance = branches.first()
            else:
                instance = None

    if not instance:
        messages.error(request, "No branch found. Please create a branch first.")
        return redirect('branch_create')

    from service_management.models import ServiceType, BranchServiceCategory, Service, BranchService, CompanyService

    categories = ServiceType.objects.filter(is_deleted=False).order_by('name')

    enabled_slugs = set(
        BranchServiceCategory.objects.filter(
            branch=instance, is_enabled=True, is_deleted=False
        ).values_list('service_type__slug', flat=True)
    )

    if request.method == 'POST':
        selected_slugs = request.POST.getlist('enabled_categories')

        for st in categories:
            if not st.slug:
                continue
            should_enable = st.slug in selected_slugs

            bsc, created = BranchServiceCategory.objects.get_or_create(
                branch=instance,
                service_type=st,
                defaults={'auto_id': get_auto_id(BranchServiceCategory), 'creator': request.user}
            )
            bsc.is_enabled = should_enable
            bsc.updater = request.user
            bsc.save()

            # Synchronize services under this category to BranchService & CompanyService
            cat_services = Service.objects.filter(service_type=st, is_active=True, is_deleted=False)
            if should_enable:
                for svc in cat_services:
                    if instance.company:
                        cs, _ = CompanyService.objects.get_or_create(
                            company=instance.company,
                            service=svc,
                            defaults={'auto_id': get_auto_id(CompanyService), 'creator': request.user, 'is_enabled': True}
                        )
                        if not cs.is_enabled:
                            cs.is_enabled = True
                            cs.save()

                    bs, _ = BranchService.objects.get_or_create(
                        branch=instance,
                        service=svc,
                        defaults={'auto_id': get_auto_id(BranchService), 'creator': request.user, 'is_enabled': True}
                    )
                    if not bs.is_enabled:
                        bs.is_enabled = True
                        bs.save()
            else:
                for svc in cat_services:
                    BranchService.objects.filter(branch=instance, service=svc).update(is_enabled=False)

        messages.success(request, f"Service categories for branch '{instance.name}' configured successfully.")
        return redirect(f"{reverse('enable_categories')}?branch_id={instance.id}")

    return render(request, 'branch/configure_services.html', {
        'branch': instance,
        'branches': branches,
        'categories': categories,
        'enabled_slugs': enabled_slugs,
        'title': f'Enable Categories — {instance.name}'
    })



# ==========================================
# STAFF MANAGEMENT
# ==========================================

@login_required
def staff_list(request):
    search = request.GET.get('search', '')
    
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')
        
    staffs = Staff.objects.filter(is_deleted=False, company=company).order_by('-date_added')
    
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        staffs = staffs.filter(branch=request.user.managed_branch)
    
    if search:
        staffs = staffs.filter(name__icontains=search)
        
    paginator = Paginator(staffs, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    
    return render(request, 'staff/list.html', {
        'page_obj': page_obj,
        'search': search,
        'title': 'Staff',
    })

@login_required
def staff_create(request):
    form = StaffForm(request.POST or None, request.FILES or None, request=request)
    services = Service.objects.filter(is_active=True, is_deleted=False).order_by('name')
    vehicle_types = VehicleType.objects.filter(is_active=True, is_deleted=False).order_by('name')
    if request.method == 'POST':
        if form.is_valid():
            staff = form.save(commit=False)
            staff.auto_id = get_auto_id(Staff)
            staff.creator = request.user
            staff.save()
            # Handle commission data
            commission_json = request.POST.get('commission_data', '[]')
            try:
                commission_data = json.loads(commission_json)
            except (json.JSONDecodeError, ValueError):
                commission_data = []
            if staff.salary_mode == Staff.SALARY_MODE_COMMISSION:
                form.save_commissions(staff, commission_data)
            messages.success(request, "Staff member created successfully")
            return redirect('staff_list')
        else:
            messages.error(request, "Please correct the errors below.")
            
    return render(request, 'staff/create.html', {
        'form': form,
        'title': 'Create Staff',
        'services': services,
        'vehicle_types': vehicle_types,
    })

@login_required
def staff_edit(request, id):
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    instance = get_object_or_404(Staff, id=id, company=company, is_deleted=False)
    form = StaffForm(request.POST or None, request.FILES or None, instance=instance, request=request)
    
    if request.method == 'POST':
        if form.is_valid():
            staff = form.save(commit=False)
            staff.updater = request.user
            staff.save()
            messages.success(request, "Staff member updated successfully")
            return redirect('staff_list')
        else:
            messages.error(request, "Please correct the errors below.")
            
    return render(request, 'staff/create.html', {
        'form': form,
        'title': 'Edit Staff',
        'is_edit': True,
    })

@login_required
def staff_salary_list(request):
    search = request.GET.get('search', '')
    
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')
        
    staffs = Staff.objects.filter(is_deleted=False, company=company).order_by('-date_added')
    
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        staffs = staffs.filter(branch=request.user.managed_branch)
    
    if search:
        staffs = staffs.filter(name__icontains=search)
        
    paginator = Paginator(staffs, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    
    return render(request, 'staff/salary_list.html', {
        'page_obj': page_obj,
        'search': search,
        'title': 'Salary Settings',
    })

@login_required
def staff_salary_edit(request, id):
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    instance = get_object_or_404(Staff, id=id, company=company, is_deleted=False)
    form = StaffSalaryForm(request.POST or None, instance=instance, request=request)
    
    if request.method == 'POST':
        if form.is_valid():
            staff = form.save(commit=False)
            staff.updater = request.user
            staff.save()
            
            # Clear commissions if any exist
            StaffCommission.objects.filter(staff=staff).delete()
                
            messages.success(request, f"Salary settings updated for {staff.name}")
            return redirect('staff_salary_list')
        else:
            messages.error(request, "Please correct the errors below.")
            
    return render(request, 'staff/salary_edit.html', {
        'form': form,
        'staff': instance,
        'title': f'Manage Salary - {instance.name}',
    })

@login_required
def staff_delete(request, id):
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    instance = get_object_or_404(Staff, id=id, company=company, is_deleted=False)
    instance.is_deleted = True
    instance.save()
    messages.success(request, "Staff member deleted successfully")
    return redirect('staff_list')


# -------------------------------------------------------------------------
# Staff Payslips & Salary Management
# -------------------------------------------------------------------------
import calendar
from datetime import date as d_date, datetime as d_datetime
from decimal import Decimal

def _get_staff_payslip_data(company, staff, year, month):
    """Calculates/updates monthly payslip data for a staff member."""
    from master.models import ExpenseEntry, ExpenseHead, Expense
    month_start = d_date(year, month, 1)
    days_in_month = calendar.monthrange(year, month)[1]
    month_end = d_date(year, month, days_in_month)

    # 1. Check existing payslip record
    payslip = StaffPayslip.objects.filter(
        staff=staff,
        salary_month=month_start,
        is_deleted=False
    ).first()

    # 2. Leave days from StaffLeave
    leaves_qs = StaffLeave.objects.filter(
        staff=staff,
        status='APPROVED',
        is_deleted=False,
        start_date__lte=month_end,
        end_date__gte=month_start
    )
    total_leave_days = Decimal('0.0')
    for l in leaves_qs:
        s = max(l.start_date, month_start)
        e = min(l.end_date, month_end)
        days = (e - s).days + 1
        total_leave_days += Decimal(str(days))

    total_days = Decimal(str(days_in_month))
    if payslip:
        working_days = payslip.working_days
        leave_days = payslip.leave_days
        basic_salary = payslip.basic_salary
        daily_wage_rate = payslip.daily_wage_rate
        allowances = payslip.allowances
        commissions = payslip.commissions
        other_deductions = payslip.other_deductions
        remarks = payslip.remarks or ''
    else:
        leave_days = total_leave_days
        working_days = max(Decimal('0.0'), total_days - leave_days)
        if staff.salary_mode == Staff.SALARY_MODE_WAGE:
            daily_wage_rate = staff.daily_wage or Decimal('0.00')
            basic_salary = daily_wage_rate * working_days
        else:
            basic_salary = staff.monthly_salary or Decimal('0.00')
            daily_wage_rate = (basic_salary / total_days) if total_days > 0 else Decimal('0.00')
        allowances = Decimal('0.00')
        commissions = Decimal('0.00')
        other_deductions = Decimal('0.00')
        remarks = ''

    # 3. Advance entries
    adv_qs = ExpenseEntry.objects.filter(
        company=company,
        staff=staff,
        is_deleted=False
    ).filter(
        Q(salary_payment_type='ADVANCE', salary_month=month_start) |
        Q(salary_payment_type='ADVANCE', expense_date__range=(month_start, month_end)) |
        Q(expense__expense_head__name__iexact='Salary Advance', expense_date__range=(month_start, month_end))
    ).distinct().order_by('expense_date')

    advances_list = []
    total_advance = Decimal('0.00')
    for adv in adv_qs:
        amt = adv.paid_amount if (adv.paid_amount is not None and adv.paid_amount > 0) else adv.amount
        amt = amt or Decimal('0.00')
        total_advance += amt
        advances_list.append({
            'id': str(adv.id),
            'auto_id': adv.auto_id,
            'date': adv.expense_date,
            'amount': amt,
            'mode': adv.payment_mode,
            'bank': adv.bank_account.bank_name if adv.bank_account else '',
            'remarks': adv.remarks or '',
        })

    # 4. Salary payments made
    sal_qs = ExpenseEntry.objects.filter(
        company=company,
        staff=staff,
        is_deleted=False
    ).exclude(
        id__in=[a['id'] for a in advances_list]
    ).exclude(
        salary_payment_type='ADVANCE'
    ).filter(
        Q(salary_payment_type='SALARY', salary_month=month_start) |
        (
            Q(expense__expense_head__name__in=['Salary & Wages', 'Salary']) &
            Q(expense_date__range=(month_start, month_end)) &
            (Q(salary_month=month_start) | Q(salary_month__isnull=True))
        )
    ).distinct().order_by('expense_date')

    payments_list = []
    total_paid = Decimal('0.00')
    for sal in sal_qs:
        amt = sal.paid_amount if (sal.paid_amount is not None and sal.paid_amount > 0) else sal.amount
        amt = amt or Decimal('0.00')
        total_paid += amt
        payments_list.append({
            'id': str(sal.id),
            'auto_id': sal.auto_id,
            'date': sal.expense_date,
            'amount': amt,
            'mode': sal.payment_mode,
            'bank': sal.bank_account.bank_name if sal.bank_account else '',
            'remarks': sal.remarks or '',
        })

    # 5. Calculations
    gross_salary = basic_salary + allowances + commissions
    total_deductions = total_advance + other_deductions
    net_salary = max(Decimal('0.00'), gross_salary - total_deductions)
    balance_amount = max(Decimal('0.00'), net_salary - total_paid)

    if net_salary > 0 and total_paid >= net_salary:
        payment_status = 'PAID'
    elif total_paid > 0:
        payment_status = 'PARTIAL'
    else:
        payment_status = 'UNPAID'

    # Auto-update payslip record if exists
    if payslip:
        payslip.gross_salary = gross_salary
        payslip.advance_deduction = total_advance
        payslip.total_deductions = total_deductions
        payslip.net_salary = net_salary
        payslip.paid_amount = total_paid
        payslip.balance_amount = balance_amount
        payslip.payment_status = payment_status
        payslip.save()

    return {
        'payslip': payslip,
        'staff': staff,
        'salary_month': month_start,
        'year': year,
        'month': month,
        'month_name': month_start.strftime('%B %Y'),
        'total_days': total_days,
        'working_days': working_days,
        'leave_days': leave_days,
        'daily_wage_rate': daily_wage_rate,
        'basic_salary': basic_salary,
        'allowances': allowances,
        'commissions': commissions,
        'gross_salary': gross_salary,
        'advance_deduction': total_advance,
        'other_deductions': other_deductions,
        'total_deductions': total_deductions,
        'net_salary': net_salary,
        'paid_amount': total_paid,
        'balance_amount': balance_amount,
        'payment_status': payment_status,
        'advances': advances_list,
        'payments': payments_list,
        'remarks': remarks,
    }


@login_required
def staff_payslip_list(request):
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    today = now().date()
    try:
        year = int(request.GET.get('year', today.year))
    except (ValueError, TypeError):
        year = today.year
    try:
        month = int(request.GET.get('month', today.month))
    except (ValueError, TypeError):
        month = today.month

    if month < 1:
        month = 1
    elif month > 12:
        month = 12

    # Branch filtering
    role = getattr(getattr(request.user, 'profile', None), 'role', None)
    role_name = role.name if role else None
    branches = None
    managed_branch = None

    if role_name == 'COMPANY_ADMIN':
        branches = Branch.objects.filter(company=company, is_deleted=False).order_by('name')
        branch_id = request.GET.get('branch_id', '').strip()
    else:
        managed_branch = getattr(request.user, 'managed_branch', None)
        if not managed_branch and hasattr(request.user, 'profile') and request.user.profile.company:
            managed_branch = Branch.objects.filter(company=company, is_deleted=False).first()
        branch_id = str(managed_branch.id) if managed_branch else ''

    staff_qs = Staff.objects.filter(company=company, is_deleted=False).select_related('branch')
    if branch_id and branch_id.lower() != 'all':
        staff_qs = staff_qs.filter(branch_id=branch_id)

    search = request.GET.get('search', '').strip()
    if search:
        staff_qs = staff_qs.filter(Q(name__icontains=search) | Q(employee_id__icontains=search))

    staff_qs = staff_qs.order_by('name')

    currency_symbol = '₹'
    if company and getattr(company, 'country', None) and company.country.currency_symbol:
        currency_symbol = company.country.currency_symbol

    # Calculate payslip data for each staff member
    staff_payslips = []
    tot_gross = Decimal('0.00')
    tot_advance = Decimal('0.00')
    tot_net = Decimal('0.00')
    tot_paid = Decimal('0.00')
    tot_balance = Decimal('0.00')

    for st in staff_qs:
        data = _get_staff_payslip_data(company, st, year, month)
        staff_payslips.append(data)
        tot_gross += data['gross_salary']
        tot_advance += data['advance_deduction']
        tot_net += data['net_salary']
        tot_paid += data['paid_amount']
        tot_balance += data['balance_amount']

    # Month navigation helpers
    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    next_month = month + 1 if month < 12 else 1
    next_year = year if month < 12 else year + 1

    from master.models import BankAccount
    bank_accounts = BankAccount.objects.filter(company=company, is_active=True, is_deleted=False).order_by('bank_name')

    current_month_date = d_date(year, month, 1)

    return render(request, 'staff/payslip_list.html', {
        'title': 'Staff Payslips & Payroll',
        'staff_payslips': staff_payslips,
        'year': year,
        'month': month,
        'current_month_date': current_month_date,
        'month_name': current_month_date.strftime('%B %Y'),
        'prev_month': prev_month,
        'prev_year': prev_year,
        'next_month': next_month,
        'next_year': next_year,
        'branches': branches,
        'branch_id': branch_id,
        'search': search,
        'currency_symbol': currency_symbol,
        'bank_accounts': bank_accounts,
        'tot_gross': tot_gross,
        'tot_advance': tot_advance,
        'tot_net': tot_net,
        'tot_paid': tot_paid,
        'tot_balance': tot_balance,
        'years_list': list(range(today.year - 2, today.year + 3)),
        'months_list': [(m, d_date(2000, m, 1).strftime('%B')) for m in range(1, 13)],
    })


@login_required
def staff_payslip_quick_pay(request):
    """Processes quick salary or advance payment via ExpenseEntry."""
    if request.method != 'POST':
        return redirect('staff_payslip_list')

    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    staff_id = request.POST.get('staff_id')
    pay_type = request.POST.get('pay_type', 'SALARY').upper() # 'SALARY' or 'ADVANCE'
    amount_raw = request.POST.get('amount')
    payment_mode = request.POST.get('payment_mode', 'CASH').upper()
    bank_account_id = request.POST.get('bank_account') or None
    expense_date = request.POST.get('expense_date') or now().date().strftime('%Y-%m-%d')
    remarks = request.POST.get('remarks', '').strip()

    try:
        year = int(request.POST.get('year', now().year))
        month = int(request.POST.get('month', now().month))
    except (ValueError, TypeError):
        year, month = now().year, now().month

    staff = get_object_or_404(Staff, id=staff_id, company=company, is_deleted=False)

    try:
        amount = Decimal(str(amount_raw))
        if amount <= 0:
            raise ValueError
    except (ValueError, TypeError):
        messages.error(request, "Please enter a valid positive amount.")
        return redirect(f"{reverse('staff_payslip_list')}?year={year}&month={month}")

    from master.models import ExpenseHead, Expense, ExpenseEntry, BankAccount

    # All staff payments recorded under 'Salary & Wages'
    head_name = 'Salary & Wages'
    type_display = 'Salary Advance' if pay_type == 'ADVANCE' else 'Salary'

    head = ExpenseHead.objects.filter(
        Q(company=company) | Q(company__isnull=True),
        name__iexact=head_name,
        is_deleted=False
    ).first()
    if not head:
        head = ExpenseHead.objects.create(
            name=head_name,
            company=company,
            auto_id=get_auto_id(ExpenseHead),
            creator=request.user
        )

    expense, _ = Expense.objects.get_or_create(
        expense_head=head,
        name=staff.name,
        defaults={
            'auto_id': get_auto_id(Expense),
            'creator': request.user
        }
    )

    bank_account = None
    if payment_mode == 'BANK':
        if not bank_account_id:
            messages.error(request, "Please select a bank account when paying via Bank.")
            return redirect(f"{reverse('staff_payslip_list')}?year={year}&month={month}")
        bank_account = get_object_or_404(BankAccount, id=bank_account_id, company=company, is_deleted=False)
        bank_account.current_balance = Decimal(str(bank_account.current_balance)) - amount
        bank_account.save()
    else:
        payment_mode = 'CASH'

    salary_month_date = d_date(year, month, 1)

    ExpenseEntry.objects.create(
        auto_id=get_auto_id(ExpenseEntry),
        creator=request.user,
        company=company,
        branch=staff.branch,
        expense=expense,
        amount=amount,
        paid_amount=amount,
        payment_mode=payment_mode,
        bank_account=bank_account,
        expense_date=expense_date,
        remarks=remarks or f"{type_display} for {salary_month_date.strftime('%B %Y')}",
        staff=staff,
        salary_payment_type=pay_type,
        salary_month=salary_month_date
    )

    # Sync payslip
    _get_staff_payslip_data(company, staff, year, month)

    messages.success(request, f"Successfully recorded {type_display} of {amount} for {staff.name}.")
    return redirect(f"{reverse('staff_payslip_list')}?year={year}&month={month}")


@login_required
def staff_payslip_detail(request, staff_id, year, month):
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    staff = get_object_or_404(Staff, id=staff_id, company=company, is_deleted=False)
    data = _get_staff_payslip_data(company, staff, year, month)

    if request.method == 'POST':
        allowances_raw = request.POST.get('allowances', '0.00')
        other_deductions_raw = request.POST.get('other_deductions', '0.00')
        working_days_raw = request.POST.get('working_days', str(data['working_days']))
        leave_days_raw = request.POST.get('leave_days', str(data['leave_days']))
        remarks = request.POST.get('remarks', '').strip()

        try:
            allowances = Decimal(str(allowances_raw))
        except Exception:
            allowances = Decimal('0.00')
        try:
            other_deductions = Decimal(str(other_deductions_raw))
        except Exception:
            other_deductions = Decimal('0.00')
        try:
            working_days = Decimal(str(working_days_raw))
        except Exception:
            working_days = data['working_days']
        try:
            leave_days = Decimal(str(leave_days_raw))
        except Exception:
            leave_days = data['leave_days']

        month_start = d_date(year, month, 1)
        payslip, created = StaffPayslip.objects.get_or_create(
            staff=staff,
            salary_month=month_start,
            defaults={
                'auto_id': get_auto_id(StaffPayslip),
                'creator': request.user,
                'company': company,
                'branch': staff.branch,
                'payslip_number': f"PAY-{year}{month:02d}-{staff.employee_id or staff.id.hex[:6].upper()}",
                'salary_mode': staff.salary_mode,
                'basic_salary': data['basic_salary'],
                'daily_wage_rate': data['daily_wage_rate'],
                'total_days': calendar.monthrange(year, month)[1],
            }
        )

        payslip.working_days = working_days
        payslip.leave_days = leave_days
        payslip.allowances = allowances
        payslip.other_deductions = other_deductions
        payslip.remarks = remarks
        payslip.updater = request.user

        # Re-calc basic if wage mode
        if staff.salary_mode == Staff.SALARY_MODE_WAGE:
            payslip.basic_salary = payslip.daily_wage_rate * working_days

        payslip.gross_salary = payslip.basic_salary + allowances + data['commissions']
        payslip.advance_deduction = data['advance_deduction']
        payslip.total_deductions = data['advance_deduction'] + other_deductions
        payslip.net_salary = max(Decimal('0.00'), payslip.gross_salary - payslip.total_deductions)
        payslip.paid_amount = data['paid_amount']
        payslip.balance_amount = max(Decimal('0.00'), payslip.net_salary - data['paid_amount'])

        if payslip.net_salary > 0 and payslip.paid_amount >= payslip.net_salary:
            payslip.payment_status = 'PAID'
        elif payslip.paid_amount > 0:
            payslip.payment_status = 'PARTIAL'
        else:
            payslip.payment_status = 'UNPAID'

        payslip.save()
        messages.success(request, f"Payslip updated successfully for {staff.name}.")
        return redirect('staff_payslip_detail', staff_id=staff.id, year=year, month=month)

    currency_symbol = '₹'
    if company and getattr(company, 'country', None) and company.country.currency_symbol:
        currency_symbol = company.country.currency_symbol

    from master.models import BankAccount
    bank_accounts = BankAccount.objects.filter(company=company, is_active=True, is_deleted=False).order_by('bank_name')

    context = {
        **data,
        'title': f"Payslip - {staff.name} ({data['month_name']})",
        'currency_symbol': currency_symbol,
        'bank_accounts': bank_accounts,
    }
    return render(request, 'staff/payslip_detail.html', context)


@login_required
def staff_payslip_pdf(request, staff_id, year, month):
    import os, sys
    if sys.platform == 'darwin':
        os.environ['DYLD_FALLBACK_LIBRARY_PATH'] = '/opt/homebrew/lib:' + os.environ.get('DYLD_FALLBACK_LIBRARY_PATH', '')
    from weasyprint import HTML
    from django.template.loader import render_to_string

    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    staff = get_object_or_404(Staff, id=staff_id, company=company, is_deleted=False)
    data = _get_staff_payslip_data(company, staff, year, month)

    # Ensure a saved payslip record exists
    month_start = d_date(year, month, 1)
    payslip = data['payslip']
    if not payslip:
        payslip = StaffPayslip.objects.create(
            auto_id=get_auto_id(StaffPayslip),
            creator=request.user,
            company=company,
            branch=staff.branch,
            staff=staff,
            payslip_number=f"PAY-{year}{month:02d}-{staff.employee_id or staff.id.hex[:6].upper()}",
            salary_month=month_start,
            salary_mode=staff.salary_mode,
            basic_salary=data['basic_salary'],
            daily_wage_rate=data['daily_wage_rate'],
            total_days=int(data['total_days']),
            working_days=data['working_days'],
            leave_days=data['leave_days'],
            allowances=data['allowances'],
            commissions=data['commissions'],
            gross_salary=data['gross_salary'],
            advance_deduction=data['advance_deduction'],
            other_deductions=data['other_deductions'],
            total_deductions=data['total_deductions'],
            net_salary=data['net_salary'],
            paid_amount=data['paid_amount'],
            balance_amount=data['balance_amount'],
            payment_status=data['payment_status'],
            remarks=data['remarks'],
        )
        data['payslip'] = payslip

    currency_symbol = '₹'
    if company and getattr(company, 'country', None) and company.country.currency_symbol:
        currency_symbol = company.country.currency_symbol

    company_logo = None
    if company:
        logo_field = getattr(company, 'logo_color', None) or getattr(company, 'logo_bw', None)
        if logo_field:
            try:
                if hasattr(logo_field, 'path') and os.path.exists(logo_field.path):
                    company_logo = 'file://' + os.path.abspath(logo_field.path)
                elif hasattr(logo_field, 'url'):
                    company_logo = request.build_absolute_uri(logo_field.url)
            except Exception:
                pass

    context = {
        **data,
        'company': company,
        'branch': staff.branch,
        'company_logo': company_logo,
        'currency_symbol': currency_symbol,
        'generated_date': now().date().strftime('%d %b %Y'),
    }

    html_content = render_to_string('staff/payslip_pdf.html', context)
    pdf = HTML(string=html_content, base_url=request.build_absolute_uri('/')).write_pdf()

    clean_name = ''.join(c for c in staff.name if c.isalnum() or c in ' _-').strip().replace(' ', '_')
    filename = f"Payslip_{clean_name}_{year}_{month:02d}.pdf"

    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return response


@login_required
def customer_type_list(request):
    data = CustomerType.objects.filter(is_deleted=False)
    return render(request, 'customer_type/list.html', {'data': data})


@login_required
def customer_type_create(request):
    form = CustomerTypeForm(request.POST or None)

    if request.method == 'POST':
        if form.is_valid():
            instance = form.save(commit=False)
            instance.auto_id = get_auto_id(CustomerType)
            instance.save()
            messages.success(request, "Customer Type created successfully")
            return redirect('customer_type_list')

    return render(request, 'customer_type/create.html', {
        'form': form,
        'title': 'Create Customer Type'
    })


@login_required
def customer_type_edit(request, id):
    instance = get_object_or_404(CustomerType, id=id, is_deleted=False)

    form = CustomerTypeForm(request.POST or None, instance=instance)

    if form.is_valid():
        instance = form.save(commit=False)
        instance.updater = request.user
        instance.save()
        messages.success(request, "Customer Type updated successfully")
        return redirect('customer_type_list')

    return render(request, 'customer_type/create.html', {
        'form': form,
        'title': 'Edit Customer Type'
    })


@login_required
def customer_type_delete(request, id):
    instance = get_object_or_404(CustomerType, id=id)
    instance.is_deleted = True
    instance.save()
    messages.success(request, "Customer Type deleted successfully")
    return redirect('customer_type_list')

# ==========================================
# CUSTOMER MANAGEMENT
# ==========================================

from .models import Customer, CustomerVehicle
from .forms import CustomerForm, CustomerVehicleForm
from master.models import VehicleTypeModel

@login_required
def customer_list(request):
    search = request.GET.get('search', '')
    
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')
        
    customers = Customer.objects.filter(is_deleted=False, company=company).order_by('-date_added')
    
    # Restrict to branch if BRANCH_ADMIN
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        customers = customers.filter(branch=request.user.managed_branch)
    
    if search:
        customers = customers.filter(
            Q(name__icontains=search) |
            Q(phone__icontains=search) |
            Q(whatsapp_number__icontains=search) |
            Q(email__icontains=search) |
            Q(tax_number__icontains=search) |
            Q(tin_number__icontains=search) |
            Q(vehicles__vehicle_number__icontains=search)
        ).distinct()
        
    paginator = Paginator(customers, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    
    branches = Branch.objects.filter(company=company, is_deleted=False)
    
    return render(request, 'customer/list.html', {
        'page_obj': page_obj,
        'search': search,
        'branches': branches,
        'title': 'Customers',
    })

@login_required
def customer_create(request):
    # Allow both COMPANY_ADMIN and BRANCH_ADMIN to create customers
    if request.user.profile.role.name not in ['BRANCH_ADMIN', 'COMPANY_ADMIN']:
        messages.error(request, "Only Branch or Company Admins can create customers.")
        return redirect('customer_list')

    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "Company configuration missing.")
        return redirect('dashboard')

    customer_form = CustomerForm(request.POST or None, request=request)
    vehicle_form = CustomerVehicleForm(request.POST or None)

    if request.method == 'POST':
        customer_valid = customer_form.is_valid()
        
        is_rc_owner = False
        if customer_valid:
            customer_type = customer_form.cleaned_data.get('customer_type')
            if customer_type and customer_type.name.lower() == 'rc owner':
                is_rc_owner = True
                
        # Only require vehicle form to be valid if it's an RC owner
        all_valid = customer_valid and (not is_rc_owner or vehicle_form.is_valid())

        if all_valid:
            # Save Customer
            customer = customer_form.save(commit=False)
            customer.company = company
            # branch is handled by the form because it is in the ModelForm fields
            customer.auto_id = get_auto_id(Customer)
            customer.creator = request.user
            customer.save()

            # Save Vehicle only if RC owner
            if is_rc_owner:
                vehicle = vehicle_form.save(commit=False)
                vehicle.customer = customer
                vehicle.auto_id = get_auto_id(CustomerVehicle)
                vehicle.creator = request.user
                vehicle.save()

            messages.success(request, "Customer created successfully")
            return redirect('customer_list')
        else:
            messages.error(request, "Please correct the errors below.")

    return render(request, 'customer/create.html', {
        'customer_form': customer_form,
        'vehicle_form': vehicle_form,
        'title': 'Add Customer',
    })

@login_required
def customer_edit(request, id):
    if request.user.profile.role.name not in ['BRANCH_ADMIN', 'COMPANY_ADMIN']:
        messages.error(request, "Only Branch or Company Admins can edit customers.")
        return redirect('customer_list')

    customer = get_object_or_404(Customer, id=id, is_deleted=False)
    
    # Ensure they belong to the same company
    if customer.company != request.user.profile.company:
        messages.error(request, "Unauthorized to edit this customer.")
        return redirect('customer_list')

    customer_form = CustomerForm(request.POST or None, instance=customer, request=request)
    
    if request.method == 'POST':
        if customer_form.is_valid():
            customer_form.save()
            messages.success(request, "Customer updated successfully.")
            return redirect('customer_list')
        else:
            messages.error(request, "Please correct the errors below.")

    return render(request, 'customer/create.html', {
        'customer_form': customer_form,
        'title': 'Edit Customer',
        'is_edit': True,
    })

@login_required
def customer_delete(request, id):
    if request.user.profile.role.name not in ['BRANCH_ADMIN', 'COMPANY_ADMIN']:
        messages.error(request, "Only Branch or Company Admins can delete customers.")
        return redirect('customer_list')

    customer = get_object_or_404(Customer, id=id, is_deleted=False)
    
    if customer.company != request.user.profile.company:
        messages.error(request, "Unauthorized to delete this customer.")
        return redirect('customer_list')

    customer.is_deleted = True
    customer.save()
    messages.success(request, "Customer deleted successfully.")
    return redirect('customer_list')


def _get_default_vehicle_model(company):
    from master.models import VehicleTypeModel
    qs = VehicleTypeModel.objects.filter(
        is_active=True, is_deleted=False, vehicle_type__is_active=True, vehicle_type__is_deleted=False
    )
    if company:
        qs = qs.filter(Q(company=company) | Q(company__isnull=True)).exclude(disabled_companies=company)
    
    # Try finding Car segment
    car_model = qs.filter(vehicle_type__name__icontains='Car').first()
    if car_model:
        return car_model
    return qs.first()


@login_required
def customer_sample_excel(request):
    import io
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Customers Template"

    headers = [
        "Customer Name *",
        "Customer Type",
        "Mob Number *",
        "WhatsApp Number",
        "Email",
        "Tax Number / TRN Number",
        "TIN Number",
        "State / Emirate",
        "District",
        "Location",
        "Address",
        "Vehicle Number"
    ]
    ws.append(headers)

    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for col_num in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_num)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_align

    sample_rows = [
        [
            "Mohammed Al Mansoor",
            "Individual",
            "0501234567",
            "0501234567",
            "almansoor@example.com",
            "",
            "",
            "Dubai",
            "Deira",
            "Al Rigga",
            "Flat 302, Sunset Building",
            "DXB A 12345"
        ],
        [
            "Apex Logistics LLC",
            "Corporate",
            "0559876543",
            "0559876543",
            "info@apexlogistics.ae",
            "100234567800003",
            "TIN-98765",
            "Abu Dhabi",
            "Musaffah",
            "Industrial Area M-12",
            "Warehouse 4B",
            "AD 14 67890"
        ]
    ]

    for row_data in sample_rows:
        ws.append(row_data)

    # Adjust widths
    for col in ws.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = openpyxl.utils.get_column_letter(col[0].column)
        ws.column_dimensions[col_letter].width = max(max_len + 4, 16)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    response = HttpResponse(
        output.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response['Content-Disposition'] = 'attachment; filename="customer_sample_template.xlsx"'
    return response


@login_required
def customer_import_excel(request):
    if request.user.profile.role.name not in ['BRANCH_ADMIN', 'COMPANY_ADMIN']:
        messages.error(request, "Only Branch or Company Admins can import customers.")
        return redirect('customer_list')

    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "Company configuration missing.")
        return redirect('dashboard')

    if request.method == 'POST':
        excel_file = request.FILES.get('excel_file')
        if not excel_file:
            messages.error(request, "Please select an Excel file (.xlsx) to upload.")
            return redirect('customer_list')

        if not excel_file.name.lower().endswith(('.xlsx', '.xls')):
            messages.error(request, "Invalid file format. Please upload an Excel (.xlsx) file.")
            return redirect('customer_list')

        branch = None
        if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
            branch = request.user.managed_branch
        else:
            branch_id = request.POST.get('branch_id')
            if branch_id:
                branch = Branch.objects.filter(id=branch_id, company=company, is_deleted=False).first()
            if not branch:
                branch = Branch.objects.filter(company=company, is_deleted=False).first()

        if not branch:
            messages.error(request, "No active branch found. Please ensure at least one branch exists.")
            return redirect('customer_list')

        import openpyxl
        try:
            wb = openpyxl.load_workbook(excel_file, data_only=True)
            ws = wb.active
        except Exception as e:
            messages.error(request, f"Could not read Excel file: {str(e)}")
            return redirect('customer_list')

        rows = list(ws.iter_rows(values_only=True))
        if not rows or len(rows) < 2:
            messages.error(request, "The Excel file is empty or missing data rows.")
            return redirect('customer_list')

        raw_headers = [str(h or '').strip().lower() for h in rows[0]]

        def find_col(*keywords):
            for i, h in enumerate(raw_headers):
                for kw in keywords:
                    if kw in h:
                        return i
            return None

        idx_name = find_col('customer name', 'name')
        idx_type = find_col('customer type', 'type')
        idx_phone = find_col('mob number', 'mobile', 'phone', 'contact')
        idx_whatsapp = find_col('whatsapp')
        idx_email = find_col('email')
        idx_tax = find_col('taxnumber', 'tax number', 'trn', 'tax')
        idx_tin = find_col('tin')
        idx_state = find_col('state', 'emirate')
        idx_district = find_col('district')
        idx_location = find_col('location', 'area')
        idx_address = find_col('address')
        idx_vehicle = find_col('vehicle number', 'vehicle', 'plate')

        if idx_name is None or idx_phone is None:
            messages.error(request, "Required columns missing. Your Excel file must include 'Customer Name' and 'Mob Number' headers.")
            return redirect('customer_list')

        indiv_type = CustomerType.objects.filter(name__icontains='Individual', is_deleted=False).first()
        corp_type = CustomerType.objects.filter(name__icontains='Corporate', is_deleted=False).first()
        if not indiv_type:
            indiv_type = CustomerType.objects.filter(is_deleted=False).first()

        default_vehicle_model = _get_default_vehicle_model(company)

        created_count = 0
        updated_count = 0
        error_rows = []

        from django.db import transaction

        for row_idx, row in enumerate(rows[1:], start=2):
            if not row or all(v is None or str(v).strip() == '' for v in row):
                continue

            def get_val(idx):
                if idx is not None and idx < len(row) and row[idx] is not None:
                    val = str(row[idx]).strip()
                    if val.endswith('.0'):
                        val = val[:-2]
                    return val
                return ''

            name = get_val(idx_name)
            phone = get_val(idx_phone)

            if not name or not phone:
                error_rows.append(f"Row {row_idx}: Name and Mobile number are required.")
                continue

            phone = phone.replace(' ', '').replace('-', '').replace('(', '').replace(')', '')
            whatsapp = get_val(idx_whatsapp).replace(' ', '').replace('-', '') or phone
            email = get_val(idx_email) or None
            tax_number = get_val(idx_tax) or None
            tin_number = get_val(idx_tin) or None

            c_type_str = get_val(idx_type).lower()
            if 'corp' in c_type_str and corp_type:
                customer_type = corp_type
            else:
                customer_type = indiv_type

            # Combine address and state/emirate, district, location
            addr_val = get_val(idx_address)
            loc_val = get_val(idx_location)
            dist_val = get_val(idx_district)
            state_val = get_val(idx_state)

            addr_parts = [p for p in [addr_val, loc_val, dist_val, state_val] if p]
            combined_address = ", ".join(addr_parts) if addr_parts else None

            v_num = get_val(idx_vehicle).upper()

            try:
                with transaction.atomic():
                    existing_customer = Customer.objects.filter(phone=phone, company=company, is_deleted=False).first()
                    if existing_customer:
                        if not existing_customer.tax_number and tax_number:
                            existing_customer.tax_number = tax_number
                        if not existing_customer.tin_number and tin_number:
                            existing_customer.tin_number = tin_number
                        if not existing_customer.email and email:
                            existing_customer.email = email
                        if not existing_customer.address and combined_address:
                            existing_customer.address = combined_address
                        existing_customer.save()

                        if v_num and default_vehicle_model:
                            if not CustomerVehicle.objects.filter(customer=existing_customer, vehicle_number=v_num, is_deleted=False).exists():
                                CustomerVehicle.objects.create(
                                    customer=existing_customer,
                                    vehicle_type=default_vehicle_model.vehicle_type,
                                    vehicle_type_model=default_vehicle_model,
                                    vehicle_number=v_num,
                                    auto_id=get_auto_id(CustomerVehicle),
                                    creator=request.user,
                                )
                        updated_count += 1
                    else:
                        new_cust = Customer.objects.create(
                            company=company,
                            branch=branch,
                            name=name,
                            phone=phone,
                            whatsapp_number=whatsapp,
                            email=email,
                            customer_type=customer_type,
                            tax_number=tax_number,
                            tin_number=tin_number,
                            address=combined_address,
                            auto_id=get_auto_id(Customer),
                            creator=request.user,
                        )
                        if v_num and default_vehicle_model:
                            CustomerVehicle.objects.create(
                                customer=new_cust,
                                vehicle_type=default_vehicle_model.vehicle_type,
                                vehicle_type_model=default_vehicle_model,
                                vehicle_number=v_num,
                                auto_id=get_auto_id(CustomerVehicle),
                                creator=request.user,
                            )
                        created_count += 1
            except Exception as row_err:
                error_rows.append(f"Row {row_idx} ({name}): {str(row_err)}")

        success_msg = f"Excel Import Completed: {created_count} customer(s) created"
        if updated_count:
            success_msg += f", {updated_count} existing customer(s) updated"
        messages.success(request, success_msg)

        if error_rows:
            messages.warning(request, f"{len(error_rows)} row(s) had errors: " + "; ".join(error_rows[:5]))

        return redirect('customer_list')

    return redirect('customer_list')


def ajax_load_vehicle_models(request):
    vehicle_type_id = request.GET.get('vehicle_type')
    if vehicle_type_id:
        models = VehicleTypeModel.objects.filter(vehicle_type_id=vehicle_type_id, is_active=True, is_deleted=False).order_by('name')
        return JsonResponse({'models': list(models.values('id', 'name'))})
    return JsonResponse({'models': []})


def ajax_load_makes(request):
    from master.models import VehicleMake
    segment_id = request.GET.get('vehicle_type_model')
    if segment_id:
        makes = VehicleMake.objects.filter(
            models__vehicle_type_model_id=segment_id,
            models__is_deleted=False,
            is_deleted=False,
            is_active=True
        ).distinct().order_by('name')
        return JsonResponse({'makes': list(makes.values('id', 'name'))})
    return JsonResponse({'makes': []})


def ajax_load_brand_models(request):
    from master.models import VehicleBrandModel
    vehicle_type_model_id = request.GET.get('vehicle_type_model')
    make_id = request.GET.get('make')
    if vehicle_type_model_id:
        queryset = VehicleBrandModel.objects.filter(
            vehicle_type_model_id=vehicle_type_model_id,
            is_active=True,
            is_deleted=False
        )
        if make_id:
            queryset = queryset.filter(make_id=make_id)
        queryset = queryset.order_by('name')
        return JsonResponse({'brand_models': list(queryset.values('id', 'name'))})
    return JsonResponse({'brand_models': []})



# ==========================================
# SCHEME MANAGEMENT
# ==========================================

import json
from .models import Scheme, SchemeVoucher
from .forms import SchemeForm
from service_management.models import Service, CompanyService
from master.models import VehicleType as MasterVehicleType


@login_required
def scheme_list(request):
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    schemes = Scheme.objects.filter(is_deleted=False, company=company).prefetch_related(
        'services', 'customer_types', 'vehicle_types', 'scheme_type'
    ).order_by('-date_added')

    # If user is a branch admin, show only active schemes matching the branch's allowed scheme types
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        from django.utils import timezone
        today = timezone.now().date()
        branch = request.user.managed_branch
        schemes = schemes.filter(
            scheme_type__in=branch.scheme_types.all(),
            start_date__lte=today,
            end_date__gte=today
        )

    # Compute benefited users count per scheme
    from finance_management.models import Invoice
    from django.db.models import Count, Q
    benefited_counts = []  # list of (scheme, count) tuples
    for scheme in schemes:
        scheme_type_name = scheme.scheme_type.name if scheme.scheme_type else ''

        # Base vehicle queryset: vehicles matching scheme's vehicle_types (if filtered)
        vehicles_qs = CustomerVehicle.objects.filter(
            is_deleted=False,
            customer__company=company,
        )
        if scheme.vehicle_types.exists():
            vehicles_qs = vehicles_qs.filter(
                vehicle_type_model__vehicle_type__in=scheme.vehicle_types.all()
            )
        if scheme.customer_types.exists():
            vehicles_qs = vehicles_qs.filter(
                customer__customer_type__in=scheme.customer_types.all()
            )

        if scheme_type_name == 'Quantity' and scheme.paid_visits:
            benefited = (
                vehicles_qs
                .annotate(visit_count=Count('invoices', filter=Q(invoices__is_deleted=False)))
                .filter(visit_count__gte=scheme.paid_visits)
                .values('customer').distinct().count()
            )
        elif scheme_type_name == 'Voucher':
            benefited = (
                Invoice.objects.filter(
                    is_deleted=False,
                    customer__company=company,
                    vehicle__in=vehicles_qs,
                    discount__gt=0,
                ).values('customer').distinct().count()
            )
        else:
            benefited = vehicles_qs.values('customer').distinct().count()

        benefited_counts.append((scheme, benefited))

    return render(request, 'scheme/list.html', {
        'schemes': benefited_counts,
        'title': 'Schemes',
    })

@login_required
def scheme_usage_list(request):
    """View to list all scheme redemptions (usages) across the company/branch."""
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    from finance_management.models import Invoice
    usages = Invoice.objects.filter(
        scheme__isnull=False, 
        is_deleted=False, 
        scheme__company=company
    ).select_related(
        'scheme', 'customer', 'vehicle', 'branch'
    ).order_by('-date_added')

    # If branch admin, only show usages from their branch
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        usages = usages.filter(branch=request.user.managed_branch)

    return render(request, 'scheme/usages.html', {
        'usages': usages,
        'title': 'Scheme Usages',
    })


@login_required
def scheme_create(request):
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "Not associated with any company.")
        return redirect('dashboard')

    company_enabled_service_ids = CompanyService.objects.filter(
        company=company, is_enabled=True
    ).values_list('service_id', flat=True)
    
    all_services = Service.objects.filter(
        id__in=company_enabled_service_ids, 
        is_deleted=False, 
        is_active=True
    )
    all_customer_types = CustomerType.objects.filter(is_deleted=False)
    all_vehicle_types = MasterVehicleType.objects.filter(is_deleted=False, is_active=True)

    # Only show scheme types the company has enabled
    company_scheme_types = company.scheme_types.all()

    form = SchemeForm(request.POST or None)
    form.fields['scheme_type'].queryset = company_scheme_types

    if request.method == 'POST':
        if form.is_valid():
            scheme_type_name = form.cleaned_data['scheme_type'].name.lower()

            # Validate benefit fields based on scheme type
            error = None
            if 'quantity' in scheme_type_name:
                if not form.cleaned_data.get('paid_visits') or not form.cleaned_data.get('free_visits'):
                    error = "Please enter Paid Visits and Free Visits for Quantity scheme."
            elif 'discount' in scheme_type_name:
                if not form.cleaned_data.get('discount_percentage'):
                    error = "Please enter a Discount Percentage for Discount scheme."
            elif 'voucher' in scheme_type_name:
                vouchers_json = request.POST.get('vouchers_data', '[]')
                try:
                    vouchers = json.loads(vouchers_json)
                except (json.JSONDecodeError, ValueError):
                    vouchers = []
                if not vouchers:
                    error = "Please add at least one voucher for Voucher scheme."

            if error:
                messages.error(request, error)
            else:
                scheme = form.save(commit=False)
                scheme.company = company
                scheme.auto_id = get_auto_id(Scheme)
                scheme.creator = request.user
                scheme.save()
                form.save_m2m()

                # Save vouchers if voucher type
                if 'voucher' in scheme_type_name:
                    for v in vouchers:
                        vnum = v.get('voucher_number', '').strip()
                        vdis = v.get('discount', None)
                        if vnum and vdis is not None:
                            SchemeVoucher.objects.create(
                                scheme=scheme,
                                voucher_number=vnum,
                                discount=vdis,
                                auto_id=get_auto_id(SchemeVoucher),
                                creator=request.user,
                            )

                messages.success(request, "Scheme created successfully")
                return redirect('scheme_list')
        else:
            messages.error(request, "Please correct the errors below.")

    import uuid
    selected_services = []
    selected_customers = []
    selected_vehicles = []
    if request.method == 'POST':
        for x in request.POST.getlist('services'):
            try: selected_services.append(uuid.UUID(x))
            except: pass
        for x in request.POST.getlist('customer_types'):
            try: selected_customers.append(uuid.UUID(x))
            except: pass
        for x in request.POST.getlist('vehicle_types'):
            try: selected_vehicles.append(uuid.UUID(x))
            except: pass

    return render(request, 'scheme/create.html', {
        'form': form,
        'all_services': all_services,
        'all_customer_types': all_customer_types,
        'all_vehicle_types': all_vehicle_types,
        'selected_services': selected_services,
        'selected_customers': selected_customers,
        'selected_vehicles': selected_vehicles,
        'title': 'Create Scheme',
    })

@login_required
def scheme_edit(request, id):
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "Not associated with any company.")
        return redirect('dashboard')

    instance = get_object_or_404(Scheme, id=id, company=company, is_deleted=False)

    company_enabled_service_ids = CompanyService.objects.filter(
        company=company, is_enabled=True
    ).values_list('service_id', flat=True)
    
    all_services = Service.objects.filter(
        id__in=company_enabled_service_ids, 
        is_deleted=False, 
        is_active=True
    )
    all_customer_types = CustomerType.objects.filter(is_deleted=False)
    all_vehicle_types = MasterVehicleType.objects.filter(is_deleted=False, is_active=True)

    company_scheme_types = company.scheme_types.all()

    form = SchemeForm(request.POST or None, instance=instance)
    form.fields['scheme_type'].queryset = company_scheme_types
    
    existing_vouchers = list(instance.vouchers.values('voucher_number', 'discount'))

    if request.method == 'POST':
        if form.is_valid():
            scheme_type_name = form.cleaned_data['scheme_type'].name.lower()

            error = None
            if 'quantity' in scheme_type_name:
                if not form.cleaned_data.get('paid_visits') or not form.cleaned_data.get('free_visits'):
                    error = "Please enter Paid Visits and Free Visits for Quantity scheme."
            elif 'discount' in scheme_type_name:
                if not form.cleaned_data.get('discount_percentage'):
                    error = "Please enter a Discount Percentage for Discount scheme."
            elif 'voucher' in scheme_type_name:
                vouchers_json = request.POST.get('vouchers_data', '[]')
                try:
                    vouchers = json.loads(vouchers_json)
                except (json.JSONDecodeError, ValueError):
                    vouchers = []
                if not vouchers:
                    error = "Please add at least one voucher for Voucher scheme."

            if error:
                messages.error(request, error)
            else:
                scheme = form.save(commit=False)
                scheme.updater = request.user
                scheme.save()
                form.save_m2m()

                if 'voucher' in scheme_type_name:
                    instance.vouchers.all().delete()
                    for v in vouchers:
                        vnum = v.get('voucher_number', '').strip()
                        vdis = v.get('discount', None)
                        if vnum and vdis is not None:
                            SchemeVoucher.objects.create(
                                scheme=scheme,
                                voucher_number=vnum,
                                discount=vdis,
                                auto_id=get_auto_id(SchemeVoucher),
                                creator=request.user,
                            )

                messages.success(request, "Scheme updated successfully")
                return redirect('scheme_list')
        else:
            messages.error(request, "Please correct the errors below.")

    # Convert values to list for easy checking in template
    selected_services = list(instance.services.values_list('id', flat=True))
    selected_customers = list(instance.customer_types.values_list('id', flat=True))
    selected_vehicles = list(instance.vehicle_types.values_list('id', flat=True))

    return render(request, 'scheme/create.html', {
        'form': form,
        'all_services': all_services,
        'all_customer_types': all_customer_types,
        'all_vehicle_types': all_vehicle_types,
        'existing_vouchers_json': json.dumps([{'voucher_number': v['voucher_number'], 'discount': str(v['discount'])} for v in existing_vouchers]),
        'selected_services': selected_services,
        'selected_customers': selected_customers,
        'selected_vehicles': selected_vehicles,
        'title': 'Edit Scheme',
        'is_edit': True,
    })


@login_required
def scheme_delete(request, id):
    try:
        company = request.user.profile.company
    except AttributeError:
        return redirect('dashboard')
    instance = get_object_or_404(Scheme, id=id, company=company, is_deleted=False)
    instance.is_deleted = True
    instance.save()
    messages.success(request, "Scheme deleted successfully")
    return redirect('scheme_list')


@login_required
def scheme_detail(request, id):
    """Full detail view for a scheme including voucher management."""
    try:
        company = request.user.profile.company
    except AttributeError:
        return redirect('dashboard')

    scheme = get_object_or_404(Scheme, id=id, company=company, is_deleted=False)
    vouchers = scheme.vouchers.filter(is_deleted=False).order_by('-date_added')
    
    from finance_management.models import Invoice
    usages = Invoice.objects.filter(scheme=scheme, is_deleted=False).select_related(
        'customer', 'vehicle', 'branch'
    ).order_by('-date_added')

    return render(request, 'scheme/detail.html', {
        'scheme': scheme,
        'vouchers': vouchers,
        'usages': usages,
        'title': scheme.name,
        'is_company_admin': request.user.profile.role.name == 'COMPANY_ADMIN',
    })


@login_required
def voucher_add(request, scheme_id):
    """Add a voucher number to a scheme."""
    try:
        company = request.user.profile.company
    except AttributeError:
        return redirect('dashboard')

    if request.user.profile.role.name != 'COMPANY_ADMIN':
        messages.error(request, "Only company admins can add vouchers.")
        return redirect('scheme_detail', id=scheme_id)

    scheme = get_object_or_404(Scheme, id=scheme_id, company=company, is_deleted=False)

    if request.method == 'POST':
        from .models import SchemeVoucher
        voucher_number = request.POST.get('voucher_number', '').strip()
        discount = request.POST.get('discount', '0').strip()

        if not voucher_number:
            messages.error(request, "Voucher number is required.")
        elif SchemeVoucher.objects.filter(scheme=scheme, voucher_number=voucher_number, is_deleted=False).exists():
            messages.error(request, f"Voucher '{voucher_number}' already exists for this scheme.")
        else:
            try:
                from decimal import Decimal
                v = SchemeVoucher(
                    scheme=scheme,
                    voucher_number=voucher_number,
                    discount=Decimal(discount),
                    auto_id=SchemeVoucher.objects.count() + 1,
                )
                v.save()
                messages.success(request, f"Voucher '{voucher_number}' added successfully.")
            except Exception as e:
                messages.error(request, f"Error: {e}")

    return redirect('scheme_detail', id=scheme_id)


@login_required
def voucher_delete(request, voucher_id):
    """Delete a voucher from a scheme."""
    try:
        company = request.user.profile.company
    except AttributeError:
        return redirect('dashboard')

    if request.user.profile.role.name != 'COMPANY_ADMIN':
        messages.error(request, "Only company admins can delete vouchers.")
        return redirect('scheme_list')

    from .models import SchemeVoucher
    voucher = get_object_or_404(SchemeVoucher, id=voucher_id, scheme__company=company, is_deleted=False)
    scheme_id = voucher.scheme.id
    voucher.is_deleted = True
    voucher.save()
    messages.success(request, "Voucher deleted successfully.")
    return redirect('scheme_detail', id=scheme_id)



@login_required
def customer_vehicle_list(request):
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    data = CustomerVehicle.objects.filter(is_deleted=False, customer__company=company).order_by('-date_added')

    # Restrict to branch if BRANCH_ADMIN
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        data = data.filter(customer__branch=request.user.managed_branch)

    return render(request, 'customer_vehicle/list.html', {'data': data})


@login_required
def customer_vehicle_create(request):
    form = CustomersVehicleForm(request.POST or None, request.FILES or None, request=request)

    # Get enabled vehicle types for the branch (for filtering in template JS / form)
    branch = getattr(request.user, 'managed_branch', None)
    if branch and branch.enabled_vehicle_types.exists():
        enabled_vehicle_type_ids = list(branch.enabled_vehicle_types.values_list('id', flat=True))
    else:
        # If no restrictions set, show all active types
        enabled_vehicle_type_ids = list(VehicleType.objects.filter(is_active=True, is_deleted=False).values_list('id', flat=True))

    if request.method == 'POST':
        if form.is_valid():
            instance = form.save(commit=False)
            instance.auto_id = get_auto_id(CustomerVehicle)
            instance.save()
            return redirect('customer_vehicle_list')

    return render(request, 'customer_vehicle/create.html', {
        'form': form,
        'title': 'Create Vehicle',
        'enabled_vehicle_type_ids': [str(i) for i in enabled_vehicle_type_ids],
    })


@login_required
def invoice_add_customer_vehicle(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST is allowed.'}, status=405)

    try:
        customer_id = request.POST.get('customer', '').strip()
        vehicle_number = request.POST.get('vehicle_number', '').strip().upper()
        vehicle_model_id = request.POST.get('vehicle_type_model', '').strip()
        if not customer_id or not vehicle_number or not vehicle_model_id:
            return JsonResponse({'success': False, 'message': 'Vehicle number and vehicle segment are required.'}, status=400)

        from master.models import (
            VehicleTypeModel, VehicleMake, VehicleBrandModel, VehicleColor, EmissionStandard,
        )

        profile = request.user.profile
        role_name = profile.role.name if profile.role else ''
        customers = Customer.objects.filter(is_deleted=False)
        if role_name == 'BRANCH_ADMIN' and getattr(request.user, 'managed_branch', None):
            customers = customers.filter(branch=request.user.managed_branch)
        elif profile.company:
            customers = customers.filter(company=profile.company)
        elif getattr(request.user, 'staff_profile', None) and request.user.staff_profile.branch:
            customers = customers.filter(branch=request.user.staff_profile.branch)
        else:
            return JsonResponse({'success': False, 'message': 'Your account is not assigned to a company or branch.'}, status=403)
        customer = customers.filter(id=customer_id).first()
        if not customer:
            return JsonResponse({'success': False, 'message': 'Customer not found or access denied.'}, status=404)

        vehicle_model = VehicleTypeModel.objects.filter(id=vehicle_model_id, is_active=True, is_deleted=False).select_related('vehicle_type').first()
        vehicle_type_id = request.POST.get('vehicle_type', '').strip()
        if not vehicle_model or (vehicle_type_id and str(vehicle_model.vehicle_type_id) != vehicle_type_id):
            return JsonResponse({'success': False, 'message': 'Select a valid vehicle type and segment.'}, status=400)
        if profile.company and vehicle_model.company_id not in (None, profile.company_id):
            return JsonResponse({'success': False, 'message': 'This vehicle segment is not available to your company.'}, status=400)
        if profile.company and vehicle_model.disabled_companies.filter(id=profile.company_id).exists():
            return JsonResponse({'success': False, 'message': 'This vehicle segment is not available to your company.'}, status=400)
        branch_vehicle_types = customer.branch.enabled_vehicle_types.all()
        if branch_vehicle_types.exists() and not branch_vehicle_types.filter(id=vehicle_model.vehicle_type_id).exists():
            return JsonResponse({'success': False, 'message': 'This vehicle type is not enabled for the customer branch.'}, status=400)

        def optional_object(model, field_name):
            value = request.POST.get(field_name, '').strip()
            return model.objects.filter(id=value, is_deleted=False).first() if value else None

        make_id = request.POST.get('make', '').strip()
        make = VehicleMake.objects.filter(
            id=make_id, models__vehicle_type_model=vehicle_model, is_active=True, is_deleted=False
        ).distinct().first() if make_id else None
        brand_model = optional_object(VehicleBrandModel, 'brand_model')
        color = VehicleColor.objects.filter(id=request.POST.get('color', '').strip(), is_deleted=False).first() if request.POST.get('color') else None
        emission = EmissionStandard.objects.filter(id=request.POST.get('emission_standard', '').strip(), is_deleted=False).first() if request.POST.get('emission_standard') else None
        if make_id and not make:
            return JsonResponse({'success': False, 'message': 'Select a valid make for this vehicle segment.'}, status=400)
        if brand_model and (brand_model.vehicle_type_model_id != vehicle_model.id or (make and brand_model.make_id != make.id)):
            return JsonResponse({'success': False, 'message': 'Selected make/model does not match the vehicle segment.'}, status=400)

        wheel_type = request.POST.get('wheel_type', 'normal_wheel')
        if wheel_type not in ('normal_wheel', 'alloy_wheel'):
            wheel_type = 'normal_wheel'
        odometer = request.POST.get('current_odometer_km', '').strip()
        if odometer and (not odometer.isdigit() or int(odometer) > 2147483647):
            return JsonResponse({'success': False, 'message': 'Enter a valid odometer reading.'}, status=400)

        vehicle = CustomerVehicle.objects.create(
            customer=customer,
            vehicle_type=vehicle_model.vehicle_type,
            vehicle_type_model=vehicle_model,
            vehicle_number=vehicle_number,
            make=make,
            brand_model=brand_model,
            color=color,
            emission_standard=emission,
            wheel_type=wheel_type,
            fuel_type=(request.POST.get('fuel_type', '').strip().upper() or None),
            chassis_number=request.POST.get('chassis_number', '').strip().upper(),
            engine_number=request.POST.get('engine_number', '').strip().upper(),
            model_year=request.POST.get('model_year', '').strip()[:10],
            variant_trim=request.POST.get('variant_trim', '').strip()[:100],
            segment=vehicle_model.name,
            transmission_type=request.POST.get('transmission_type', '').strip()[:50],
            current_odometer_km=int(odometer) if odometer else None,
            creator=request.user,
            auto_id=get_auto_id(CustomerVehicle),
        )
        return JsonResponse({'success': True, 'vehicle_id': str(vehicle.id), 'vehicle_number': vehicle.vehicle_number})
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)


@login_required
def branch_vehicle_type_manage(request):
    """BRANCH_ADMIN / COMPANY_ADMIN enables/disables vehicle types for branch."""
    role = getattr(getattr(request.user, 'profile', None), 'role', None)
    role_name = role.name if role else None
    
    branch_id = request.GET.get('branch')
    if role_name == 'COMPANY_ADMIN':
        company = getattr(request.user.profile, 'company', None)
        if not company:
            messages.error(request, "No company assigned.")
            return redirect('dashboard')
        branches = Branch.objects.filter(company=company, is_deleted=False).order_by('name')
        if branch_id:
            branch = branches.filter(id=branch_id).first()
        else:
            branch = branches.first()
        if not branch:
            messages.error(request, "No branch found.")
            return redirect('dashboard')
    else:
        branch = getattr(request.user, 'managed_branch', None)
        branches = []
        if not branch:
            messages.error(request, "No branch assigned to you.")
            return redirect('dashboard')

    from master.models import VehicleTypeModel
    company = getattr(getattr(request.user, 'profile', None), 'company', None)

    if company:
        all_vehicle_types = VehicleType.objects.filter(
            Q(company=company) | Q(company__isnull=True),
            is_active=True, is_deleted=False
        ).order_by('name')
        all_vehicle_segments = VehicleTypeModel.objects.filter(
            Q(company=company) | Q(company__isnull=True),
            is_active=True, is_deleted=False, vehicle_type__is_deleted=False
        ).exclude(disabled_companies=company)
    else:
        all_vehicle_types = VehicleType.objects.filter(company__isnull=True, is_active=True, is_deleted=False).order_by('name')
        all_vehicle_segments = VehicleTypeModel.objects.filter(
            company__isnull=True, is_active=True, is_deleted=False, vehicle_type__is_deleted=False
        )

    enabled_type_ids = set(branch.enabled_vehicle_types.values_list('id', flat=True))
    all_vehicle_segments = all_vehicle_segments.select_related('vehicle_type').order_by('vehicle_type__name', 'name')
    enabled_segment_ids = set(branch.enabled_vehicle_segments.values_list('id', flat=True))


    if request.method == 'POST':
        selected_type_ids = request.POST.getlist('vehicle_types')
        selected_segment_ids = request.POST.getlist('vehicle_segments')

        branch.enabled_vehicle_types.set(
            VehicleType.objects.filter(id__in=selected_type_ids, is_active=True, is_deleted=False)
        )
        branch.enabled_vehicle_segments.set(
            VehicleTypeModel.objects.filter(id__in=selected_segment_ids, is_active=True, is_deleted=False)
        )
        messages.success(request, f"Vehicle categories & segments updated for {branch.name}.")
        redirect_url = reverse('branch_vehicle_type_manage')
        if role_name == 'COMPANY_ADMIN' and branch:
            redirect_url += f"?branch={branch.id}"
        return redirect(redirect_url)

    return render(request, 'customer_vehicle/vehicle_type_manage.html', {
        'branch': branch,
        'branches': branches if role_name == 'COMPANY_ADMIN' else None,
        'vehicle_types': all_vehicle_types,
        'enabled_type_ids': enabled_type_ids,
        'enabled_ids': enabled_type_ids,
        'vehicle_segments': all_vehicle_segments,
        'enabled_segment_ids': enabled_segment_ids,
        'title': 'Enable Vehicle Categories & Segments',
    })


@login_required
def customer_vehicle_edit(request, pk):
    instance = get_object_or_404(CustomerVehicle, pk=pk, is_deleted=False)
    form = CustomersVehicleForm(request.POST or None, instance=instance)

    if request.method == 'POST':
        if form.is_valid():
            form.save()
            return redirect('customer_vehicle_list')

    return render(request, 'customer_vehicle/create.html', {'form': form, 'title': 'Edit Vehicle'})


@login_required
def customer_vehicle_delete(request, pk):
    instance = get_object_or_404(CustomerVehicle, pk=pk)
    instance.is_deleted = True
    instance.save()
    messages.success(request, "Vehicle deleted successfully")
    return redirect('customer_vehicle_list')


@login_required
def load_vehicle_models(request):
    vehicle_type_id = request.GET.get('vehicle_type_id')
    models = VehicleTypeModel.objects.filter(
        vehicle_type_id=vehicle_type_id,
        is_active=True,
        is_deleted=False
    ).values('id', 'name')
    return JsonResponse(list(models), safe=False)


@login_required
def customer_search_ajax(request):
    """
    Live autocomplete search for customers by name, phone, whatsapp, tax_number, tin_number, vehicle_number.
    """
    q = request.GET.get('q', '').strip()

    user = request.user
    role = user.profile.role.name if hasattr(user, 'profile') and user.profile.role else None

    customers_qs = Customer.objects.filter(is_deleted=False)
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
        customers_qs = customers_qs.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN' and hasattr(user.profile, 'company') and user.profile.company:
        customers_qs = customers_qs.filter(company=user.profile.company)
    elif hasattr(user, 'profile') and user.profile.company:
        customers_qs = customers_qs.filter(company=user.profile.company)

    if q:
        customers_qs = customers_qs.filter(
            Q(name__icontains=q) |
            Q(phone__icontains=q) |
            Q(whatsapp_number__icontains=q) |
            Q(tax_number__icontains=q) |
            Q(tin_number__icontains=q) |
            Q(vehicles__vehicle_number__icontains=q)
        ).distinct()
    else:
        customers_qs = customers_qs.order_by('-date_added')

    customers_qs = customers_qs.select_related('customer_type', 'branch').prefetch_related('vehicles')[:25]

    results = []
    for c in customers_qs:
        veh_list = [cv.vehicle_number for cv in c.vehicles.all() if not getattr(cv, 'is_deleted', False) and cv.vehicle_number]
        results.append({
            'id': str(c.id),
            'name': c.name,
            'phone': c.phone,
            'whatsapp': c.whatsapp_number or '',
            'type': c.customer_type.name if c.customer_type else 'Regular',
            'branch': c.branch.name if c.branch else '',
            'vehicles': ", ".join(veh_list[:3]) if veh_list else '',
            'tax_number': c.tax_number or '',
        })

    return JsonResponse({'results': results})


def _build_customer_statement_context(request, customer, from_date, to_date):
    """
    Shared computation for customer Statement of Account (SOA).
    Calculates opening balance, period transactions with running balance, and overdue stats.
    """
    from decimal import Decimal
    user = request.user
    role = user.profile.role.name if hasattr(user, 'profile') and user.profile.role else None
    company = customer.company if customer else (getattr(user.profile, 'company', None) if hasattr(user, 'profile') else None)

    currency = '₹'
    if customer and customer.company and customer.company.country:
        currency = getattr(customer.company.country, 'currency_symbol', '₹') or '₹'
    elif company and company.country:
        currency = getattr(company.country, 'currency_symbol', '₹') or '₹'

    # 1. Opening balance: all transactions before from_date
    invoices_prior = Invoice.objects.filter(
        customer=customer,
        date__lt=from_date,
        is_deleted=False
    )
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        invoices_prior = invoices_prior.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN' and company:
        invoices_prior = invoices_prior.filter(branch__company=company)

    prior_agg = invoices_prior.aggregate(
        tot=Coalesce(Sum('total'), Decimal('0.00'), output_field=DecimalField()),
        col=Coalesce(Sum('amount_collected'), Decimal('0.00'), output_field=DecimalField())
    )
    opening_balance = prior_agg['tot'] - prior_agg['col']

    # 2. Invoices in the selected period (chronological)
    invoices_period = Invoice.objects.filter(
        customer=customer,
        date__gte=from_date,
        date__lte=to_date,
        is_deleted=False
    ).select_related(
        'vehicle__make',
        'vehicle__brand_model',
        'vehicle__vehicle_type_model',
        'vehicle__vehicle_type',
        'branch'
    ).prefetch_related('items__service').order_by('date', 'auto_id')

    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        invoices_period = invoices_period.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN' and company:
        invoices_period = invoices_period.filter(branch__company=company)

    # 3. Build chronological statement rows with running balance
    ledger_items = []
    running_balance = opening_balance
    sl_no = 1

    for invoice in invoices_period:
        debit = invoice.total or Decimal('0.00')
        credit = invoice.amount_collected or Decimal('0.00')
        running_balance = running_balance + debit - credit

        # Extract service names
        items_list = []
        for item in invoice.items.all():
            if getattr(item, 'is_deleted', False):
                continue
            name = (item.service_name or (item.service.name if item.service else '')).strip()
            if name and name not in items_list:
                items_list.append(name)
        service_names = ", ".join(items_list) if items_list else "Service"

        # Extract vehicle brand/make/model
        vehicle_brand = "-"
        if invoice.vehicle:
            v = invoice.vehicle
            parts = []
            if v.make and v.make.name:
                parts.append(v.make.name)
            if v.brand_model and v.brand_model.name:
                parts.append(v.brand_model.name)
            if parts:
                vehicle_brand = " ".join(parts)
            elif v.vehicle_type_model and v.vehicle_type_model.name:
                vehicle_brand = v.vehicle_type_model.name
            elif v.vehicle_type and v.vehicle_type.name:
                vehicle_brand = v.vehicle_type.name

        amount = invoice.subtotal or Decimal('0.00')
        tax_amount = invoice.tax_amount or Decimal('0.00')
        total_amount = invoice.total or Decimal('0.00')

        ledger_items.append({
            'sl_no': sl_no,
            'date': invoice.date,
            'date_formatted': invoice.date.strftime('%d-%m-%Y'),
            'invoice_number': invoice.invoice_number,
            'invoice_id': str(invoice.id),
            'vehicle_no': invoice.vehicle.vehicle_number if invoice.vehicle else '-',
            'vehicle_name': vehicle_brand,
            'service': service_names,
            'particulars': service_names,
            'amount': amount,
            'tax_amount': tax_amount,
            'total_amount': total_amount,
            'debit': debit,
            'credit': credit,
            'balance': running_balance,
            'branch': invoice.branch.name if invoice.branch else '',
        })
        sl_no += 1

    closing_balance = running_balance

    period_agg = invoices_period.aggregate(
        subtotal_sum=Coalesce(Sum('subtotal'), Decimal('0.00'), output_field=DecimalField()),
        tax_sum=Coalesce(Sum('tax_amount'), Decimal('0.00'), output_field=DecimalField()),
        tot=Coalesce(Sum('total'), Decimal('0.00'), output_field=DecimalField()),
        col=Coalesce(Sum('amount_collected'), Decimal('0.00'), output_field=DecimalField())
    )
    period_subtotal = period_agg['subtotal_sum']
    period_tax = period_agg['tax_sum']
    period_invoiced = period_agg['tot']
    period_collected = period_agg['col']
    total_services = InvoiceItem.objects.filter(invoice__in=invoices_period, is_deleted=False).count()

    # 4. Overdue (>30 Days) for this customer
    thirty_days_ago = now().date() - timedelta(days=30)
    cust_overdue_qs = Invoice.objects.filter(
        customer=customer,
        date__lte=thirty_days_ago,
        is_deleted=False
    ).annotate(bal=F('total') - F('amount_collected')).filter(bal__gt=0)

    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        cust_overdue_qs = cust_overdue_qs.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN' and company:
        cust_overdue_qs = cust_overdue_qs.filter(branch__company=company)

    cust_overdue_agg = cust_overdue_qs.aggregate(
        amt=Coalesce(Sum('bal'), Decimal('0.00'), output_field=DecimalField()),
        cnt=Count('id')
    )
    overdue_amount = cust_overdue_agg['amt']
    overdue_invoices_count = cust_overdue_agg['cnt']

    # 5. WhatsApp URL & Message
    phone_raw = customer.whatsapp_number or customer.phone or ''
    clean_phone = "".join(filter(str.isdigit, str(phone_raw)))
    comp_name = company.company_name if company else 'Mobiz Car Wash'

    wa_text = (
        f"📄 *STATEMENT OF ACCOUNT*\n"
        f"🏢 *{comp_name}*\n"
        f"👤 Customer: *{customer.name}*\n"
        f"📅 Period: *{from_date.strftime('%d-%m-%Y')}* to *{to_date.strftime('%d-%m-%Y')}*\n\n"
        f"• *Opening Balance:* {currency} {opening_balance:,.2f}\n"
        f"• *Total Invoiced:* {currency} {period_invoiced:,.2f}\n"
        f"• *Total Paid:* {currency} {period_collected:,.2f}\n"
        f"• *Closing Balance Due:* {currency} {closing_balance:,.2f}\n"
    )
    if overdue_amount > 0:
        wa_text += f"⚠️ *Overdue (>30 Days):* {currency} {overdue_amount:,.2f} ({overdue_invoices_count} invoices)\n"
    wa_text += f"\nPlease review your statement and arrange payment. Thank you!"

    import urllib.parse
    encoded_msg = urllib.parse.quote(wa_text)
    whatsapp_url = f"https://wa.me/{clean_phone}?text={encoded_msg}" if clean_phone else ""

    return {
        'customer': customer,
        'customer_id': str(customer.id),
        'from_date': from_date.strftime('%Y-%m-%d'),
        'to_date': to_date.strftime('%Y-%m-%d'),
        'from_date_display': from_date.strftime('%d %b %Y'),
        'to_date_display': to_date.strftime('%d %b %Y'),
        'statement_date': now().date().strftime('%d %b %Y'),
        'opening_balance': opening_balance,
        'period_subtotal': period_subtotal,
        'period_tax': period_tax,
        'period_invoiced': period_invoiced,
        'period_collected': period_collected,
        'closing_balance': closing_balance,
        'overdue_amount': overdue_amount,
        'overdue_invoices_count': overdue_invoices_count,
        'total_services': total_services,
        'ledger_items': ledger_items,
        'currency': currency,
        'company': company,
        'whatsapp_url': whatsapp_url,
    }


def _generate_statement_pdf_response(request, context):
    import sys
    import os
    from django.template.loader import render_to_string

    if sys.platform == 'darwin':
        os.environ['DYLD_FALLBACK_LIBRARY_PATH'] = '/opt/homebrew/lib:' + os.environ.get('DYLD_FALLBACK_LIBRARY_PATH', '')
    from weasyprint import HTML

    html_string = render_to_string('customer/statement_of_account_pdf.html', context)
    base_url = request.build_absolute_uri('/')
    html = HTML(string=html_string, base_url=base_url)
    pdf = html.write_pdf()

    clean_cust_name = str(context['customer'].name).replace(' ', '_').replace('/', '_')
    filename = f"Statement_of_Account_{clean_cust_name}_{context['from_date']}_to_{context['to_date']}.pdf"

    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return response


@login_required
def customer_statement_pdf(request):
    """Dedicated endpoint to download/print Statement of Account PDF."""
    from datetime import datetime
    customer_id = request.GET.get('customer')
    if not customer_id:
        messages.error(request, "Please select a customer first.")
        return redirect('customer_ledger')

    user = request.user
    role = user.profile.role.name if hasattr(user, 'profile') and user.profile.role else None

    customers = Customer.objects.filter(is_deleted=False)
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        customers = customers.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN' and hasattr(user.profile, 'company') and user.profile.company:
        customers = customers.filter(company=user.profile.company)

    customer = get_object_or_404(customers, id=customer_id)

    today = now().date()
    from_date_str = request.GET.get('from_date', '').strip()
    to_date_str = request.GET.get('to_date', '').strip()

    if from_date_str:
        try:
            from_date = datetime.strptime(from_date_str, '%Y-%m-%d').date()
        except ValueError:
            from_date = today.replace(day=1)
    else:
        from_date = today.replace(day=1)

    if to_date_str:
        try:
            to_date = datetime.strptime(to_date_str, '%Y-%m-%d').date()
        except ValueError:
            to_date = today
    else:
        to_date = today

    context = _build_customer_statement_context(request, customer, from_date, to_date)
    return _generate_statement_pdf_response(request, context)


@login_required
def customer_ledger(request):
    from decimal import Decimal
    from datetime import datetime
    user = request.user
    role = user.profile.role.name if hasattr(user, 'profile') and user.profile.role else None

    customers = Customer.objects.filter(is_deleted=False)
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        customers = customers.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN' and hasattr(user.profile, 'company') and user.profile.company:
        customers = customers.filter(company=user.profile.company)

    company = None
    if hasattr(user, 'profile') and user.profile.company:
        company = user.profile.company

    currency = '₹'
    if company and company.country:
        currency = getattr(company.country, 'currency_symbol', '₹') or '₹'

    customer_id = request.GET.get('customer')
    today = now().date()
    from_date_str = request.GET.get('from_date', '').strip()
    to_date_str = request.GET.get('to_date', '').strip()

    if from_date_str:
        try:
            from_date = datetime.strptime(from_date_str, '%Y-%m-%d').date()
        except ValueError:
            from_date = today.replace(day=1)
    else:
        from_date = today.replace(day=1)

    if to_date_str:
        try:
            to_date = datetime.strptime(to_date_str, '%Y-%m-%d').date()
        except ValueError:
            to_date = today
    else:
        to_date = today

    if customer_id:
        customer = get_object_or_404(customers, id=customer_id)
        context = _build_customer_statement_context(request, customer, from_date, to_date)

        if request.GET.get('pdf') == '1':
            return _generate_statement_pdf_response(request, context)

        return render(request, 'customer/customer_ledger.html', context)

    # When no customer selected yet:
    context = {
        'customer': None,
        'customer_id': '',
        'from_date': from_date.strftime('%Y-%m-%d'),
        'to_date': to_date.strftime('%Y-%m-%d'),
        'from_date_display': from_date.strftime('%d %b %Y'),
        'to_date_display': to_date.strftime('%d %b %Y'),
        'currency': currency,
        'company': company,
    }
    return render(request, 'customer/customer_ledger.html', context)


@login_required
def customer_statement_modal_ajax(request, customer_id):
    """AJAX endpoint to render Statement of Account inside a popup modal."""
    from datetime import datetime
    user = request.user
    role = user.profile.role.name if hasattr(user, 'profile') and user.profile.role else None

    customers = Customer.objects.filter(is_deleted=False)
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        customers = customers.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN' and hasattr(user.profile, 'company') and user.profile.company:
        customers = customers.filter(company=user.profile.company)

    customer = get_object_or_404(customers, id=customer_id)
    today = now().date()
    from_date_str = request.GET.get('from_date', '').strip()
    to_date_str = request.GET.get('to_date', '').strip()

    if from_date_str:
        try:
            from_date = datetime.strptime(from_date_str, '%Y-%m-%d').date()
        except ValueError:
            from_date = today.replace(day=1)
    else:
        from_date = today.replace(day=1)

    if to_date_str:
        try:
            to_date = datetime.strptime(to_date_str, '%Y-%m-%d').date()
        except ValueError:
            to_date = today
    else:
        to_date = today

    context = _build_customer_statement_context(request, customer, from_date, to_date)
    return render(request, 'customer/customer_statement_modal_content.html', context)


@login_required
def inactive_customer(request):
    
    inactive_days = 60

    cutoff_date = now().date() - timedelta(days=inactive_days)

    customers = Customer.objects.filter(
        is_deleted=False
    ).annotate(
        last_invoice_date=Max('invoices__date')
    )

    role = request.user.profile.role.name if request.user.profile.role else None

    if role == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):

        customers = customers.filter(
            branch=request.user.managed_branch
        )

    elif role == 'COMPANY_ADMIN' and request.user.profile.company:

        customers = customers.filter(
            company=request.user.profile.company
        )

    customers = customers.filter(
        Q(last_invoice_date__lt=cutoff_date) |
        Q(last_invoice_date__isnull=True)
    )

    search = request.GET.get('search', '')

    if search:

        customers = customers.filter(
            Q(name__icontains=search) |
            Q(phone__icontains=search) |
            Q(vehicles__vehicle_number__icontains=search)
        ).distinct()


    customers = customers.order_by(
        'last_invoice_date',
        '-id'
    )

    paginator = Paginator(customers, 20)

    page_number = request.GET.get('page')

    page_obj = paginator.get_page(page_number)

    total_inactive = customers.count()

    context = {
        'page_obj': page_obj,
        'search': search,
        'total_inactive': total_inactive,
        'inactive_days': inactive_days,
    }

    return render(
        request,
        'customer/inactive_customer.html',
        context
    )
    

@login_required
def new_customer(request):

    new_days = 30

    cutoff_date = now().date() - timedelta(days=new_days)

    customers = Customer.objects.filter(
        is_deleted=False,
        date_added__date__gte=cutoff_date
    ).select_related(
        'branch',
        'customer_type'
    ).prefetch_related(
        'vehicles'
    )

    role = request.user.profile.role.name if request.user.profile.role else None

    if role == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):

        customers = customers.filter(
            branch=request.user.managed_branch
        )

    elif role == 'COMPANY_ADMIN' and request.user.profile.company:

        customers = customers.filter(
            company=request.user.profile.company
        )

    search = request.GET.get('search', '')

    if search:

        customers = customers.filter(
            Q(name__icontains=search) |
            Q(phone__icontains=search) |
            Q(vehicles__vehicle_number__icontains=search)
        ).distinct()

    customers = customers.order_by(
        '-date_added',
        '-id'
    )

    paginator = Paginator(customers, 20)

    page_number = request.GET.get('page')

    page_obj = paginator.get_page(page_number)

    total_new_customers = customers.count()

    context = {
        'page_obj': page_obj,
        'search': search,
        'total_new_customers': total_new_customers,
        'new_days': new_days,
    }

    return render(request,'customer/new_customer.html',context)
    

def complaint_list(request):
    search = request.GET.get('search', '')
    branch_id = request.GET.get('branch', '')
    
    role = request.user.profile.role.name if request.user.profile.role else None
    company = request.user.profile.company
    
    if not company:
        messages.error(request, "No company associated with user.")
        return redirect('dashboard')
        
    from .models import Complaint, Branch
    queryset = Complaint.objects.filter(company=company, is_deleted=False).select_related('branch', 'complaint_type').order_by('-date_added', '-auto_id')
    
    branches = Branch.objects.filter(company=company, is_deleted=False)
    
    if role == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch') and request.user.managed_branch:
        queryset = queryset.filter(branch=request.user.managed_branch)
    elif role == 'COMPANY_ADMIN':
        if branch_id:
            queryset = queryset.filter(branch_id=branch_id)
    else:
        # Super admin / other roles
        pass
        
    if search:
        queryset = queryset.filter(complaint_description__icontains=search)
        
    from django.utils import timezone
    today = timezone.localtime(timezone.now()).date()
    
    for c in queryset:
        if c.status == 'resolved':
            c.computed_status = 'resolved'
            c.status_bg = '#d1fae5'
            c.status_fg = '#065f46'
        else:
            added_date = timezone.localtime(c.date_added).date()
            if added_date == today:
                c.computed_status = 'new'
                c.status_bg = '#dbeafe'
                c.status_fg = '#1e40af'
            else:
                c.computed_status = 'pending'
                c.status_bg = '#ffedd5'
                c.status_fg = '#9a3412'
                
    paginator = Paginator(queryset, 10)
    page_obj = paginator.get_page(request.GET.get('page'))
    
    return render(request, 'complaint/list.html', {
        'page_obj': page_obj,
        'search': search,
        'selected_branch': branch_id,
        'branches': branches,
        'role': role,
        'title': 'Complaints',
    })


@login_required
def complaint_create(request):
    role = request.user.profile.role.name if request.user.profile.role else None
    if role != 'BRANCH_ADMIN':
        messages.error(request, "Only Branch Admin can create complaints.")
        return redirect('complaint_list')
        
    company = request.user.profile.company
    branch = getattr(request.user, 'managed_branch', None)
    
    if not branch or not company:
        messages.error(request, "Branch configuration missing.")
        return redirect('complaint_list')
        
    from .models import ComplaintType, Complaint
    from core.functions import get_auto_id
    
    complaint_types = ComplaintType.objects.filter(company=company, is_deleted=False)
    
    if request.method == 'POST':
        complaint_type_id = request.POST.get('complaint_type')
        priority = request.POST.get('priority', 'low').lower()
        description = request.POST.get('description', '').strip()
        
        if not complaint_type_id or not description:
            messages.error(request, "Complaint type and description are required.")
        else:
            complaint_type = get_object_or_404(ComplaintType, id=complaint_type_id, company=company)
            Complaint.objects.create(
                company=company,
                branch=branch,
                complaint_type=complaint_type,
                priority=priority,
                complaint_description=description,
                status='new',
                auto_id=get_auto_id(Complaint),
                creator=request.user
            )
            messages.success(request, "Complaint created successfully.")
            return redirect('complaint_list')
            
    return render(request, 'complaint/create.html', {
        'complaint_types': complaint_types,
        'title': 'Create Complaint',
    })


@login_required
def complaint_resolve(request, id):
    role = request.user.profile.role.name if request.user.profile.role else None
    if role != 'COMPANY_ADMIN':
        messages.error(request, "Only Owner can resolve complaints.")
        return redirect('complaint_list')
        
    from .models import Complaint
    complaint = get_object_or_404(Complaint, id=id, company=request.user.profile.company)
    
    if request.method == 'POST':
        remarks = request.POST.get('remarks', '').strip()
        if not remarks:
            messages.error(request, "Resolution remarks are required.")
        else:
            complaint.status = 'resolved'
            complaint.resolve_remarks = remarks
            complaint.save()
            messages.success(request, "Complaint resolved successfully.")
            
    return redirect('complaint_list')


@login_required
def complaint_type_create(request):
    role = request.user.profile.role.name if request.user.profile.role else None
    if role != 'BRANCH_ADMIN':
        messages.error(request, "Only Branch Admin can create complaint types.")
        return redirect('complaint_list')
        
    company = request.user.profile.company
    if not company:
        messages.error(request, "Company missing.")
        return redirect('complaint_list')
        
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        if not name:
            messages.error(request, "Name is required.")
        else:
            from .models import ComplaintType
            from core.functions import get_auto_id
            
            if ComplaintType.objects.filter(company=company, name__iexact=name, is_deleted=False).exists():
                messages.error(request, "This complaint type already exists.")
            else:
                ComplaintType.objects.create(
                    company=company,
                    name=name,
                    auto_id=get_auto_id(ComplaintType),
                    creator=request.user
                )
                messages.success(request, "Complaint type added successfully.")
                return redirect('complaint_create')
                
    return render(request, 'complaint/create_type.html', {
        'title': 'Add Complaint Type',
    })


def get_company_for_admin_view(request):
    role = request.user.profile.role.name if request.user.profile.role else None
    if role not in ['COMPANY_ADMIN', 'SUPER_ADMIN']:
        return None, "Access denied. Only Admins can manage settings."
    
    company = request.user.profile.company
    if not company and role == 'SUPER_ADMIN':
        from .models import Client
        company = Client.objects.filter(is_deleted=False).first()
        
    if not company:
        return None, "No company associated with user."
        
    return company, None


@login_required
def whatsapp_settings(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    try:
        setting = WhatsAppSetting.objects.get(company=company)
    except WhatsAppSetting.DoesNotExist:
        setting = WhatsAppSetting(company=company)

    if request.method == 'POST':
        form = WhatsAppSettingForm(request.POST, instance=setting)
        if form.is_valid():
            inst = form.save(commit=False)
            if not inst.auto_id:
                inst.auto_id = get_auto_id(WhatsAppSetting)
            if not inst.creator:
                inst.creator = request.user
            inst.updater = request.user
            inst.save()
            messages.success(request, "WhatsApp settings updated successfully.")
            return redirect('whatsapp_settings')
    else:
        initial_data = {}
        if not setting.pk or not setting.url:
            initial_data['url'] = 'http://wawy.org/conv_wa.php'
        form = WhatsAppSettingForm(instance=setting, initial=initial_data)

    # Build the webhook URL for this company so admin can copy-paste it into wawy.org
    from django.contrib.sites.shortcuts import get_current_site
    server_base = f"{request.scheme}://{request.get_host()}"
    webhook_url = f"{server_base}/api/whatsapp/webhook/?number=#whats_number#&msg=#message#&choice_id=#selection#&company_id={company.id}"

    return render(request, 'settings/whatsapp_settings.html', {
        'form': form,
        'title': 'WhatsApp Settings',
        'webhook_url': webhook_url,
        'company_id': company.id,
    })


@login_required
def whatsapp_template_list(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    search = request.GET.get('search', '')
    queryset = WhatsAppTemplate.objects.filter(company=company, is_deleted=False).order_by('-date_added')

    if search:
        queryset = queryset.filter(template_name__icontains=search)

    paginator = Paginator(queryset, 10)
    page_obj = paginator.get_page(request.GET.get('page'))

    from .wawy_service import ACTIVE_SYSTEM_TEMPLATES
    setting = WhatsAppSetting.objects.filter(company=company).first()
    wa_username = setting.username if setting and setting.username else ''

    return render(request, 'settings/template_list.html', {
        'page_obj': page_obj,
        'search': search,
        'title': 'WhatsApp Templates',
        'system_templates': ACTIVE_SYSTEM_TEMPLATES,
        'wa_username': wa_username,
        'has_wa_settings': bool(wa_username),
    })


@login_required
def whatsapp_template_create(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    if request.method == 'POST':
        form = WhatsAppTemplateForm(request.POST, request=request)
        if form.is_valid():
            template = form.save(commit=False)
            template.company = company
            template.auto_id = get_auto_id(WhatsAppTemplate)
            template.creator = request.user
            template.save()

            sync_wawy = form.cleaned_data.get('sync_to_wawy', True)
            wawy_name = (template.wawy_template_name or template.template_name).strip().lower().replace(' ', '')
            if sync_wawy and wawy_name:
                from .wawy_service import WawyClient, clean_phone_for_wawy
                setting = WhatsAppSetting.objects.filter(company=company).first()
                wawy_user = (setting.username if setting and setting.username else 'mobiz').strip()
                wawy_pass = (
                    (getattr(setting, 'panel_password', '') or setting.password)
                    if setting and (getattr(setting, 'panel_password', '') or setting.password)
                    else 'Mobiz123@'
                ).strip()
                wc = WawyClient(username=wawy_user, password=wawy_pass)
                ok, _ = wc.login()
                if not ok and wawy_user != 'mobiz':
                    wc = WawyClient(username='mobiz', password='Mobiz123@')
                    ok, _ = wc.login()
                if ok:
                    senders = wc.get_senders()
                    sender_id = None
                    if setting and setting.sender_id:
                        for s in senders:
                            if s['sender_id'] == setting.sender_id or s['number'] == setting.sender_id:
                                sender_id = s['sender_id']
                                break
                    if not sender_id and company.phone:
                        c_clean = clean_phone_for_wawy(company.phone)
                        for s in senders:
                            if s['number'] == c_clean:
                                sender_id = s['sender_id']
                                break
                    if not sender_id and senders:
                        sender_id = senders[0]['sender_id']

                    if sender_id:
                        cat = form.cleaned_data.get('category', '12')
                        mtype = form.cleaned_data.get('msgtype', '1')
                        succ, w_msg = wc.submit_template(sender_id, {
                            'wawy_template_name': wawy_name,
                            'template_name': template.template_name,
                            'content': template.content,
                            'category': cat,
                            'msgtype': mtype,
                        })
                        if succ:
                            messages.success(request, f"WhatsApp template created in Mobiz and submitted to Wawy & Meta ({w_msg}).")
                        else:
                            messages.warning(request, f"WhatsApp template saved, but Wawy returned: {w_msg}")
                        return redirect('whatsapp_template_list')

            messages.success(request, "WhatsApp template created successfully.")
            return redirect('whatsapp_template_list')
    else:
        form = WhatsAppTemplateForm(request=request)

    return render(request, 'settings/template_create.html', {
        'form': form,
        'title': 'Create Template',
        'is_edit': False,
    })


@login_required
def whatsapp_template_edit(request, id):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')
    template = get_object_or_404(WhatsAppTemplate, id=id, company=company, is_deleted=False)

    if request.method == 'POST':
        form = WhatsAppTemplateForm(request.POST, instance=template, request=request)
        if form.is_valid():
            inst = form.save(commit=False)
            inst.updater = request.user
            inst.save()
            messages.success(request, "WhatsApp template updated successfully.")
            return redirect('whatsapp_template_list')
    else:
        form = WhatsAppTemplateForm(instance=template, request=request)

    return render(request, 'settings/template_create.html', {
        'form': form,
        'title': 'Edit Template',
        'is_edit': True,
    })


@login_required
def whatsapp_template_delete(request, id):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')
    template = get_object_or_404(WhatsAppTemplate, id=id, company=company)
    template.is_deleted = True
    template.save()
    messages.success(request, "WhatsApp template deleted successfully.")
    return redirect('whatsapp_template_list')


@login_required
def superadmin_whatsapp_hub(request):
    is_superadmin = request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role and request.user.profile.role.name == 'SUPER_ADMIN')
    if not is_superadmin:
        messages.error(request, "Permission denied. Only Super Admin can access WhatsApp Automation Hub.")
        return redirect('dashboard')

    from .wawy_service import WawyClient, ACTIVE_SYSTEM_TEMPLATES, clean_phone_for_wawy

    # Test master Wawy connection
    client = WawyClient(username='mobiz', password='Mobiz123@')
    wawy_connected, wawy_msg = client.login()
    senders = client.get_senders() if wawy_connected else []
    senders_map = {s['number']: s['sender_id'] for s in senders}

    search = request.GET.get('search', '').strip()
    selected_company_id = request.GET.get('company_id', '').strip()

    clients_qs = Client.objects.filter(is_deleted=False).order_by('-date_added')
    if search:
        clients_qs = clients_qs.filter(
            Q(company_name__icontains=search) |
            Q(phone__icontains=search) |
            Q(client_code__icontains=search)
        )

    client_data = []
    active_keys = [t['wawy_template_name'].lower() for t in ACTIVE_SYSTEM_TEMPLATES]

    for c in clients_qs:
        setting = WhatsAppSetting.objects.filter(company=c).first()
        c_phone = clean_phone_for_wawy(c.phone) if c.phone else ''
        sender_id = setting.sender_id if setting and setting.sender_id else senders_map.get(c_phone, '')

        # Count synced templates in DB
        db_count = WhatsAppTemplate.objects.filter(
            company=c,
            is_deleted=False,
            wawy_template_name__in=active_keys
        ).count()

        client_data.append({
            'client': c,
            'setting': setting,
            'clean_phone': c_phone,
            'sender_id': sender_id,
            'templates_synced': db_count,
            'total_templates': len(ACTIVE_SYSTEM_TEMPLATES),
            'is_fully_synced': db_count >= len(ACTIVE_SYSTEM_TEMPLATES),
        })

    paginator = Paginator(client_data, 15)
    page_obj = paginator.get_page(request.GET.get('page'))

    # Build all_companies list for single-template deploy modal
    all_companies = [
        {
            'id': str(item['client'].id),
            'name': item['client'].company_name,
            'phone': item['client'].phone or '',
            'wa_username': item['setting'].username if item['setting'] else '',
            'wa_password': item['setting'].panel_password if item['setting'] and item['setting'].panel_password else '',
            'sender_id': (
                item['setting'].sender_id
                if item['setting'] and item['setting'].sender_id and '-' not in str(item['setting'].sender_id)
                else (item['setting'].whatsapp_number if item['setting'] and item['setting'].whatsapp_number else item['clean_phone'])
            ),
        }
        for item in client_data
    ]

    return render(request, 'superadmin/whatsapp_hub.html', {
        'page_obj': page_obj,
        'search': search,
        'selected_company_id': selected_company_id,
        'wawy_connected': wawy_connected,
        'wawy_msg': wawy_msg,
        'senders_count': len(senders),
        'active_templates': ACTIVE_SYSTEM_TEMPLATES,
        'all_companies': all_companies,
        'title': 'WhatsApp Automation Hub - Superadmin',
    })


@login_required
def superadmin_whatsapp_deploy(request):
    is_superadmin = request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role and request.user.profile.role.name == 'SUPER_ADMIN')
    if not is_superadmin:
        return JsonResponse({'status': 'error', 'message': 'Permission denied. Super Admin only.'}, status=403)

    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST method required.'}, status=405)

    from .wawy_service import deploy_active_templates_for_company

    company_id = request.POST.get('company_id')
    deploy_all = request.POST.get('deploy_all') == 'true'

    if deploy_all:
        clients = Client.objects.filter(is_deleted=False)
        total = clients.count()
        success_count = 0
        for c in clients:
            try:
                deploy_active_templates_for_company(c)
                success_count += 1
            except Exception:
                pass
        return JsonResponse({
            'status': 'success',
            'message': f"Templates successfully deployed to {success_count} of {total} companies."
        })

    if not company_id:
        return JsonResponse({'status': 'error', 'message': 'Company ID is required.'}, status=400)

    company = get_object_or_404(Client, id=company_id, is_deleted=False)
    wawy_username = (request.POST.get('wawy_username') or '').strip()
    wawy_password = (request.POST.get('wawy_password') or '').strip()
    sender_id = (request.POST.get('sender_id') or '').strip() or None
    save_setting = request.POST.get('save_setting') != 'false'

    try:
        results = deploy_active_templates_for_company(
            company,
            sender_id=sender_id,
            wawy_username=wawy_username or None,
            wawy_password=wawy_password or None,
            save_setting=save_setting
        )
        if not results.get('success', True):
            return JsonResponse({'status': 'error', 'message': results.get('error', 'Deployment failed.')}, status=400)

        return JsonResponse({
            'status': 'success',
            'message': f"Successfully deployed for {company.company_name}! ({results['saved_to_db']} saved in Mobiz DB, {results['deployed_to_wawy']} pushed to Wawy, {results['already_in_wawy']} verified)",
            'results': results
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
def superadmin_whatsapp_deploy_single(request):
    """Deploy a single system template to a specific company's Wawy account."""
    is_superadmin = request.user.is_superuser or (
        hasattr(request.user, 'profile') and
        request.user.profile.role and
        request.user.profile.role.name == 'SUPER_ADMIN'
    )
    if not is_superadmin:
        return JsonResponse({'status': 'error', 'message': 'Permission denied. Super Admin only.'}, status=403)

    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST method required.'}, status=405)

    from .wawy_service import ACTIVE_SYSTEM_TEMPLATES, WawyClient, clean_phone_for_wawy
    from .models import WhatsAppSetting, WhatsAppTemplate
    from core.functions import get_auto_id

    company_id = request.POST.get('company_id', '').strip()
    template_key = request.POST.get('template_key', '').strip()
    wawy_username = request.POST.get('wawy_username', '').strip()
    wawy_password = request.POST.get('wawy_password', '').strip()
    sender_id = request.POST.get('sender_id', '').strip() or None
    save_setting = request.POST.get('save_setting') != 'false'

    if not company_id:
        return JsonResponse({'status': 'error', 'message': 'Company ID is required.'}, status=400)
    if not template_key:
        return JsonResponse({'status': 'error', 'message': 'Template key is required.'}, status=400)
    if not wawy_username or not wawy_password:
        return JsonResponse({'status': 'error', 'message': 'Wawy username and password are required.'}, status=400)

    company = get_object_or_404(Client, id=company_id, is_deleted=False)

    # Find the matching system template
    tmpl = next((t for t in ACTIVE_SYSTEM_TEMPLATES if t['key'] == template_key), None)
    if not tmpl:
        return JsonResponse({'status': 'error', 'message': f'Template "{template_key}" not found in system templates.'}, status=404)

    try:
        # Login to Wawy
        client = WawyClient(username=wawy_username, password=wawy_password)
        ok, login_msg = client.login()
        if not ok:
            return JsonResponse({'status': 'error', 'message': f'Failed to login to Wawy: {login_msg}'}, status=400)

        senders = client.get_senders()

        # Determine Wawy internal sender_id (e.g. '1-139') AND phone number (e.g. '919496007007')
        chosen_sender_id = None
        chosen_sender_number = None
        setting = WhatsAppSetting.objects.filter(company=company).first()
        candidates = [
            sender_id,
            setting.sender_id if setting else '',
            setting.whatsapp_number if setting else '',
            clean_phone_for_wawy(company.phone) if company.phone else '',
        ]
        for cand in candidates:
            cand_str = (str(cand) if cand else '').strip()
            if not cand_str:
                continue
            cand_clean = clean_phone_for_wawy(cand_str) if '-' not in cand_str else ''
            for s in senders:
                if (
                    s['sender_id'] == cand_str
                    or s['number'] == cand_str
                    or (cand_clean and (s['number'] == cand_clean or s['number'].endswith(cand_clean[-9:])))
                ):
                    chosen_sender_id = s['sender_id']
                    chosen_sender_number = s['number']
                    break
            if chosen_sender_id:
                break

        if not chosen_sender_id and senders:
            chosen_sender_id = senders[0]['sender_id']
            chosen_sender_number = senders[0]['number']

        # Save settings if requested (never overwrite sender_id with internal '1-XX' ID)
        if save_setting:
            setting, _ = WhatsAppSetting.objects.get_or_create(
                company=company,
                defaults={'auto_id': get_auto_id(WhatsAppSetting)}
            )
            setting.username = wawy_username
            setting.panel_password = wawy_password
            if not setting.password:
                setting.password = wawy_password
            if chosen_sender_number and (not setting.sender_id or '-' in str(setting.sender_id)):
                setting.sender_id = chosen_sender_number
            if not setting.whatsapp_number:
                setting.whatsapp_number = chosen_sender_number or (clean_phone_for_wawy(company.phone) if company.phone else '')
            if not setting.url:
                setting.url = 'http://wawy.org/pushwhatsapp.php'
            setting.save()

        # Submit template to Wawy
        wawy_status = 'SKIPPED'
        wawy_message = 'No sender ID available'
        if chosen_sender_id:
            existing_templates = client.get_existing_templates()
            w_name = tmpl['wawy_template_name'].lower()
            if w_name in existing_templates:
                wawy_status = existing_templates[w_name].get('status', 'PENDING')
                wawy_message = f'Already in Wawy ({wawy_status})'
            else:
                success, msg = client.submit_template(chosen_sender_id, tmpl)
                if success:
                    wawy_status = 'SUBMITTED'
                    wawy_message = msg
                else:
                    wawy_status = 'FAILED'
                    wawy_message = msg

        # Save or update in Django DB
        db_status = 'SAVED'
        try:
            db_tmpl, created = WhatsAppTemplate.objects.get_or_create(
                company=company,
                wawy_template_name=tmpl['wawy_template_name'].lower(),
                defaults={
                    'auto_id': get_auto_id(WhatsAppTemplate),
                    'template_name': tmpl['template_name'],
                    'content': tmpl['content'],
                    'creator': request.user,
                }
            )
            if not created:
                db_tmpl.template_name = tmpl['template_name']
                db_tmpl.content = tmpl['content']
                db_tmpl.updater = request.user
                db_tmpl.is_deleted = False
                db_tmpl.save()
        except Exception as db_exc:
            db_status = f'DB Error: {db_exc}'

        return JsonResponse({
            'status': 'success' if wawy_status not in ('FAILED',) else 'partial',
            'message': f'Template "{tmpl["template_name"]}" processed for {company.company_name}.',
            'detail': {
                'template_name': tmpl['template_name'],
                'wawy_name': tmpl['wawy_template_name'],
                'wawy_status': wawy_status,
                'wawy_message': wawy_message,
                'db_status': db_status,
                'company': company.company_name,
                'sender_id': chosen_sender_id or 'None',
                'wawy_user': wawy_username,
            }
        })

    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@login_required
def company_whatsapp_deploy_single_template(request):
    """Company admin deploys a single system template to their Wawy account.
    Username auto-filled from WhatsApp settings; only password needed."""
    company, err = get_company_for_admin_view(request)
    if err:
        return JsonResponse({'status': 'error', 'message': err}, status=403)
    
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required'}, status=405)
    
    from .wawy_service import ACTIVE_SYSTEM_TEMPLATES, WawyClient, clean_phone_for_wawy
    from .models import WhatsAppSetting, WhatsAppTemplate
    from core.functions import get_auto_id
    
    template_key = request.POST.get('template_key', '').strip()
    wawy_password = request.POST.get('wawy_password', '').strip()
    
    if not template_key or not wawy_password:
        return JsonResponse({'status': 'error', 'message': 'Template key and password required.'}, status=400)
    
    setting = WhatsAppSetting.objects.filter(company=company).first()
    if not setting or not setting.username:
        return JsonResponse({'status': 'error', 'message': 'WhatsApp username not configured in settings.'}, status=400)
    
    tmpl = next((t for t in ACTIVE_SYSTEM_TEMPLATES if t['key'] == template_key), None)
    if not tmpl:
        return JsonResponse({'status': 'error', 'message': 'Template not found.'}, status=404)
    
    try:
        client = WawyClient(username=setting.username, password=wawy_password)
        ok, msg = client.login()
        if not ok:
            return JsonResponse({'status': 'error', 'message': f'Wawy login failed: {msg}'}, status=400)
        
        senders = client.get_senders()
        sender_id = setting.sender_id
        if not sender_id and senders:
            c_phone = clean_phone_for_wawy(company.phone) if company.phone else ''
            for s in senders:
                if c_phone and s['number'].endswith(c_phone[-9:]):
                    sender_id = s['sender_id']
                    break
            if not sender_id:
                sender_id = senders[0]['sender_id']
        
        if not sender_id:
            return JsonResponse({'status': 'error', 'message': 'No sender ID found in Wawy account.'}, status=400)
        
        existing = client.get_existing_templates()
        w_name = tmpl['wawy_template_name'].lower()
        if w_name in existing:
            wawy_status = existing[w_name].get('status', 'PENDING')
            wawy_message = f'Already exists in Wawy ({wawy_status})'
        else:
            success, wawy_message = client.submit_template(sender_id, tmpl)
            wawy_status = 'SUBMITTED' if success else 'FAILED'
        
        # Save or update local DB
        db_tmpl, created = WhatsAppTemplate.objects.get_or_create(
            company=company,
            wawy_template_name=w_name,
            defaults={
                'auto_id': get_auto_id(WhatsAppTemplate),
                'template_name': tmpl['template_name'],
                'content': tmpl['content'],
                'creator': request.user,
            }
        )
        if not created:
            db_tmpl.template_name = tmpl['template_name']
            db_tmpl.content = tmpl['content']
            db_tmpl.is_deleted = False
            db_tmpl.updater = request.user
            db_tmpl.save()
        
        return JsonResponse({
            'status': 'success' if wawy_status != 'FAILED' else 'partial',
            'message': f'Template "{tmpl["template_name"]}" successfully deployed to Wawy.',
            'wawy_status': wawy_status,
            'wawy_message': wawy_message,
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


def company_whatsapp_deploy(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    if request.method == 'POST':
        from .wawy_service import deploy_active_templates_for_company
        try:
            results = deploy_active_templates_for_company(company)
            messages.success(
                request,
                f"Successfully synced {results['saved_to_db']} active templates! ({results['deployed_to_wawy']} submitted to Wawy, {results['already_in_wawy']} verified in Wawy)"
            )
        except Exception as e:
            messages.error(request, f"Deployment failed: {str(e)}")

    return redirect('whatsapp_settings')


def _parse_stock_datetime(raw_val, fallback_dt=None):
    """Parse an Excel cell or date string into a timezone-aware UTC midnight datetime."""
    from datetime import datetime, date, timezone as dt_timezone
    if raw_val is None or raw_val == "":
        return fallback_dt

    parsed_date = None
    if isinstance(raw_val, datetime):
        parsed_date = raw_val.date()
    elif isinstance(raw_val, date):
        parsed_date = raw_val
    else:
        s = str(raw_val).strip()
        if not s:
            return fallback_dt
        for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%Y/%m/%d', '%d %b %Y', '%d-%b-%Y', '%d %B %Y'):
            try:
                parsed_date = datetime.strptime(s, fmt).date()
                break
            except ValueError:
                continue

    if parsed_date is None:
        return fallback_dt
    return datetime(parsed_date.year, parsed_date.month, parsed_date.day, 0, 0, 0, tzinfo=dt_timezone.utc)


def _apply_stock_date_and_tx(stock, user, prev_qty, new_qty, chosen_dt=None, is_create=False, reason='opening_stock', notes=''):
    """Apply custom stock date_added/date_updated and log opening/adjustment StockTransaction."""
    from decimal import Decimal
    prev_d = Decimal(prev_qty or 0)
    new_d = Decimal(new_qty or 0)
    delta = new_d - prev_d

    if chosen_dt:
        if is_create:
            Stock.objects.filter(id=stock.id).update(date_added=chosen_dt, date_updated=chosen_dt)
        else:
            Stock.objects.filter(id=stock.id).update(date_added=chosen_dt, date_updated=chosen_dt)

    if delta != 0:
        tx = StockTransaction.objects.create(
            auto_id=get_auto_id(StockTransaction),
            creator=user,
            company=stock.company,
            stock=stock,
            transaction_type=StockTransaction.TYPE_IN if delta > 0 else StockTransaction.TYPE_OUT,
            quantity=abs(delta),
            unit_cost=stock.purchase_rate or Decimal('0.00'),
            reason=reason,
            notes=notes,
            previous_quantity=prev_d,
            new_quantity=new_d,
        )
        if chosen_dt:
            StockTransaction.objects.filter(id=tx.id).update(date_added=chosen_dt, date_updated=chosen_dt)


@login_required
def stock_sample_excel(request):
    import io
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Stock Items Template"

    headers = [
        "Product Code",
        "Spare Part No",
        "Alternate No",
        "Category",
        "Sub Category",
        "Brand",
        "Product Name *",
        "Country of Origin",
        "Supplier Name",
        "Stock Count",
        "Unit *",
        "Purchase Rate",
        "Selling Rate *",
        "Tax %",
        "Trading Item (Yes/No)",
        "Operational Item (Yes/No)",
        "Stock Date (YYYY-MM-DD)"
    ]
    ws.append(headers)

    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for col_num in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_num)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_align

    sample_rows = [
        [
            "PRD-101",
            "SP-SH-01",
            "ALT-SH-99",
            "WASHING",
            "BODY WASH",
            "Sonax",
            "Car Wash Shampoo 5L",
            "Germany",
            "Al Futtaim Auto Parts",
            25,
            "Can",
            45.00,
            75.00,
            5.00,
            "Yes",
            "Yes",
            "2026-12-01"
        ],
        [
            "PRD-102",
            "OF-BOSCH-22",
            "OF-OEM-110",
            "OIL & FILTER",
            "BOSCH OIL FILTER",
            "Bosch",
            "Oil Filter OF-22",
            "Japan",
            "Emirates Spares LLC",
            50,
            "Piece",
            18.00,
            32.00,
            5.00,
            "Yes",
            "No",
            "2026-12-01"
        ],
        [
            "PRD-103",
            "MF-MEG-40",
            "",
            "INTERIOR & EXTERIOR",
            "BODY POLISH",
            "Meguiar's",
            "Microfiber Cloth 40x40",
            "USA",
            "Speedway Car Care",
            100,
            "Piece",
            4.50,
            10.00,
            5.00,
            "No",
            "Yes",
            ""
        ]
    ]

    for row_data in sample_rows:
        ws.append(row_data)

    # Auto-adjust column widths
    for col in ws.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = openpyxl.utils.get_column_letter(col[0].column)
        ws.column_dimensions[col_letter].width = max(max_len + 5, 18)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    response = HttpResponse(
        output.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response['Content-Disposition'] = 'attachment; filename="stock_items_template.xlsx"'
    return response


@login_required
def stock_import_excel(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role.name in ['COMPANY_ADMIN', 'BRANCH_ADMIN'])):
        messages.error(request, "You do not have permission to import stock items.")
        return redirect('stock_list')

    company = None
    if not request.user.is_superuser:
        company = getattr(getattr(request.user, 'profile', None), 'company', None)
        if not company:
            messages.error(request, "Company configuration missing.")
            return redirect('dashboard')
    else:
        company_id = request.POST.get('company_id')
        if company_id:
            from client_management.models import Client
            company = Client.objects.filter(id=company_id, is_deleted=False).first()
        if not company and hasattr(request.user, 'profile') and request.user.profile.company:
            company = request.user.profile.company

    if request.method == 'POST':
        excel_file = request.FILES.get('excel_file')
        if not excel_file:
            messages.error(request, "Please select an Excel file (.xlsx) to upload.")
            return redirect('stock_list')

        if not excel_file.name.lower().endswith(('.xlsx', '.xls')):
            messages.error(request, "Invalid file format. Please upload an .xlsx file.")
            return redirect('stock_list')

        import openpyxl
        from decimal import Decimal
        from master.models import Supplier, ExpenseHead, StockGroup, StockSubGroup

        try:
            wb = openpyxl.load_workbook(excel_file, data_only=True)
            ws = wb.active
        except Exception as e:
            messages.error(request, f"Failed to read Excel file: {str(e)}")
            return redirect('stock_list')

        rows = list(ws.iter_rows(values_only=True))
        if not rows or len(rows) < 2:
            messages.error(request, "The uploaded Excel sheet contains no data rows.")
            return redirect('stock_list')

        h_clean = [str(h).replace('*', '').strip().lower() if h is not None else "" for h in rows[0]]

        def find_idx(*keywords):
            for kw in keywords:
                kw = kw.strip().lower()
                for i, h in enumerate(h_clean):
                    if h == kw or h.startswith(kw) or kw in h.split():
                        return i
            for kw in sorted(keywords, key=len, reverse=True):
                kw = kw.strip().lower()
                if len(kw) >= 4:
                    for i, h in enumerate(h_clean):
                        if kw in h:
                            return i
            return -1

        idx_code = find_idx("product code", "code")
        idx_part = find_idx("spare part no", "spart no", "part no", "part number", "part")
        idx_alt = find_idx("alternate no", "alternate part no", "alternate number", "alternate", "alt no")
        idx_cat = find_idx("category", "stock group", "group")
        idx_subcat = find_idx("sub category", "subcategory", "sub group", "subgroup")
        idx_brand = find_idx("brand")
        idx_name = find_idx("product name", "item name", "product", "name")
        idx_country = find_idx("country of origin", "origin", "country")
        idx_supplier = find_idx("supplier name", "supplier")
        idx_qty = find_idx("stock count", "quantity", "qty", "stock")
        idx_unit = find_idx("unit")
        idx_purchase = find_idx("purchase rate", "purchase price", "purchase")
        idx_selling = find_idx("selling rate", "selling price", "sale rate", "selling")
        idx_tax = find_idx("tax %", "tax", "vat %", "vat", "gst")
        idx_trading = find_idx("trading item", "trading")
        idx_operational = find_idx("operational item", "operational")
        idx_date = find_idx("stock date", "opening date", "date")

        modal_stock_dt = _parse_stock_datetime(request.POST.get('stock_date', '').strip())

        if idx_name == -1:
            idx_name = 4 if len(h_clean) > 4 else 2

        def parse_decimal(val, default=Decimal('0.00')):
            if val is None or val == "":
                return default
            try:
                clean_str = str(val).replace(',', '').replace('$', '').replace('₹', '').replace('AED', '').strip()
                return Decimal(clean_str)
            except Exception:
                return default

        def parse_bool(val, default=True):
            if val is None or val == "":
                return default
            s = str(val).strip().lower()
            if s in ['yes', 'y', '1', 'true', 'trading', 'operational']:
                return True
            if s in ['no', 'n', '0', 'false']:
                return False
            return default

        default_expense_head = ExpenseHead.objects.filter(
            Q(company=company) | Q(company__isnull=True),
            name__iexact='Purchase',
            is_deleted=False
        ).first()

        created_count = 0
        updated_count = 0
        skipped_count = 0

        group_cache = {}
        subgroup_cache = {}

        for row_idx, row in enumerate(rows[1:], start=2):
            if not row or all(v is None or str(v).strip() == "" for v in row):
                continue

            item_name = str(row[idx_name]).strip() if (idx_name != -1 and idx_name < len(row) and row[idx_name]) else ""
            if not item_name:
                skipped_count += 1
                continue

            product_code = str(row[idx_code]).strip() if (idx_code != -1 and idx_code < len(row) and row[idx_code]) else ""
            part_number = str(row[idx_part]).strip() if (idx_part != -1 and idx_part < len(row) and row[idx_part]) else ""
            alternate_part_number = str(row[idx_alt]).strip() if (idx_alt != -1 and idx_alt < len(row) and row[idx_alt]) else ""
            cat_name = str(row[idx_cat]).strip() if (idx_cat != -1 and idx_cat < len(row) and row[idx_cat]) else ""
            subcat_name = str(row[idx_subcat]).strip() if (idx_subcat != -1 and idx_subcat < len(row) and row[idx_subcat]) else ""
            brand = str(row[idx_brand]).strip() if (idx_brand != -1 and idx_brand < len(row) and row[idx_brand]) else ""
            country_of_origin = str(row[idx_country]).strip() if (idx_country != -1 and idx_country < len(row) and row[idx_country]) else ""
            supplier_raw = str(row[idx_supplier]).strip() if (idx_supplier != -1 and idx_supplier < len(row) and row[idx_supplier]) else ""
            qty_val = parse_decimal(row[idx_qty] if (idx_qty != -1 and idx_qty < len(row)) else None, Decimal('0.00'))
            raw_unit = str(row[idx_unit]).strip().lower() if (idx_unit != -1 and idx_unit < len(row) and row[idx_unit]) else "piece"
            if 'ltr' in raw_unit:
                unit_val = 'Litre'
            elif 'drum' in raw_unit or 'barrel' in raw_unit:
                unit_val = 'Barrel'
            elif 'box' in raw_unit:
                unit_val = 'Box'
            elif 'can' in raw_unit:
                unit_val = 'Can'
            elif 'bottle' in raw_unit:
                unit_val = 'Bottle'
            else:
                unit_val = 'Piece'

            purchase_rate_val = parse_decimal(row[idx_purchase] if (idx_purchase != -1 and idx_purchase < len(row)) else None, Decimal('0.00'))
            selling_price_val = parse_decimal(row[idx_selling] if (idx_selling != -1 and idx_selling < len(row)) else None, Decimal('0.00'))
            tax_percent_val = parse_decimal(row[idx_tax] if (idx_tax != -1 and idx_tax < len(row)) else None, Decimal('0.00'))
            is_trading_val = parse_bool(row[idx_trading] if (idx_trading != -1 and idx_trading < len(row)) else None, default=True)
            is_operational_val = parse_bool(row[idx_operational] if (idx_operational != -1 and idx_operational < len(row)) else None, default=False)

            # Resolve Category (StockGroup)
            group_obj = None
            if cat_name:
                if cat_name in group_cache:
                    group_obj = group_cache[cat_name]
                else:
                    group_obj = StockGroup.objects.filter(company=company, name__iexact=cat_name, is_deleted=False).first()
                    if not group_obj:
                        group_obj = StockGroup.objects.filter(company__isnull=True, name__iexact=cat_name, is_deleted=False).first()
                    if not group_obj and company:
                        try:
                            group_obj = StockGroup.objects.create(
                                auto_id=get_auto_id(StockGroup),
                                creator=request.user,
                                company=company,
                                name=cat_name
                            )
                        except Exception:
                            group_obj = None
                    group_cache[cat_name] = group_obj

            # Resolve Sub Category (StockSubGroup)
            subgroup_obj = None
            if group_obj and subcat_name:
                sub_key = (cat_name, subcat_name)
                if sub_key in subgroup_cache:
                    subgroup_obj = subgroup_cache[sub_key]
                else:
                    subgroup_obj = StockSubGroup.objects.filter(company=company, group=group_obj, name__iexact=subcat_name, is_deleted=False).first()
                    if not subgroup_obj:
                        subgroup_obj = StockSubGroup.objects.filter(company__isnull=True, group=group_obj, name__iexact=subcat_name, is_deleted=False).first()
                    if not subgroup_obj and company:
                        try:
                            subgroup_obj = StockSubGroup.objects.create(
                                auto_id=get_auto_id(StockSubGroup),
                                creator=request.user,
                                company=company,
                                group=group_obj,
                                name=subcat_name
                            )
                        except Exception:
                            subgroup_obj = None
                    subgroup_cache[sub_key] = subgroup_obj

            # Resolve or create Supplier
            supplier_obj = None
            if supplier_raw and company:
                supplier_obj = Supplier.objects.filter(company=company, name__iexact=supplier_raw, is_deleted=False).first()
                if not supplier_obj:
                    try:
                        supplier_obj = Supplier.objects.create(
                            auto_id=get_auto_id(Supplier),
                            creator=request.user,
                            company=company,
                            name=supplier_raw
                        )
                    except Exception:
                        supplier_obj = None

            # Check if exists by product_code, part_number, or item_name
            stock = None
            if product_code and company:
                stock = Stock.objects.filter(company=company, product_code__iexact=product_code, is_deleted=False).first()
            if not stock and part_number and company:
                stock = Stock.objects.filter(company=company, part_number__iexact=part_number, is_deleted=False).first()
            if not stock and company:
                stock = Stock.objects.filter(company=company, item_name__iexact=item_name, is_deleted=False).first()

            if stock:
                prev_qty = stock.quantity or Decimal('0.00')
                # Update existing
                if product_code:
                    stock.product_code = product_code
                if part_number:
                    stock.part_number = part_number
                if alternate_part_number:
                    stock.alternate_part_number = alternate_part_number
                if group_obj:
                    stock.group = group_obj
                if subgroup_obj:
                    stock.sub_group = subgroup_obj
                if brand:
                    stock.brand = brand
                if country_of_origin:
                    stock.country_of_origin = country_of_origin
                if supplier_obj:
                    stock.supplier = supplier_obj
                    stock.supplier_name = supplier_obj.name
                elif supplier_raw:
                    stock.supplier_name = supplier_raw
                stock.quantity = qty_val
                if unit_val:
                    stock.base_unit = unit_val
                    stock.unit = unit_val
                stock.purchase_rate = purchase_rate_val
                stock.selling_price = selling_price_val
                stock.tax_percent = tax_percent_val
                stock.vat_percent = tax_percent_val
                stock.igst_percent = tax_percent_val
                stock.is_trading = is_trading_val
                stock.is_operational = is_operational_val
                stock.updater = request.user
                stock.save()
                row_dt = _parse_stock_datetime(
                    row[idx_date] if (idx_date != -1 and idx_date < len(row)) else None,
                    fallback_dt=modal_stock_dt,
                )
                _apply_stock_date_and_tx(
                    stock, request.user, prev_qty, qty_val,
                    chosen_dt=row_dt, is_create=False,
                    reason='opening_stock', notes='Excel bulk import update',
                )
                updated_count += 1
            else:
                # Create new
                stock = Stock(
                    auto_id=get_auto_id(Stock),
                    creator=request.user,
                    company=company,
                    group=group_obj,
                    sub_group=subgroup_obj,
                    product_code=product_code,
                    part_number=part_number or product_code,
                    alternate_part_number=alternate_part_number,
                    brand=brand,
                    item_name=item_name,
                    country_of_origin=country_of_origin,
                    supplier=supplier_obj,
                    supplier_name=supplier_obj.name if supplier_obj else supplier_raw,
                    quantity=qty_val,
                    base_unit=unit_val,
                    unit=unit_val,
                    purchase_rate=purchase_rate_val,
                    selling_price=selling_price_val,
                    tax_percent=tax_percent_val,
                    vat_percent=tax_percent_val,
                    igst_percent=tax_percent_val,
                    is_trading=is_trading_val,
                    is_operational=is_operational_val,
                    expense_head=default_expense_head
                )
                stock.save()
                row_dt = _parse_stock_datetime(
                    row[idx_date] if (idx_date != -1 and idx_date < len(row)) else None,
                    fallback_dt=modal_stock_dt,
                )
                _apply_stock_date_and_tx(
                    stock, request.user, Decimal('0.00'), qty_val,
                    chosen_dt=row_dt, is_create=True,
                    reason='opening_stock', notes='Excel bulk import',
                )
                created_count += 1

        messages.success(request, f"Import complete: {created_count} added, {updated_count} updated ({skipped_count} skipped).")
        return redirect('stock_list')


@login_required
def stock_list(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role.name == 'COMPANY_ADMIN')):
        messages.error(request, "You do not have permission to access Stock Management.")
        return redirect('dashboard')

    search = request.GET.get('search', '')
    item_type = request.GET.get('type', '')
    selected_category = request.GET.get('category', '').strip()
    
    company = None
    if request.user.is_superuser:
        stocks = Stock.objects.filter(is_deleted=False).select_related('group', 'sub_group', 'supplier', 'company').order_by('-date_added')
    else:
        company = getattr(getattr(request.user, 'profile', None), 'company', None)
        if company:
            stocks = Stock.objects.filter(
                company=company,
                is_deleted=False
            ).select_related('group', 'sub_group', 'supplier', 'company').order_by('-date_added')
        else:
            stocks = Stock.objects.none()

    if search:
        stocks = stocks.filter(
            Q(item_name__icontains=search) |
            Q(brand__icontains=search) |
            Q(product_code__icontains=search) |
            Q(part_number__icontains=search) |
            Q(alternate_part_number__icontains=search) |
            Q(group__name__icontains=search) |
            Q(sub_group__name__icontains=search) |
            Q(supplier_name__icontains=search) |
            Q(country_of_origin__icontains=search)
        )

    if item_type == 'trading':
        stocks = stocks.filter(is_trading=True, is_operational=False)
    elif item_type == 'operational':
        stocks = stocks.filter(is_operational=True, is_trading=False)
    elif item_type == 'both':
        stocks = stocks.filter(is_trading=True, is_operational=True)

    if selected_category == 'uncategorized':
        stocks = stocks.filter(group__isnull=True)
    elif selected_category:
        import uuid as _uuid_cat
        try:
            _uuid_cat.UUID(selected_category)
            stocks = stocks.filter(group_id=selected_category)
        except ValueError:
            selected_category = ''

    from master.models import StockGroup
    if request.user.is_superuser:
        categories = StockGroup.objects.filter(is_deleted=False).order_by('name')
    elif company:
        categories = StockGroup.objects.filter(
            Q(company=company) | Q(stocks__company=company, stocks__is_deleted=False),
            is_deleted=False,
        ).distinct().order_by('name')
    else:
        categories = StockGroup.objects.none()

    paginator = Paginator(stocks, 15)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    page_range_items = [
        {'num': p, 'is_ellipsis': p == paginator.ELLIPSIS}
        for p in paginator.get_elided_page_range(page_obj.number, on_each_side=2, on_ends=1)
    ]

    from client_management.models import Client
    companies = Client.objects.filter(is_deleted=False).order_by('company_name') if request.user.is_superuser else []

    return render(request, 'stock/list.html', {
        'page_obj': page_obj,
        'page_range_items': page_range_items,
        'search': search,
        'selected_type': item_type,
        'selected_category': selected_category,
        'categories': categories,
        'companies': companies,
        'today_date': now().date().strftime('%Y-%m-%d'),
        'title': 'Stock Item',
    })


@login_required
def purchased_stock_list(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role.name == 'COMPANY_ADMIN') or (hasattr(request.user, 'profile') and request.user.profile.role.name == 'BRANCH_ADMIN')):
        messages.error(request, "You do not have permission to access Purchased Stock.")
        return redirect('dashboard')

    search = request.GET.get('search', '')
    company = getattr(getattr(request.user, 'profile', None), 'company', None)

    if request.user.is_superuser:
        stocks = Stock.objects.filter(is_deleted=False).select_related('group', 'sub_group', 'company').order_by('item_name')
    elif company:
        stocks = Stock.objects.filter(
            company=company,
            is_deleted=False
        ).select_related('group', 'sub_group', 'company').order_by('item_name')
    else:
        stocks = Stock.objects.none()

    if search:
        stocks = stocks.filter(item_name__icontains=search)

    from master.models import PurchaseInvoiceItem
    from django.db.models import Sum

    purchased_data = []
    for s in stocks:
        purchased_item_qs = PurchaseInvoiceItem.objects.filter(stock_item=s, is_deleted=False)
        if company:
            purchased_item_qs = purchased_item_qs.filter(purchase_invoice__company=company)

        agg = purchased_item_qs.aggregate(
            total_purchased_qty=Sum('quantity'),
            total_purchased_val=Sum('total_including_tax')
        )
        total_purchased_qty = agg['total_purchased_qty'] or 0
        total_purchased_val = agg['total_purchased_val'] or 0

        purchased_data.append({
            'stock': s,
            'total_purchased_qty': total_purchased_qty,
            'total_purchased_val': total_purchased_val,
            'current_stock_qty': s.quantity or 0,
        })

    paginator = Paginator(purchased_data, 15)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    return render(request, 'stock/purchased_stock_list.html', {
        'page_obj': page_obj,
        'search': search,
        'title': 'Purchased Stock',
    })


@login_required
def stock_create(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role.name == 'COMPANY_ADMIN')):
        messages.error(request, "You do not have permission to access Stock Management.")
        return redirect('dashboard')

    form = StockForm(request.POST or None, request=request)
    if request.method == 'POST':
        if form.is_valid():
            stock = form.save(commit=False)
            stock.auto_id = get_auto_id(Stock)
            stock.creator = request.user
            
            if not request.user.is_superuser:
                stock.company = request.user.profile.company
            else:
                stock.company = form.cleaned_data.get('company')

            stock.save()
            chosen_dt = _parse_stock_datetime(request.POST.get('stock_date', '').strip())
            from decimal import Decimal
            _apply_stock_date_and_tx(
                stock, request.user, Decimal('0.00'), stock.quantity or Decimal('0.00'),
                chosen_dt=chosen_dt, is_create=True,
                reason='opening_stock', notes='Manual stock creation',
            )
            messages.success(request, "Stock item created successfully")
            return redirect('stock_list')
        else:
            messages.error(request, "Please correct the errors below.")

    import json
    from tax_management.models import CompanyTax, Tax
    company_tax_map = {}
    if request.user.is_superuser:
        from client_management.models import Client
        for cl in Client.objects.filter(is_deleted=False).select_related('country'):
            c_name = cl.country.name if cl.country else 'India'
            c_is_india = (c_name.strip().lower() == 'india')
            t_label = "VAT"
            t_rate = 0.0
            cgst_r = 0.0
            sgst_r = 0.0
            igst_r = 0.0
            if c_is_india:
                t_label = "GST"
                t_rate = 18.0
                cgst_r = 9.0
                sgst_r = 9.0
                igst_r = 18.0
            else:
                cts = CompanyTax.objects.filter(company=cl, is_enabled=True, is_deleted=False).select_related('tax')
                if cts.exists():
                    t0 = cts.first().tax
                    t_label = t0.name
                    t_rate = float(t0.percent)
                elif cl.country:
                    t_obj = Tax.objects.filter(country=cl.country, is_deleted=False).first()
                    if t_obj:
                        t_label = t_obj.name
                        t_rate = float(t_obj.percent)
                    elif 'emirates' in c_name.lower() or 'uae' in c_name.lower():
                        t_label = "VAT"
                        t_rate = 5.0
                    elif 'saudi' in c_name.lower():
                        t_label = "VAT"
                        t_rate = 15.0
                    elif 'oman' in c_name.lower():
                        t_label = "VAT"
                        t_rate = 5.0
                igst_r = t_rate
            company_tax_map[str(cl.id)] = {
                'country_name': c_name,
                'is_india': c_is_india,
                'tax_label': t_label,
                'default_tax_rate': t_rate,
                'default_cgst_rate': cgst_r,
                'default_sgst_rate': sgst_r,
                'default_igst_rate': igst_r,
            }

    country = getattr(form, 'country', None)
    country_name = country.name if country else 'India'
    is_india = getattr(form, 'is_india', True)

    from master.models import StockSubGroup
    from django.db.models import Q
    subgroup_company = None
    if not request.user.is_superuser and hasattr(request.user, 'profile') and request.user.profile.company:
        subgroup_company = request.user.profile.company
    if subgroup_company:
        sg_qs = StockSubGroup.objects.filter(Q(company=subgroup_company) | Q(company__isnull=True), is_deleted=False).select_related('group').order_by('name')
    else:
        sg_qs = StockSubGroup.objects.filter(is_deleted=False).select_related('group').order_by('name')
    subgroups_list = [{'id': str(sg.id), 'name': sg.name, 'group_id': str(sg.group_id)} for sg in sg_qs]

    return render(request, 'stock/create.html', {
        'form': form,
        'title': 'Create Stock Item',
        'is_india': is_india,
        'country_name': country_name,
        'tax_label': getattr(form, 'tax_label', 'VAT'),
        'default_tax_rate': getattr(form, 'default_tax_rate', 0),
        'company_tax_map_json': json.dumps(company_tax_map) if request.user.is_superuser else '{}',
        'subgroups_json': json.dumps(subgroups_list),
        'stock_date_value': request.POST.get('stock_date', '').strip() or now().date().strftime('%Y-%m-%d'),
    })


@login_required
def stock_edit(request, id):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role.name == 'COMPANY_ADMIN')):
        messages.error(request, "You do not have permission to access Stock Management.")
        return redirect('dashboard')

    if request.user.is_superuser:
        stock = get_object_or_404(Stock, id=id, is_deleted=False)
    else:
        company = request.user.profile.company
        stock = get_object_or_404(Stock, id=id, company=company, is_deleted=False)

    from decimal import Decimal
    prev_qty = stock.quantity or Decimal('0.00')
    form = StockForm(request.POST or None, instance=stock, request=request)
    if request.method == 'POST':
        if form.is_valid():
            s = form.save(commit=False)
            s.updater = request.user
            if request.user.is_superuser and 'company' in form.cleaned_data:
                s.company = form.cleaned_data.get('company')
            s.save()
            chosen_dt = _parse_stock_datetime(request.POST.get('stock_date', '').strip())
            _apply_stock_date_and_tx(
                s, request.user, prev_qty, s.quantity or Decimal('0.00'),
                chosen_dt=chosen_dt, is_create=False,
                reason='audit_addition' if (s.quantity or 0) >= prev_qty else 'audit_reduction',
                notes='Manual stock edit',
            )
            messages.success(request, "Stock item updated successfully")
            return redirect('stock_list')
        else:
            messages.error(request, "Please correct the errors below.")

    import json
    from tax_management.models import CompanyTax, Tax
    company_tax_map = {}
    if request.user.is_superuser:
        from client_management.models import Client
        for cl in Client.objects.filter(is_deleted=False).select_related('country'):
            c_name = cl.country.name if cl.country else 'India'
            c_is_india = (c_name.strip().lower() == 'india')
            t_label = "VAT"
            t_rate = 0.0
            cgst_r = 0.0
            sgst_r = 0.0
            igst_r = 0.0
            if c_is_india:
                t_label = "GST"
                t_rate = 18.0
                cgst_r = 9.0
                sgst_r = 9.0
                igst_r = 18.0
            else:
                cts = CompanyTax.objects.filter(company=cl, is_enabled=True, is_deleted=False).select_related('tax')
                if cts.exists():
                    t0 = cts.first().tax
                    t_label = t0.name
                    t_rate = float(t0.percent)
                elif cl.country:
                    t_obj = Tax.objects.filter(country=cl.country, is_deleted=False).first()
                    if t_obj:
                        t_label = t_obj.name
                        t_rate = float(t_obj.percent)
                    elif 'emirates' in c_name.lower() or 'uae' in c_name.lower():
                        t_label = "VAT"
                        t_rate = 5.0
                    elif 'saudi' in c_name.lower():
                        t_label = "VAT"
                        t_rate = 15.0
                    elif 'oman' in c_name.lower():
                        t_label = "VAT"
                        t_rate = 5.0
                igst_r = t_rate
            company_tax_map[str(cl.id)] = {
                'country_name': c_name,
                'is_india': c_is_india,
                'tax_label': t_label,
                'default_tax_rate': t_rate,
                'default_cgst_rate': cgst_r,
                'default_sgst_rate': sgst_r,
                'default_igst_rate': igst_r,
            }

    country = getattr(form, 'country', None)
    country_name = country.name if country else 'India'
    is_india = getattr(form, 'is_india', True)

    from master.models import StockSubGroup
    from django.db.models import Q
    subgroup_company = None
    if not request.user.is_superuser and hasattr(request.user, 'profile') and request.user.profile.company:
        subgroup_company = request.user.profile.company
    elif stock and stock.company:
        subgroup_company = stock.company
    if subgroup_company:
        sg_qs = StockSubGroup.objects.filter(Q(company=subgroup_company) | Q(company__isnull=True), is_deleted=False).select_related('group').order_by('name')
    else:
        sg_qs = StockSubGroup.objects.filter(is_deleted=False).select_related('group').order_by('name')
    subgroups_list = [{'id': str(sg.id), 'name': sg.name, 'group_id': str(sg.group_id)} for sg in sg_qs]

    return render(request, 'stock/create.html', {
        'form': form,
        'title': 'Edit Stock Item',
        'is_edit': True,
        'is_india': is_india,
        'country_name': country_name,
        'tax_label': getattr(form, 'tax_label', 'VAT'),
        'default_tax_rate': getattr(form, 'default_tax_rate', 0),
        'company_tax_map_json': json.dumps(company_tax_map) if request.user.is_superuser else '{}',
        'subgroups_json': json.dumps(subgroups_list),
        'stock_date_value': request.POST.get('stock_date', '').strip() or (stock.date_added.strftime('%Y-%m-%d') if stock.date_added else now().date().strftime('%Y-%m-%d')),
    })


@login_required
def stock_delete(request, id):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role.name == 'COMPANY_ADMIN')):
        messages.error(request, "You do not have permission to access Stock Management.")
        return redirect('dashboard')

    if request.user.is_superuser:
        stock = get_object_or_404(Stock, id=id, is_deleted=False)
    else:
        company = request.user.profile.company
        stock = get_object_or_404(Stock, id=id, company=company, is_deleted=False)

    stock.is_deleted = True
    stock.save()
    messages.success(request, "Stock item deleted successfully")
    return redirect('stock_list')


@login_required
def stock_delete_all(request):
    if not (request.user.is_superuser or (hasattr(request.user, 'profile') and request.user.profile.role.name == 'SUPER_ADMIN')):
        messages.error(request, "Permission denied. Only Super Admin can delete all stock items.")
        return redirect('stock_list')

    if request.method == 'POST':
        count = Stock.objects.filter(is_deleted=False).update(is_deleted=True)
        messages.success(request, f"Successfully deleted {count} stock item(s).")
    return redirect('stock_list')


@login_required
def staff_leave_list(request):
    from .models import StaffLeave
    from django.core.paginator import Paginator
    
    search = request.GET.get('search', '')
    
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')
        
    leaves = StaffLeave.objects.filter(is_deleted=False, staff__company=company).order_by('-start_date')
    
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        leaves = leaves.filter(staff__branch=request.user.managed_branch)
    
    if search:
        leaves = leaves.filter(staff__name__icontains=search)
        
    paginator = Paginator(leaves, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    
    return render(request, 'staff/leave_list.html', {
        'page_obj': page_obj,
        'search': search,
        'title': 'Staff Leaves',
    })


@login_required
def staff_leave_create(request):
    from .forms import StaffLeaveForm
    from .models import StaffLeave
    
    form = StaffLeaveForm(request.POST or None, request=request)
    if request.method == 'POST':
        if form.is_valid():
            leave = form.save(commit=False)
            leave.auto_id = get_auto_id(StaffLeave)
            leave.creator = request.user
            leave.save()
            messages.success(request, "Staff leave recorded successfully")
            return redirect('staff_leave_list')
        else:
            messages.error(request, "Please correct the errors below.")
            
    return render(request, 'staff/leave_create.html', {
        'form': form,
        'title': 'Record Staff Leave',
    })


@login_required
def staff_leave_edit(request, id):
    from .forms import StaffLeaveForm
    from .models import StaffLeave
    
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')
        
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        leave = get_object_or_404(StaffLeave, id=id, staff__company=company, staff__branch=request.user.managed_branch, is_deleted=False)
    else:
        leave = get_object_or_404(StaffLeave, id=id, staff__company=company, is_deleted=False)
        
    form = StaffLeaveForm(request.POST or None, instance=leave, request=request)
    if request.method == 'POST':
        if form.is_valid():
            l = form.save(commit=False)
            l.updater = request.user
            l.save()
            messages.success(request, "Staff leave updated successfully")
            return redirect('staff_leave_list')
        else:
            messages.error(request, "Please correct the errors below.")
            
    return render(request, 'staff/leave_create.html', {
        'form': form,
        'title': 'Edit Staff Leave',
        'is_edit': True,
    })


@login_required
def staff_leave_delete(request, id):
    from .models import StaffLeave
    
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')
        
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        leave = get_object_or_404(StaffLeave, id=id, staff__company=company, staff__branch=request.user.managed_branch, is_deleted=False)
    else:
        leave = get_object_or_404(StaffLeave, id=id, staff__company=company, is_deleted=False)
        
    leave.is_deleted = True
    leave.save()
    messages.success(request, "Staff leave deleted successfully")
    return redirect('staff_leave_list')


@login_required
def purchase_request_list(request):
    from .models import PurchaseRequest
    from django.core.paginator import Paginator
    
    search = request.GET.get('search', '')
    
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')
        
    purchases = PurchaseRequest.objects.filter(is_deleted=False, company=company).order_by('-date')
    
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        purchases = purchases.filter(branch=request.user.managed_branch)
    
    if search:
        purchases = purchases.filter(material__item_name__icontains=search)
        
    paginator = Paginator(purchases, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    
    return render(request, 'purchase_request/list.html', {
        'page_obj': page_obj,
        'search': search,
        'title': 'Purchase Requests',
    })


@login_required
def purchase_request_create(request):
    from .forms import PurchaseRequestForm
    from .models import PurchaseRequest
    
    form = PurchaseRequestForm(request.POST or None, request=request)
    if request.method == 'POST':
        if form.is_valid():
            purchase = form.save(commit=False)
            purchase.auto_id = get_auto_id(PurchaseRequest)
            purchase.company = request.user.profile.company
            if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
                purchase.branch = request.user.managed_branch
            purchase.requested_by = request.user
            purchase.creator = request.user
            purchase.save()
            messages.success(request, "Purchase request submitted successfully")
            return redirect('purchase_request_list')
        else:
            messages.error(request, "Please correct the errors below.")
            
    return render(request, 'purchase_request/create.html', {
        'form': form,
        'title': 'Submit Purchase Request',
    })


@login_required
def purchase_request_edit(request, id):
    from .forms import PurchaseRequestForm
    from .models import PurchaseRequest
    
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')
        
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        purchase = get_object_or_404(PurchaseRequest, id=id, company=company, branch=request.user.managed_branch, is_deleted=False)
    else:
        purchase = get_object_or_404(PurchaseRequest, id=id, company=company, is_deleted=False)
        
    form = PurchaseRequestForm(request.POST or None, instance=purchase, request=request)
    if request.method == 'POST':
        if form.is_valid():
            p = form.save(commit=False)
            p.updater = request.user
            p.save()
            messages.success(request, "Purchase request updated successfully")
            return redirect('purchase_request_list')
        else:
            messages.error(request, "Please correct the errors below.")
            
    return render(request, 'purchase_request/create.html', {
        'form': form,
        'title': 'Edit Purchase Request',
        'is_edit': True,
    })


@login_required
def purchase_request_delete(request, id):
    from .models import PurchaseRequest
    
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')
        
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        purchase = get_object_or_404(PurchaseRequest, id=id, company=company, branch=request.user.managed_branch, is_deleted=False)
    else:
        purchase = get_object_or_404(PurchaseRequest, id=id, company=company, is_deleted=False)
        
    purchase.is_deleted = True
    purchase.save()
    messages.success(request, "Purchase request deleted successfully")
    return redirect('purchase_request_list')


@login_required
def purchase_request_approve(request, id):
    from .models import PurchaseRequest
    
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')
        
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        purchase = get_object_or_404(PurchaseRequest, id=id, company=company, branch=request.user.managed_branch, is_deleted=False)
    else:
        purchase = get_object_or_404(PurchaseRequest, id=id, company=company, is_deleted=False)
        
    purchase.status = 'APPROVED'
    purchase.save()
    messages.success(request, "Purchase request approved successfully.")
    return redirect('purchase_request_list')


@login_required
def purchase_request_reject(request, id):
    from .models import PurchaseRequest
    
    try:
        company = request.user.profile.company
    except AttributeError:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')
        
    if request.user.profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        purchase = get_object_or_404(PurchaseRequest, id=id, company=company, branch=request.user.managed_branch, is_deleted=False)
    else:
        purchase = get_object_or_404(PurchaseRequest, id=id, company=company, is_deleted=False)
        
    purchase.status = 'REJECTED'
    purchase.save()
    messages.success(request, "Purchase request rejected successfully.")
    return redirect('purchase_request_list')


@login_required
def firebase_settings(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    try:
        setting = FirebaseSetting.objects.get(company=company)
    except FirebaseSetting.DoesNotExist:
        setting = FirebaseSetting(company=company)

    if request.method == 'POST':
        form = FirebaseSettingForm(request.POST, instance=setting)
        if form.is_valid():
            inst = form.save(commit=False)
            if not inst.auto_id:
                inst.auto_id = get_auto_id(FirebaseSetting)
            if not inst.creator:
                inst.creator = request.user
            inst.updater = request.user
            inst.save()
            messages.success(request, "Firebase settings updated successfully.")
            return redirect('firebase_settings')
    else:
        form = FirebaseSettingForm(instance=setting)

    return render(request, 'settings/firebase_settings.html', {
        'form': form,
        'title': 'Firebase Settings',
    })


@login_required
def bulk_sms_settings(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    try:
        setting = BulkSmsSetting.objects.get(company=company)
    except BulkSmsSetting.DoesNotExist:
        setting = BulkSmsSetting(company=company)

    if request.method == 'POST':
        form = BulkSmsSettingForm(request.POST, instance=setting)
        if form.is_valid():
            inst = form.save(commit=False)
            if not inst.auto_id:
                inst.auto_id = get_auto_id(BulkSmsSetting)
            if not inst.creator:
                inst.creator = request.user
            inst.updater = request.user
            inst.save()
            messages.success(request, "Bulk SMS settings updated successfully.")
            return redirect('bulk_sms_settings')
    else:
        form = BulkSmsSettingForm(instance=setting)

    return render(request, 'settings/bulk_sms_settings.html', {
        'form': form,
        'title': 'Bulk SMS Settings',
    })


@login_required
def gmail_credentials(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    try:
        setting = GmailCredential.objects.get(company=company)
    except GmailCredential.DoesNotExist:
        setting = GmailCredential(company=company)

    if request.method == 'POST':
        form = GmailCredentialForm(request.POST, instance=setting)
        if form.is_valid():
            inst = form.save(commit=False)
            if not inst.auto_id:
                inst.auto_id = get_auto_id(GmailCredential)
            if not inst.creator:
                inst.creator = request.user
            inst.updater = request.user
            inst.save()
            messages.success(request, "Gmail credentials updated successfully.")
            return redirect('gmail_credentials')
    else:
        form = GmailCredentialForm(instance=setting)

    return render(request, 'settings/gmail_credentials.html', {
        'form': form,
        'title': 'Gmail Credentials',
    })


@login_required
def whatsapp_type_list(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    search = request.GET.get('search', '')
    queryset = WhatsAppType.objects.filter(company=company, is_deleted=False)
    if search:
        queryset = queryset.filter(name__icontains=search)
    queryset = queryset.order_by('name')

    return render(request, 'settings/whatsapp_type_list.html', {
        'whatsapp_types': queryset,
        'search': search,
        'title': 'WhatsApp Message Types',
    })


@login_required
def whatsapp_type_create(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    if request.method == 'POST':
        form = WhatsAppTypeForm(request.POST, request=request)
        if form.is_valid():
            inst = form.save(commit=False)
            inst.company = company
            inst.auto_id = get_auto_id(WhatsAppType)
            inst.creator = request.user
            inst.updater = request.user
            inst.save()
            messages.success(request, "WhatsApp message type created successfully.")
            return redirect('whatsapp_type_list')
    else:
        form = WhatsAppTypeForm(request=request)

    return render(request, 'settings/whatsapp_type_create.html', {
        'form': form,
        'title': 'Create WhatsApp Message Type',
        'is_edit': False,
    })


@login_required
def whatsapp_type_edit(request, id):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')
    inst = get_object_or_404(WhatsAppType, id=id, company=company, is_deleted=False)

    if request.method == 'POST':
        form = WhatsAppTypeForm(request.POST, instance=inst, request=request)
        if form.is_valid():
            type_inst = form.save(commit=False)
            type_inst.updater = request.user
            type_inst.save()
            messages.success(request, "WhatsApp message type updated successfully.")
            return redirect('whatsapp_type_list')
    else:
        form = WhatsAppTypeForm(instance=inst, request=request)

    return render(request, 'settings/whatsapp_type_create.html', {
        'form': form,
        'title': 'Edit WhatsApp Message Type',
        'is_edit': True,
    })


@login_required
def whatsapp_type_delete(request, id):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')
    inst = get_object_or_404(WhatsAppType, id=id, company=company)
    inst.is_deleted = True
    inst.save()
    messages.success(request, "WhatsApp message type deleted successfully.")
    return redirect('whatsapp_type_list')


@login_required
def whatsapp_compose(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    from .models import Client, Customer, CustomerVehicle
    from booking_management.api_views import send_whatsapp_simple

    # Get WhatsApp settings for this company
    try:
        wa_setting = WhatsAppSetting.objects.get(company=company)
    except WhatsAppSetting.DoesNotExist:
        wa_setting = None

    # Get booking WhatsApp number from settings (for {{4}})
    booking_wa_number = ''
    if wa_setting and wa_setting.whatsapp_number:
        booking_wa_number = wa_setting.whatsapp_number
    elif wa_setting and wa_setting.sender_id:
        booking_wa_number = wa_setting.sender_id

    def _fill_template(template_text, name='', service='', vehicle_no='', wa_number='', branch=''):
        """Replace {{1}}–{{5}} placeholders with actual values."""
        result = template_text
        result = result.replace('{{1}}', name)
        result = result.replace('{{2}}', service)
        result = result.replace('{{3}}', vehicle_no)
        result = result.replace('{{4}}', wa_number)
        result = result.replace('{{5}}', branch)
        return result

    if request.method == 'POST':
        form = WhatsAppComposeForm(request.POST, request.FILES, request=request)
        if form.is_valid():
            recipient_type = request.POST.get('recipient_type', 'all_clients')
            whatsapp_type  = form.cleaned_data.get('whatsapp_type')
            message_template = form.cleaned_data.get('message')
            attachment = request.FILES.get('attachment')

            # User-provided variable values
            var_2 = request.POST.get('var_2', '').strip()  # Free service name
            var_4 = request.POST.get('var_4', booking_wa_number).strip()  # Booking WA number

            sent_count = 0

            # ── Send to Clients (no vehicle data) ──────────────────────────
            if recipient_type in ('all_clients', 'specific_clients'):
                if recipient_type == 'specific_clients':
                    selected_ids = request.POST.getlist('selected_clients')
                    client_qs = Client.objects.filter(id__in=selected_ids, is_deleted=False)
                else:
                    client_qs = Client.objects.filter(is_deleted=False)

                if not client_qs.exists():
                    messages.warning(request, "No client recipients found.")
                else:
                    for r in client_qs:
                        phone_number = (r.phone or '').strip()
                        if not phone_number:
                            continue
                        # Fill template (no vehicle/branch for clients)
                        final_msg = _fill_template(
                            message_template,
                            name=r.company_name or r.owner_name or '',
                            service=var_2,
                            vehicle_no='',
                            wa_number=var_4,
                            branch=''
                        )
                        # Save log
                        WhatsAppMessage.objects.create(
                            company=company,
                            whatsapp_type=whatsapp_type,
                            recipient_number=phone_number,
                            message=final_msg,
                            attachment=attachment,
                            status='Sent',
                            auto_id=get_auto_id(WhatsAppMessage),
                            creator=request.user,
                            updater=request.user
                        )
                        # Actually send
                        try:
                            send_whatsapp_simple(phone_number, final_msg, setting=wa_setting)
                        except Exception:
                            pass
                        sent_count += 1

            # ── Send to Customers (with vehicle data) ──────────────────────
            elif recipient_type in ('all_customers', 'specific_customers'):
                if recipient_type == 'specific_customers':
                    selected_ids = request.POST.getlist('selected_customers')
                    customer_qs = Customer.objects.filter(
                        id__in=selected_ids, company=company, is_deleted=False
                    ).prefetch_related('vehicles', 'branch')
                else:
                    customer_qs = Customer.objects.filter(
                        company=company, is_deleted=False
                    ).prefetch_related('vehicles', 'branch')

                if not customer_qs.exists():
                    messages.warning(request, "No customer recipients found.")
                else:
                    for cust in customer_qs:
                        # Use WhatsApp number if available, else phone
                        phone_number = (cust.whatsapp_number or cust.phone or '').strip()
                        if not phone_number:
                            continue

                        # Get first vehicle number
                        first_vehicle = cust.vehicles.first()
                        vehicle_no = first_vehicle.vehicle_number if first_vehicle else ''

                        branch_name = ''
                        if hasattr(cust, 'branch') and cust.branch:
                            branch_name = cust.branch.name

                        # Fill template per customer
                        final_msg = _fill_template(
                            message_template,
                            name=cust.name,
                            service=var_2,
                            vehicle_no=vehicle_no,
                            wa_number=var_4,
                            branch=branch_name
                        )
                        # Save log
                        WhatsAppMessage.objects.create(
                            company=company,
                            whatsapp_type=whatsapp_type,
                            recipient_number=phone_number,
                            message=final_msg,
                            attachment=attachment,
                            status='Sent',
                            auto_id=get_auto_id(WhatsAppMessage),
                            creator=request.user,
                            updater=request.user
                        )
                        # Actually send
                        try:
                            send_whatsapp_simple(phone_number, final_msg, setting=wa_setting)
                        except Exception:
                            pass
                        sent_count += 1

            if sent_count > 0:
                messages.success(request, f"✅ WhatsApp message sent to {sent_count} recipient(s).")
            else:
                messages.warning(request, "No messages were sent. Please check recipients.")
            return redirect('whatsapp_sent_report')
    else:
        form = WhatsAppComposeForm(request=request)

    templates = WhatsAppTemplate.objects.filter(company=company, is_deleted=False)
    clients   = Client.objects.filter(is_deleted=False).order_by('company_name')
    customers = Customer.objects.filter(company=company, is_deleted=False).prefetch_related('vehicles').order_by('name')

    return render(request, 'settings/whatsapp_compose.html', {
        'form': form,
        'templates': templates,
        'clients': clients,
        'customers': customers,
        'booking_wa_number': booking_wa_number,
        'title': 'Compose WhatsApp Message',
    })


@login_required
def whatsapp_sent_report(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    search = request.GET.get('search', '')
    queryset = WhatsAppMessage.objects.filter(company=company, is_deleted=False)
    if search:
        queryset = queryset.filter(recipient_number__icontains=search) | queryset.filter(message__icontains=search)
    queryset = queryset.order_by('-date_added')

    return render(request, 'settings/whatsapp_sent_report.html', {
        'messages_list': queryset,
        'search': search,
        'title': 'WhatsApp Sent Report',
    })


# =============================================================================
# Extras Master Web Views
# =============================================================================
@login_required
def extras_list(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    search = request.GET.get('search', '').strip()
    extras = Extra.objects.filter(
        Q(company=company) | Q(company__isnull=True),
        is_deleted=False
    ).select_related('service_type')

    if search:
        extras = extras.filter(name__icontains=search)

    extras = extras.order_by('name')

    return render(request, 'extras/list.html', {
        'extras': extras,
        'search': search,
        'title': 'Extras Master'
    })


@login_required
def extras_create(request):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    form = ExtraForm(request.POST or None)
    if request.method == 'POST':
        if form.is_valid():
            extra = form.save(commit=False)
            extra.company = company
            extra.auto_id = get_auto_id(Extra)
            extra.creator = request.user
            extra.save()
            messages.success(request, "Extra item created successfully.")
            return redirect('extras_list')

    return render(request, 'extras/create.html', {
        'form': form,
        'title': 'Add Extra Item'
    })


@login_required
def extras_edit(request, id):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    extra = get_object_or_404(Extra, id=id, is_deleted=False)
    if extra.company and extra.company != company and not request.user.is_superuser:
        messages.error(request, "Permission denied.")
        return redirect('extras_list')

    form = ExtraForm(request.POST or None, instance=extra)
    if request.method == 'POST':
        if form.is_valid():
            inst = form.save(commit=False)
            inst.updater = request.user
            inst.save()
            messages.success(request, "Extra item updated successfully.")
            return redirect('extras_list')

    return render(request, 'extras/create.html', {
        'form': form,
        'extra': extra,
        'title': 'Edit Extra Item'
    })


@login_required
def extras_delete(request, id):
    company, err = get_company_for_admin_view(request)
    if err:
        messages.error(request, err)
        return redirect('dashboard')

    extra = get_object_or_404(Extra, id=id, is_deleted=False)
    if extra.company and extra.company != company and not request.user.is_superuser:
        messages.error(request, "Permission denied.")
        return redirect('extras_list')

    extra.is_deleted = True
    extra.save()
    messages.success(request, "Extra item deleted successfully.")
    return redirect('extras_list')


@login_required
def stock_consumption_report(request):
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')
    item_type = request.GET.get('item_type', 'all')
    search = request.GET.get('search', '')

    from finance_management.models import InvoiceItem
    queryset = InvoiceItem.objects.filter(is_deleted=False, invoice__is_deleted=False).select_related(
        'invoice', 'invoice__branch', 'invoice__branch__company', 'stock_item', 'stock_item__group'
    ).order_by('-invoice__date', '-id')

    if not request.user.is_superuser:
        company = getattr(getattr(request.user, 'profile', None), 'company', None)
        if company:
            queryset = queryset.filter(invoice__branch__company=company)

    if start_date:
        queryset = queryset.filter(invoice__date__gte=start_date)
    if end_date:
        queryset = queryset.filter(invoice__date__lte=end_date)

    if item_type == 'trading':
        queryset = queryset.filter(stock_item__is_trading=True, stock_item__is_operational=False)
    elif item_type == 'operational':
        queryset = queryset.filter(stock_item__is_operational=True)

    if search:
        queryset = queryset.filter(
            Q(item_name__icontains=search) | Q(stock_item__item_name__icontains=search) | Q(invoice__invoice_number__icontains=search)
        )

    rows = []
    total_items_consumed = 0
    operational_qty = 0
    trading_qty = 0

    for item in queryset:
        stk = item.stock_item
        is_op = item.is_operational or (stk.is_operational if stk else False)
        usage_type = 'OPERATIONAL' if is_op else 'TRADING'

        qty = float(item.qty or 0)
        total_items_consumed += 1
        if is_op:
            operational_qty += qty
        else:
            trading_qty += qty

        unit_str = 'Pcs'
        if stk and hasattr(stk, 'unit') and stk.unit:
            unit_str = stk.unit.name if hasattr(stk.unit, 'name') else str(stk.unit)

        rate_val = float(item.rate or 0)
        tot_val = float(item.net_taxable_amount or (qty * rate_val))

        rows.append({
            'id': item.id,
            'date': item.invoice.date.strftime('%Y-%m-%d') if item.invoice and item.invoice.date else '',
            'invoice_number': item.invoice.invoice_number if item.invoice else '',
            'stock_item_name': stk.item_name if stk else item.service_name,
            'category': stk.group.name if (stk and stk.group) else 'General',
            'usage_type': usage_type,
            'qty': qty,
            'unit': unit_str,
            'unit_price': rate_val,
            'total_amount': tot_val,
        })

    is_json = request.GET.get('format') == 'json' or 'application/json' in request.headers.get('Accept', '')
    if is_json:
        return JsonResponse({
            'status': 'success',
            'total_items_consumed': total_items_consumed,
            'operational_qty': operational_qty,
            'trading_qty': trading_qty,
            'rows': rows,
        })

    paginator = Paginator(rows, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    return render(request, 'stock/consumption_report.html', {
        'page_obj': page_obj,
        'start_date': start_date,
        'end_date': end_date,
        'item_type': item_type,
        'search': search,
        'total_items_consumed': total_items_consumed,
        'operational_qty': operational_qty,
        'trading_qty': trading_qty,
        'title': 'Stock Consumption Report',
    })





# ─────────────────────────────────────────────────────────────────────────────
# Designation & Permission Management (Master -> Designations)
# ─────────────────────────────────────────────────────────────────────────────

def _parse_permissions_from_post(post_data):
    from client_management.permissions import PERMISSION_MENU_SCHEMA, normalize_reports_permissions
    perms = {}
    for menu in PERMISSION_MENU_SCHEMA:
        m_key = menu['key']
        perms[m_key] = {}
        for act in menu['actions']:
            a_key = act['key']
            perms[m_key][a_key] = (post_data.get(f'perm_{m_key}_{a_key}') == 'on')
    if 'reports' in perms:
        perms['reports'] = normalize_reports_permissions(perms['reports'])
    return perms


def _build_schema_with_values(perms_dict):
    from client_management.permissions import PERMISSION_MENU_SCHEMA, normalize_reports_permissions
    schema = []
    raw = perms_dict or {}
    for menu in PERMISSION_MENU_SCHEMA:
        m_key = menu['key']
        if m_key == 'reports':
            m_raw = normalize_reports_permissions(raw.get('reports'))
        else:
            m_raw = raw.get(m_key, {}) if isinstance(raw.get(m_key), dict) else {}
        actions_with_state = []
        all_checked = True
        for act in menu['actions']:
            checked = bool(m_raw.get(act['key'], False))
            if not checked:
                all_checked = False
            actions_with_state.append({
                'key': act['key'],
                'label': act['label'],
                'checked': checked,
            })
        schema.append({
            'key': m_key,
            'label': menu['label'],
            'icon': menu['icon'],
            'all_checked': (bool(m_raw.get('view_all')) if m_key == 'reports' else all_checked),
            'actions': actions_with_state,
        })
    return schema


@login_required
def designation_list(request):
    from client_management.models import Designation
    from django.db.models import Q, Count

    search = request.GET.get('search', '').strip()
    role_name = request.user.profile.role.name if (hasattr(request.user, 'profile') and request.user.profile.role) else ''
    company = getattr(request.user.profile, 'company', None) if hasattr(request.user, 'profile') else None

    if role_name == 'SUPER_ADMIN':
        qs = Designation.objects.filter(is_deleted=False, company__isnull=True)
    elif company:
        qs = Designation.objects.filter(
            Q(company=company) | Q(company__isnull=True),
            is_deleted=False,
        )
    else:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    if search:
        qs = qs.filter(name__icontains=search)

    qs = qs.annotate(staff_count=Count('staffs', filter=Q(staffs__is_deleted=False))).order_by('name', 'auto_id')

    paginator = Paginator(qs, 15)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'designation/list.html', {
        'page_obj': page_obj,
        'search': search,
        'title': 'Designations & Permissions',
    })


@login_required
def designation_create(request):
    from client_management.models import Designation
    from client_management.permissions import get_empty_permissions

    role_name = request.user.profile.role.name if (hasattr(request.user, 'profile') and request.user.profile.role) else ''
    company = getattr(request.user.profile, 'company', None) if hasattr(request.user, 'profile') else None
    if role_name != 'SUPER_ADMIN' and not company:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        is_active = request.POST.get('is_active') == 'on'
        if not name:
            messages.error(request, "Designation name is required.")
        else:
            perms = _parse_permissions_from_post(request.POST)
            Designation.objects.create(
                company=None if role_name == 'SUPER_ADMIN' else company,
                name=name,
                permissions=perms,
                is_active=is_active,
                auto_id=get_auto_id(Designation),
                creator=request.user,
            )
            messages.success(request, f"Designation '{name}' created successfully.")
            return redirect('designation_list')

    return render(request, 'designation/form.html', {
        'title': 'Create Designation',
        'schema': _build_schema_with_values(get_empty_permissions()),
        'is_edit': False,
    })


@login_required
def designation_edit(request, id):
    from client_management.models import Designation, Staff
    from django.db.models import Q

    role_name = request.user.profile.role.name if (hasattr(request.user, 'profile') and request.user.profile.role) else ''
    company = getattr(request.user.profile, 'company', None) if hasattr(request.user, 'profile') else None

    if role_name == 'SUPER_ADMIN':
        desig = get_object_or_404(Designation, id=id, is_deleted=False)
    elif company:
        desig = get_object_or_404(Designation, Q(company=company) | Q(company__isnull=True), id=id, is_deleted=False)
    else:
        messages.error(request, "You are not associated with any company.")
        return redirect('dashboard')

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        is_active = request.POST.get('is_active') == 'on'
        if not name:
            messages.error(request, "Designation name is required.")
        else:
            perms = _parse_permissions_from_post(request.POST)
            if role_name != 'SUPER_ADMIN' and desig.company is None:
                # Clone global designation as company-specific override so other companies aren't affected
                new_desig = Designation.objects.create(
                    company=company,
                    name=name,
                    code=desig.code,
                    permissions=perms,
                    is_active=is_active,
                    auto_id=get_auto_id(Designation),
                    creator=request.user,
                )
                Staff.objects.filter(company=company, designation_obj=desig, is_deleted=False).update(designation_obj=new_desig)
                messages.success(request, f"Designation '{name}' customized for your company.")
            else:
                desig.name = name
                desig.permissions = perms
                desig.is_active = is_active
                desig.updater = request.user
                desig.save()
                messages.success(request, f"Designation '{name}' updated successfully.")
            return redirect('designation_list')

    return render(request, 'designation/form.html', {
        'title': 'Edit Designation',
        'designation': desig,
        'schema': _build_schema_with_values(desig.permissions),
        'is_edit': True,
    })


@login_required
def designation_delete(request, id):
    from client_management.models import Designation
    role_name = request.user.profile.role.name if (hasattr(request.user, 'profile') and request.user.profile.role) else ''
    company = getattr(request.user.profile, 'company', None) if hasattr(request.user, 'profile') else None

    if role_name == 'SUPER_ADMIN':
        desig = get_object_or_404(Designation, id=id, is_deleted=False)
    else:
        desig = get_object_or_404(Designation, id=id, company=company, is_deleted=False)

    desig.is_deleted = True
    desig.updater = request.user
    desig.save()
    messages.success(request, f"Designation '{desig.name}' deleted successfully.")
    return redirect('designation_list')
