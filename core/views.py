from django.views.generic import TemplateView
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib import messages
from django.core.paginator import Paginator
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.views.decorators.csrf import csrf_protect
from django.contrib.auth.models import User
import datetime
from datetime import date,datetime,timedelta
from django.utils import timezone


from .models import *
from client_management.models import Subscription
from .forms import UserCreationAdminForm, UserProfileForm, RoleForm, UserEditForm, CustomPasswordChangeForm
from core.functions import get_auto_id

# Roles allowed to access this admin portal
ALLOWED_ROLES = ('SUPER_ADMIN', 'COMPANY_ADMIN', 'BRANCH_ADMIN')

@csrf_protect
def custom_login(request):
    if request.user.is_authenticated:
        return redirect('dashboard')

    error = None

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '').strip()

        user = authenticate(request, username=username, password=password)

        if user is not None:
            # Check if user has a profile with an allowed role
            try:
                role_name = user.profile.role.name
            except Exception:
                role_name = None

            if role_name in ALLOWED_ROLES:
                login(request, user)
                return redirect('dashboard')
            else:
                # Authenticated but not an allowed role — deny access
                error = "You do not have permission to access this portal."
        else:
            error = "Invalid username or password."

    return render(request, 'auth/login.html', {'error': error})
from client_management.models import Client, Branch, Staff, CustomerVehicle, Subscription, RenewalTransaction
from finance_management.models import Invoice, Receipt
from django.db.models import Sum, Count, Q, Max

class DashboardView(LoginRequiredMixin, TemplateView):
    template_name = 'dashboard.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user

        try:
            role_name = user.profile.role.name
        except Exception:
            role_name = None
            
        context['subscription_notification'] = None
        context['role_name'] = role_name

        if role_name == 'SUPER_ADMIN':
            today = timezone.now().date()
            three_days_ago = today - timedelta(days=3)

            all_clients = list(Client.objects.filter(is_deleted=False))
            total_companies = len(all_clients)

            last_app_map = {
                row['company_id']: row['m']
                for row in UserProfile.objects.filter(
                    company__isnull=False, last_app_open__isnull=False
                ).values('company_id').annotate(m=Max('last_app_open'))
            }
            last_inv_map = {
                row['branch__company_id']: row['m']
                for row in Invoice.objects.filter(
                    branch__company__isnull=False, is_deleted=False
                ).values('branch__company_id').annotate(m=Max('date'))
            }

            active_clients_count = 0
            inactive_clients_count = 0
            client_activity_list = []

            for client in all_clients:
                # 1. Last app open among all users in this company
                last_app = last_app_map.get(client.id)
                last_app_date = last_app.date() if last_app else None

                # 2. Last invoice created by any branch in this company
                last_inv_date = last_inv_map.get(client.id)

                # 3. Created date
                created_date = client.date_added.date() if hasattr(client, 'date_added') and client.date_added else None

                # Candidates for last activity
                candidates = [d for d in [last_app_date, last_inv_date, created_date] if d is not None]
                latest_activity = max(candidates) if candidates else None

                is_active_3d = False
                days_inactive = 999
                if latest_activity:
                    days_inactive = (today - latest_activity).days
                    is_active_3d = days_inactive <= 3

                if is_active_3d:
                    active_clients_count += 1
                else:
                    inactive_clients_count += 1

                client_activity_list.append({
                    'client': client,
                    'last_activity': latest_activity,
                    'days_inactive': days_inactive,
                    'is_active': is_active_3d,
                })

            # Sort activity list: inactive clients (no use for >3 days) first, then by days_inactive descending
            client_activity_list.sort(key=lambda x: (x['is_active'], -x['days_inactive']))

            total_branches = Branch.objects.filter(is_deleted=False).count()
            total_staff = Staff.objects.filter(is_deleted=False).count()
            total_users = User.objects.filter(is_active=True).count()
            total_vehicles = CustomerVehicle.objects.filter(is_deleted=False).count()

            # Financial & Invoicing metrics
            inv_agg = Invoice.objects.filter(is_deleted=False).aggregate(c=Count('id'), s=Sum('total'))
            total_invoices = inv_agg['c'] or 0
            total_revenue_sum = inv_agg['s'] or 0.0

            sub_qs = Subscription.objects.filter(is_deleted=False)
            sub_agg = sub_qs.aggregate(
                s=Sum('usage_fee'),
                active=Count('id', filter=Q(end_date__gte=today)),
                expiring=Count('id', filter=Q(end_date__gte=today, end_date__lte=today + timedelta(days=30))),
            )
            sub_revenue_sum = sub_agg['s'] or 0.0
            active_subs_count = sub_agg['active'] or 0
            expiring_subs_count = sub_agg['expiring'] or 0

            context['stats'] = [
                {'label': 'Active Clients (<= 3 Days)', 'value': active_clients_count, 'icon': 'ph-fill ph-check-circle', 'color': '#10b981', 'subtext': 'Used in last 3 days'},
                {'label': 'Inactive Clients (> 3 Days)', 'value': inactive_clients_count, 'icon': 'ph-fill ph-warning-circle', 'color': '#ef4444', 'subtext': 'No activity for 3+ days'},
                {'label': 'Total Companies', 'value': total_companies, 'icon': 'ph-fill ph-buildings', 'color': '#3b82f6', 'subtext': 'All onboarded clients'},
                {'label': 'Total Branches', 'value': total_branches, 'icon': 'ph-fill ph-git-branch', 'color': '#6366f1', 'subtext': 'Across all companies'},
                {'label': 'Subscription Revenue', 'value': f"₹{sub_revenue_sum:,.2f}", 'icon': 'ph-fill ph-currency-circle-dollar', 'color': '#059669', 'subtext': 'Total usage fees'},
                {'label': 'System Invoices', 'value': total_invoices, 'icon': 'ph-fill ph-receipt', 'color': '#8b5cf6', 'subtext': f"₹{total_revenue_sum:,.2f} Total"},
                {'label': 'Vehicles Registered', 'value': total_vehicles, 'icon': 'ph-fill ph-car', 'color': '#f59e0b', 'subtext': 'Serviced in platform'},
                {'label': 'Active Subscriptions', 'value': active_subs_count, 'icon': 'ph-fill ph-sketch-logo', 'color': '#0284c7', 'subtext': f"{expiring_subs_count} due in 30 days"},
            ]

            context['active_clients_count'] = active_clients_count
            context['inactive_clients_count'] = inactive_clients_count
            context['client_activity_list'] = client_activity_list

            # Recent Companies List
            context['recent_companies'] = Client.objects.filter(is_deleted=False).order_by('-date_added')[:6]

            # Expiring Subscriptions List (latest subscription per company only)
            context['expiring_subscriptions'] = Subscription.objects.filter(
                id__in=Subscription.latest_ids_per_company(),
                is_deleted=False,
                end_date__gte=today,
                end_date__lte=today + timedelta(days=30)
            ).select_related('company').order_by('end_date')[:6]

            # Recent Invoices List
            context['recent_invoices'] = Invoice.objects.filter(
                is_deleted=False
            ).select_related('branch', 'branch__company', 'customer').order_by('-date_added')[:6]

        elif role_name == 'COMPANY_ADMIN':
            company = user.profile.company
            if company:
                context['stats'] = [
                    {'label': 'Total Branches', 'value': Branch.objects.filter(company=company, is_deleted=False).count(), 'icon': 'ph-fill ph-git-branch', 'color': '#3b82f6'},
                    {'label': 'Total Staff', 'value': Staff.objects.filter(company=company, is_deleted=False).count(), 'icon': 'ph-fill ph-users', 'color': '#10b981'},
                    {'label': 'Active Branches', 'value': Branch.objects.filter(company=company, is_deleted=False).count(), 'icon': 'ph-fill ph-buildings', 'color': '#f59e0b'},
                ]
                
            # SUBSCRIPTION CHECK
            subscription = Subscription.objects.filter(
                    company=company,
                    is_deleted=False,
                ).order_by('-end_date', '-date_added', '-auto_id').first()

            if subscription:

                today = timezone.now().date()
                days_left = (subscription.end_date - today).days

                if days_left < 0:
                    context['subscription_notification'] = {
                            'type': 'danger',
                            'message': 'Your subscription has expired.'
                        }

                elif days_left == 0:
                    context['subscription_notification'] = {
                            'type': 'danger',
                            'message': 'Your subscription expires today.'
                        }

                elif days_left == 1:
                    context['subscription_notification'] = {
                            'type': 'warning',
                            'message': 'Your subscription will expire tomorrow.'
                        }

                elif days_left <= 7:
                    context['subscription_notification'] = {
                            'type': 'warning',
                            'message': f'Your subscription will expire in {days_left} days.'
                        }

            else:
                context['stats'] = []
            

        elif role_name == 'BRANCH_ADMIN':
            try:
                branch = user.managed_branch
                company = branch.company if branch else None
            except Exception:
                branch = None
                company = None

            if branch:
                context['stats'] = [
                    {'label': 'Branch Staff', 'value': Staff.objects.filter(branch=branch, is_deleted=False).count(), 'icon': 'ph-fill ph-users', 'color': '#3b82f6'},
                    {'label': 'Branch', 'value': branch.name, 'icon': 'ph-fill ph-git-branch', 'color': '#10b981'},
                    {'label': 'Company', 'value': company.company_name if company else '-', 'icon': 'ph-fill ph-buildings', 'color': '#f59e0b'},
                ]
            else:
                context['stats'] = []

        if role_name in ('COMPANY_ADMIN', 'BRANCH_ADMIN'):
            from decimal import Decimal
            from master.models import ExpenseEntry, SupplierPayment

            cash_receipts = Receipt.objects.filter(
                is_deleted=False,
                payment_mode__iexact='cash',
                invoice__is_deleted=False,
            )
            cash_expenses = ExpenseEntry.objects.filter(
                is_deleted=False,
                payment_mode__iexact='CASH',
            ).exclude(
                expense__expense_head__name__iexact='Purchase'
            )
            cash_supplier_payments = SupplierPayment.objects.filter(
                is_deleted=False,
                payment_mode__iexact='CASH',
            )

            branch = getattr(user, 'managed_branch', None) if role_name == 'BRANCH_ADMIN' else None
            company = getattr(getattr(user, 'profile', None), 'company', None)
            if branch:
                cash_receipts = cash_receipts.filter(invoice__branch=branch)
                cash_expenses = cash_expenses.filter(branch=branch)
                cash_supplier_payments = cash_supplier_payments.filter(branch=branch)
            elif company:
                cash_receipts = cash_receipts.filter(invoice__branch__company=company)
                cash_expenses = cash_expenses.filter(company=company)
                cash_supplier_payments = cash_supplier_payments.filter(company=company)
            else:
                cash_receipts = cash_receipts.none()
                cash_expenses = cash_expenses.none()
                cash_supplier_payments = cash_supplier_payments.none()

            cash_sales_total = cash_receipts.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
            cash_expense_total = cash_expenses.aggregate(total=Sum('paid_amount'))['total'] or Decimal('0.00')
            cash_supplier_total = cash_supplier_payments.aggregate(total=Sum('amount_paid'))['total'] or Decimal('0.00')
            cash_in_hand = cash_sales_total - cash_expense_total - cash_supplier_total
            currency_symbol = getattr(
                getattr(company, 'country', None), 'currency_symbol', ''
            ) or '₹'

            context.setdefault('stats', []).append({
                'label': 'Cash in Hand',
                'value': f"{currency_symbol} {cash_in_hand:,.2f}",
                'icon': 'ph-fill ph-currency-circle-dollar',
                'color': '#0f766e',
                'subtext': '',
            })

        # App users who opened/used app today
        today_date = timezone.now().date()
        today_app_users = UserProfile.objects.filter(
            last_app_open__date=today_date
        ).select_related('user', 'role', 'company').order_by('-last_app_open')

        if role_name == 'COMPANY_ADMIN' and hasattr(user, 'profile') and user.profile and user.profile.company:
            today_app_users = today_app_users.filter(company=user.profile.company)
        elif role_name == 'BRANCH_ADMIN':
            try:
                branch = getattr(user, 'managed_branch', None)
                if branch and branch.company:
                    today_app_users = today_app_users.filter(company=branch.company)
            except Exception:
                pass

        context['today_app_users'] = today_app_users
        context['today_app_users_count'] = today_app_users.count()

        from client_management.wawy_report_service import get_user_whatsapp_setting
        wa_setting = get_user_whatsapp_setting(user) if role_name in ('COMPANY_ADMIN', 'BRANCH_ADMIN') else None
        context['has_whatsapp_setting'] = bool(wa_setting)
        context['wawy_username'] = wa_setting.username if wa_setting else ''

        return context


@login_required
def wawy_balance_api(request):
    """AJAX endpoint returning the logged-in company's Wawy WhatsApp credit balance."""
    from django.http import JsonResponse
    from client_management.wawy_report_service import get_wawy_balance_payload_for_user

    company_id = request.GET.get('company_id') or None
    force_refresh = request.GET.get('refresh', '').lower() in ('1', 'true', 'yes')
    return JsonResponse(
        get_wawy_balance_payload_for_user(
            request.user,
            company_id=company_id,
            force_refresh=force_refresh,
        )
    )



# ==========================================
# USER MANAGEMENT MODULE
# ==========================================

@login_required
def user_list(request):
    from django.db.models import Q

    search_query = request.GET.get('search', '').strip()
    users = (
        User.objects.exclude(profile__role__name='SUPER_ADMIN')
        .select_related(
            'profile',
            'profile__company',
            'profile__role',
            'managed_branch',
            'managed_branch__company',
            'staff_profile',
            'staff_profile__company',
        )
        .order_by('-id')
    )

    if search_query:
        users = users.filter(
            Q(username__icontains=search_query)
            | Q(email__icontains=search_query)
            | Q(first_name__icontains=search_query)
            | Q(last_name__icontains=search_query)
            | Q(profile__company__company_name__icontains=search_query)
            | Q(managed_branch__company__company_name__icontains=search_query)
            | Q(staff_profile__company__company_name__icontains=search_query)
        ).distinct()

    paginator = Paginator(users, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'page_obj': page_obj,
        'search': search_query,
        'title': 'System Users'
    }
    return render(request, 'user/list.html', context)

@login_required
def user_create(request):
    if request.method == 'POST':
        role_id = request.POST.get('role')
        role = Role.objects.filter(id=role_id).first()

        user_form = UserCreationAdminForm(request.POST, role=role)
        profile_form = UserProfileForm(request.POST)

        
        if user_form.is_valid() and profile_form.is_valid():
            user = user_form.save()

            profile = profile_form.save(commit=False)
            profile.user = user
            profile.auto_id = get_auto_id(UserProfile)
            profile.creator = request.user
            profile.raw_password = user_form.cleaned_data.get("password")
            profile.save()

            return redirect('user_list')
    else:
        user_form = UserCreationAdminForm()
        profile_form = UserProfileForm()

    return render(request, 'user/create.html', {
        'user_form': user_form,
        'profile_form': profile_form,
        'title': 'Add New User'
    })


@login_required
def user_edit(request, pk):
    user_obj = get_object_or_404(User, pk=pk)
    form = UserEditForm(request.POST or None, instance=user_obj)
    if request.method == 'POST':
        if form.is_valid():
            form.save()
            messages.success(request, f"User '{user_obj.username}' updated successfully.")
            return redirect('user_list')
    return render(request, 'user/edit.html', {
        'form': form,
        'title': f'Edit User — {user_obj.username}',
        'user_obj': user_obj,
    })


@login_required
def user_delete(request, pk):
    user_obj = get_object_or_404(User, pk=pk)
    if user_obj == request.user:
        messages.error(request, "You cannot delete your own account.")
        return redirect('user_list')
    username = user_obj.username
    user_obj.delete()
    messages.success(request, f"User '{username}' deleted successfully.")
    return redirect('user_list')

# ==========================================
# ROLE MANAGEMENT
# ==========================================

@login_required
def role_list(request):
    search_query = request.GET.get('search', '')
    roles = Role.objects.filter(is_deleted=False).order_by('-date_added')
    if search_query:
        roles = roles.filter(name__icontains=search_query)

    paginator = Paginator(roles, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    return render(request, 'user/role_list.html', {
        'page_obj': page_obj,
        'search': search_query,
        'title': 'System Roles'
    })

@login_required
def role_create(request):
    if request.method == 'POST':
        form = RoleForm(request.POST)
        if form.is_valid():
            role = form.save(commit=False)
            role.auto_id = get_auto_id(Role)
            role.creator = request.user
            role.save()
            messages.success(request, 'Role created successfully.')
            return redirect('role_list')
    else:
        form = RoleForm()
    
    return render(request, 'user/role_create.html', {
        'form': form,
        'title': 'Create Role'
    })

@login_required
def role_edit(request, pk):
    role = get_object_or_404(Role, pk=pk, is_deleted=False)
    if request.method == 'POST':
        form = RoleForm(request.POST, instance=role)
        if form.is_valid():
            role = form.save(commit=False)
            role.updater = request.user
            role.save()
            messages.success(request, 'Role updated successfully.')
            return redirect('role_list')
    else:
        form = RoleForm(instance=role)
    
    return render(request, 'user/role_create.html', {
        'form': form,
        'title': 'Edit Role',
        'is_edit': True
    })

@login_required
def role_delete(request, pk):
    role = get_object_or_404(Role, pk=pk, is_deleted=False)
    role.is_deleted = True
    role.save()
    messages.success(request, 'Role deleted successfully.')
    return redirect('role_list')


@login_required
def log_list(request):
    start_date = request.GET.get('start_date')
    end_date = request.GET.get('end_date')

    # Use today's date as the default if no date is provided
    if not start_date:
        start_date = date.today()
    else:
        start_date = datetime.strptime(start_date, '%Y-%m-%d').date()

    if not end_date:
        end_date = date.today()
    else:
        end_date = datetime.strptime(end_date, '%Y-%m-%d').date()
    logs = Processing_Log.objects.filter(created_date__date__range=(start_date, end_date)).order_by("-created_date")
    
    context = {
        'logs': logs,
    }
    
    return render(request, 'log_list.html', context)


@login_required
def change_password(request):
    """Allows any logged-in user (Company Admin, Branch Admin, Super Admin) to change their password."""
    if request.method == 'POST':
        form = CustomPasswordChangeForm(user=request.user, data=request.POST)
        if form.is_valid():
            user = form.save()
            # Update plaintext password in UserProfile if present
            new_pwd = form.cleaned_data.get('new_password1')
            if hasattr(user, 'profile') and user.profile and new_pwd:
                user.profile.raw_password = new_pwd
                user.profile.save(update_fields=['raw_password'])

            # Keep the user logged in after password change
            update_session_auth_hash(request, user)
            messages.success(request, 'Your password was successfully updated!')
            return redirect('change_password')
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = CustomPasswordChangeForm(user=request.user)

    return render(request, 'auth/change_password.html', {
        'form': form,
        'title': 'Change Password',
    })

