import json
from decimal import Decimal
from django.shortcuts import get_object_or_404
from django.db import models, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth import authenticate
from django.utils import timezone
from core.models import APIToken
from core.functions import get_auto_id
from .models import Customer, CustomerVehicle, Scheme, CustomerType, SchemeVoucher, Subscription, TodayQueueEntry, Branch
from service_management.models import Service, BranchService, ServiceVehicleTypePrice, BranchServiceCategory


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


def _resolve_branch_invoice_prefix(branch):
    company_branches = list(
        branch.company.branches.all()
        .order_by('date_added', 'auto_id')
        .values('id', 'invoice_prefix')
    )

    branch_ids = [item['id'] for item in company_branches]
    try:
        branch_index = branch_ids.index(branch.id)
    except ValueError:
        branch_index = len(branch_ids)

    used_prefixes = {
        (item['invoice_prefix'] or '').strip().upper()
        for item in company_branches
        if item['id'] != branch.id and (item['invoice_prefix'] or '').strip()
    }

    current_prefix = (branch.invoice_prefix or '').strip().upper()
    preferred_prefix = _index_to_invoice_prefix(branch_index)
    resolved_prefix = current_prefix

    if not resolved_prefix or resolved_prefix in used_prefixes:
        resolved_prefix = preferred_prefix
        next_index = branch_index
        while resolved_prefix in used_prefixes:
            next_index += 1
            resolved_prefix = _index_to_invoice_prefix(next_index)

    if resolved_prefix != current_prefix:
        branch.invoice_prefix = resolved_prefix
        branch.save(update_fields=['invoice_prefix'])

    return resolved_prefix


@csrf_exempt
def api_login(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
    
    try:
        data = json.loads(request.body)
        username = data.get('username')
        password = data.get('password')
        
        user = authenticate(username=username, password=password)
        if user is not None:
            if not hasattr(user, 'profile'):
                return JsonResponse({'success': False, 'message': 'User profile not found'}, status=403)
            
            role = user.profile.role.name if user.profile.role else None
            allowed_roles = ['COMPANY_ADMIN', 'BRANCH_ADMIN', 'BRANCH_MANAGER', 'MARKETING', 'CLERICAL', 'SERVICE', 'STAFF']
            has_staff_profile = hasattr(user, 'staff_profile') and user.staff_profile is not None
            if role not in allowed_roles and not has_staff_profile:
                return JsonResponse({'success': False, 'message': 'Unauthorized role'}, status=403)
                
            token_obj, created = APIToken.objects.get_or_create(user=user)
            
            company_name = user.profile.company.company_name if user.profile.company else ''
            branch_name = ''
            if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
                branch_name = user.managed_branch.name
            elif has_staff_profile and user.staff_profile.branch:
                branch_name = user.staff_profile.branch.name

            # Display name: staff name for staff, branch name for BRANCH_ADMIN, company name for COMPANY_ADMIN
            if has_staff_profile:
                display_name = user.staff_profile.name
            else:
                display_name = branch_name if role == 'BRANCH_ADMIN' else company_name

            company = user.profile.company
            if not company and hasattr(user, 'staff_profile') and user.staff_profile and user.staff_profile.branch:
                company = user.staff_profile.branch.company
            if not company and hasattr(user, 'managed_branch') and user.managed_branch:
                company = user.managed_branch.company

            currency_symbol = '₹'
            country_iso_code = 'IN'
            if company and company.country:
                c = company.country
                if c.currency_symbol:
                    currency_symbol = c.currency_symbol
                if c.phone_iso_code:
                    country_iso_code = c.phone_iso_code

            subscription_active = True
            subscription_days_left = 999
            subscription_end_date = None
            
            if company:
                subscription = Subscription.objects.filter(
                    company=company,
                    is_deleted=False
                ).order_by('-end_date').first()
                
                if subscription:
                    today = timezone.now().date()
                    subscription_days_left = (subscription.end_date - today).days
                    subscription_active = (subscription.start_date <= today <= subscription.end_date)
                    subscription_end_date = subscription.end_date.strftime('%Y-%m-%d')
                else:
                    subscription_active = False
                    subscription_days_left = -1

            branch_obj = user.managed_branch if (role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch) else None
            logo_field = (branch_obj.logo if (branch_obj and branch_obj.logo) else None) or (company.logo_color if company else None)
            seal_field = (branch_obj.seal if (branch_obj and getattr(branch_obj, 'seal', None)) else None) or (company.company_seal if company and getattr(company, 'company_seal', None) else None)
            company_logo = request.build_absolute_uri(logo_field.url) if logo_field else ''
            company_seal = request.build_absolute_uri(seal_field.url) if seal_field else ''

            # Check if Auto Insurance category is enabled for this company's branches
            has_insurance_module = False
            try:
                from service_management.models import ServiceType
                ins_type = ServiceType.objects.filter(
                    name__icontains='insurance', is_deleted=False
                ).first()
                if ins_type:
                    from service_management.models import BranchServiceCategory
                    from client_management.models import Branch
                    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
                        has_insurance_module = BranchServiceCategory.objects.filter(
                            branch=user.managed_branch,
                            service_type=ins_type,
                            is_enabled=True,
                            is_deleted=False
                        ).exists()
                    elif role == 'COMPANY_ADMIN' and company:
                        has_insurance_module = BranchServiceCategory.objects.filter(
                            branch__company=company,
                            service_type=ins_type,
                            is_enabled=True,
                            is_deleted=False
                        ).exists()
            except Exception:
                has_insurance_module = False

            from client_management.permissions import get_user_permissions
            perm_info = get_user_permissions(user)

            return JsonResponse({
                'success': True,
                'token': token_obj.token,
                'role': role,
                'company_name': company_name,
                'branch_name': branch_name,
                'display_name': display_name,
                'currency_symbol': currency_symbol,
                'country_iso_code': country_iso_code,
                'username': user.username,
                'subscription_active': subscription_active,
                'subscription_days_left': subscription_days_left,
                'subscription_end_date': subscription_end_date,
                'company_logo': company_logo,
                'company_seal': company_seal,
                'has_insurance_module': has_insurance_module,
                'is_full_access': perm_info['is_full_access'],
                'designation_name': perm_info['designation_name'],
                'permissions': perm_info['permissions'],
            })
        else:
            return JsonResponse({'success': False, 'message': 'Invalid username or password'}, status=401)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_get_my_permissions(request):
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    from client_management.permissions import get_user_permissions
    perm_info = get_user_permissions(user)
    return JsonResponse({
        'success': True,
        'is_full_access': perm_info['is_full_access'],
        'designation_name': perm_info['designation_name'],
        'permissions': perm_info['permissions'],
    })

def get_user_from_token(request):
    if hasattr(request, 'user') and request.user and request.user.is_authenticated:
        return request.user
    auth_header = request.headers.get('Authorization')
    if auth_header and auth_header.startswith('Bearer '):
        token = auth_header.split(' ')[1]
        try:
            token_obj = APIToken.objects.get(token=token)
            user = token_obj.user

            # Update last app activity timestamp on user profile
            try:
                if hasattr(user, 'profile') and user.profile:
                    now = timezone.now()
                    if not user.profile.last_app_open or (now - user.profile.last_app_open).total_seconds() > 60:
                        user.profile.last_app_open = now
                        user.profile.save(update_fields=['last_app_open'])
            except Exception:
                pass

            # Handle staff members
            if hasattr(user, 'staff_profile') and user.staff_profile:
                # Scope to their branch
                user.managed_branch = user.staff_profile.branch
                # In-memory role override to 'BRANCH_ADMIN' to reuse all branch scoping logic
                if hasattr(user, 'profile') and user.profile and user.profile.role:
                    user.profile.role.name = 'BRANCH_ADMIN'
            elif hasattr(user, 'profile') and user.profile and user.profile.role:
                # For non-staff BRANCH_ADMIN users logging in via the app,
                # set managed_branch from the database so all branch-scoped APIs work
                if user.profile.role.name == 'BRANCH_ADMIN':
                    from client_management.models import Branch
                    try:
                        b = getattr(user, 'managed_branch', None)
                        if not b:
                            b = Branch.objects.filter(branch_admin=user, is_deleted=False).first()
                            if b:
                                user.managed_branch = b
                    except Exception:
                        b = Branch.objects.filter(branch_admin=user, is_deleted=False).first()
                        if b:
                            user.managed_branch = b
            return user
        except APIToken.DoesNotExist:
            return None
    return None


@csrf_exempt
def api_ping_app_open(request):
    """Explicit endpoint for Flutter App startup / resume ping"""
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    
    now = timezone.now()
    if hasattr(user, 'profile') and user.profile:
        user.profile.last_app_open = now
        user.profile.save(update_fields=['last_app_open'])
    return JsonResponse({'success': True, 'last_app_open': now.isoformat()})




def api_dashboard_stats(request):
    """Returns key dashboard stats for the mobile home screen."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from django.utils import timezone
    from django.db.models import Sum, F, DecimalField, ExpressionWrapper
    from finance_management.models import Invoice
    from decimal import Decimal

    today = timezone.now().date()
    role = user.profile.role.name if user.profile.role else None

    # Optional branch filter (only respected for COMPANY_ADMIN)
    branch_id = request.GET.get('branch_id', '').strip()
    selected_branch = None
    if role == 'COMPANY_ADMIN' and branch_id and user.profile.company:
        from .models import Branch
        selected_branch = Branch.objects.filter(
            id=branch_id, company=user.profile.company, is_deleted=False
        ).first()

    # Base queryset scoped to user's branch/company
    all_invoices = Invoice.objects.filter(is_deleted=False)

    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        all_invoices = all_invoices.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN' and user.profile.company:
        if selected_branch:
            all_invoices = all_invoices.filter(branch=selected_branch)
        else:
            all_invoices = all_invoices.filter(branch__company=user.profile.company)

    today_invoices = all_invoices.filter(date=today)

    # Today stats
    from master.models import ExpenseEntry, SupplierPayment
    from finance_management.models import Receipt

    today_jobs   = today_invoices.count()
    today_revenue = today_invoices.aggregate(t=Sum('total'))['t'] or Decimal('0')

    today_receipts_qs = Receipt.objects.filter(
        invoice__in=all_invoices,
        invoice__is_deleted=False,
        is_deleted=False,
        created_at__date=today,
    )
    today_collected = today_receipts_qs.aggregate(c=Sum('amount'))['c'] or Decimal('0')
    collected_cash = today_receipts_qs.filter(payment_mode__iexact='cash').aggregate(c=Sum('amount'))['c'] or Decimal('0')
    collected_card = today_receipts_qs.filter(payment_mode__iexact='card').aggregate(c=Sum('amount'))['c'] or Decimal('0')
    collected_digital = today_receipts_qs.exclude(
        payment_mode__iexact='cash'
    ).exclude(
        payment_mode__iexact='card'
    ).aggregate(c=Sum('amount'))['c'] or Decimal('0')
    collected_today_bills = today_receipts_qs.filter(invoice__date=today).aggregate(c=Sum('amount'))['c'] or Decimal('0')
    collected_old_outstanding = today_receipts_qs.exclude(invoice__date=today).aggregate(c=Sum('amount'))['c'] or Decimal('0')

    # Today Net Profit (Revenue - Expense)
    today_expenses_qs = ExpenseEntry.objects.filter(expense_date=today, is_deleted=False)
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        today_expenses_qs = today_expenses_qs.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN' and user.profile.company:
        if selected_branch:
            today_expenses_qs = today_expenses_qs.filter(branch=selected_branch)
        else:
            today_expenses_qs = today_expenses_qs.filter(company=user.profile.company)
    
    today_expense = today_expenses_qs.aggregate(e=Sum('amount'))['e'] or Decimal('0')
    today_net_profit = today_revenue - today_expense

    cash_receipts_qs = Receipt.objects.filter(
        invoice__in=all_invoices,
        invoice__is_deleted=False,
        is_deleted=False,
        payment_mode__iexact='cash',
        created_at__date=today,
    )
    cash_expenses_qs = ExpenseEntry.objects.filter(
        expense_date=today,
        is_deleted=False,
        payment_mode__iexact='CASH',
    ).exclude(
        expense__expense_head__name__iexact='Purchase'
    )
    cash_supplier_payments_qs = SupplierPayment.objects.filter(
        payment_date=today,
        is_deleted=False,
        payment_mode__iexact='CASH',
    )
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        cash_receipts_qs = cash_receipts_qs.filter(invoice__branch=user.managed_branch)
        cash_expenses_qs = cash_expenses_qs.filter(branch=user.managed_branch)
        cash_supplier_payments_qs = cash_supplier_payments_qs.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN' and user.profile.company:
        if selected_branch:
            cash_receipts_qs = cash_receipts_qs.filter(invoice__branch=selected_branch)
            cash_expenses_qs = cash_expenses_qs.filter(branch=selected_branch)
            cash_supplier_payments_qs = cash_supplier_payments_qs.filter(branch=selected_branch)
        else:
            cash_receipts_qs = cash_receipts_qs.filter(invoice__branch__company=user.profile.company)
            cash_expenses_qs = cash_expenses_qs.filter(company=user.profile.company)
            cash_supplier_payments_qs = cash_supplier_payments_qs.filter(company=user.profile.company)
    elif role not in ('SUPER_ADMIN',):
        cash_receipts_qs = cash_receipts_qs.none()
        cash_expenses_qs = cash_expenses_qs.none()
        cash_supplier_payments_qs = cash_supplier_payments_qs.none()
    cash_sales_total = cash_receipts_qs.aggregate(total=Sum('amount'))['total'] or Decimal('0')
    cash_expense_total = cash_expenses_qs.aggregate(total=Sum('paid_amount'))['total'] or Decimal('0')
    cash_supplier_total = cash_supplier_payments_qs.aggregate(total=Sum('amount_paid'))['total'] or Decimal('0')
    cash_in_hand = cash_sales_total - cash_expense_total - cash_supplier_total

    # Total outstanding (all time)
    outstanding_qs = all_invoices.annotate(
        bal=ExpressionWrapper(F('total') - F('amount_collected'), output_field=DecimalField())
    ).filter(bal__gt=0)
    total_outstanding = outstanding_qs.aggregate(o=Sum('bal'))['o'] or Decimal('0')
    outstanding_count = outstanding_qs.count()

    # Total customers
    from client_management.models import Customer
    customers_qs = Customer.objects.filter(is_deleted=False)
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        customers_qs = customers_qs.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN' and user.profile.company:
        if selected_branch:
            customers_qs = customers_qs.filter(branch=selected_branch)
        else:
            customers_qs = customers_qs.filter(company=user.profile.company)

    # Recent 3 invoices today
    recent = []
    for inv in today_invoices.select_related('customer', 'vehicle').order_by('-id')[:3]:
        recent.append({
            'invoice_number': inv.invoice_number,
            'customer': inv.customer.name if inv.customer else '',
            'vehicle': inv.vehicle.vehicle_number if inv.vehicle else '',
            'total': str(inv.total),
            'collected': str(inv.amount_collected),
        })

    company = user.profile.company
    subscription_active = True
    subscription_days_left = 999
    subscription_end_date = None
    
    if company:
        subscription = Subscription.objects.filter(
            company=company,
            is_deleted=False
        ).order_by('-end_date').first()
        
        if subscription:
            subscription_days_left = (subscription.end_date - today).days
            subscription_active = (subscription.start_date <= today <= subscription.end_date)
            subscription_end_date = subscription.end_date.strftime('%Y-%m-%d')
        else:
            subscription_active = False
            subscription_days_left = -1

    active_clients_3d = 0
    inactive_clients_3d = 0
    if role == 'SUPER_ADMIN':
        from django.db.models import Max
        from .models import Client
        for c_item in Client.objects.filter(is_deleted=False):
            l_app = UserProfile.objects.filter(company=c_item, last_app_open__isnull=False).aggregate(m=Max('last_app_open'))['m']
            l_app_d = l_app.date() if l_app else None
            l_inv_d = Invoice.objects.filter(branch__company=c_item, is_deleted=False).aggregate(m=Max('date'))['m']
            c_date = c_item.date_added.date() if hasattr(c_item, 'date_added') and c_item.date_added else None
            c_cands = [d for d in [l_app_d, l_inv_d, c_date] if d is not None]
            l_act = max(c_cands) if c_cands else None
            if l_act and (today - l_act).days <= 3:
                active_clients_3d += 1
            else:
                inactive_clients_3d += 1

    from client_management.wawy_report_service import get_user_whatsapp_setting
    wa_setting = get_user_whatsapp_setting(user)

    return JsonResponse({
        'success': True,
        'today_jobs': today_jobs,
        'total_jobs': today_jobs,        # backward compat
        'today_revenue': str(today_revenue),
        'today_collected': str(today_collected),
        'collected_breakdown': {
            'cash': str(collected_cash),
            'digital_payments': str(collected_digital),
            'card': str(collected_card),
            'today_bills': str(collected_today_bills),
            'old_outstanding': str(collected_old_outstanding),
            'total': str(today_collected),
        },
        'today_expense': str(today_expense),
        'today_net_profit': str(today_net_profit),
        'cash_in_hand': str(cash_in_hand),
        'total_outstanding': str(total_outstanding),
        'outstanding_count': outstanding_count,
        'total_customers': customers_qs.count(),
        'recent_invoices': recent,
        'subscription_active': subscription_active,
        'subscription_days_left': subscription_days_left,
        'subscription_end_date': subscription_end_date,
        'active_clients_3d': active_clients_3d,
        'inactive_clients_3d': inactive_clients_3d,
        'has_whatsapp_setting': bool(wa_setting),
        'wawy_username': wa_setting.username if wa_setting else '',
    })


def api_dashboard_whatsapp_credit(request):
    """Mobile API: return live Wawy WhatsApp credit balance for the logged-in user's company."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from client_management.wawy_report_service import get_wawy_balance_payload_for_user
    force_refresh = request.GET.get('refresh', '').lower() in ('1', 'true', 'yes')
    return JsonResponse(get_wawy_balance_payload_for_user(user, force_refresh=force_refresh))


def _company_branch_from_request(user, branch_id):
    if not branch_id:
        return None
    company = user.profile.company
    if not company:
        return None
    from .models import Branch
    return Branch.objects.filter(
        id=branch_id,
        company=company,
        is_deleted=False,
    ).first()


def api_company_branches(request):
    """Mobile API: branches available to the logged-in company/branch user."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    role = user.profile.role.name if user.profile.role else None
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
        branches = [user.managed_branch]
    elif role == 'COMPANY_ADMIN' and user.profile.company:
        branches = user.profile.company.branches.filter(is_deleted=False).order_by('name')
    else:
        branches = []

    return JsonResponse({
        'success': True,
        'branches': [
            {
                'id': str(branch.id),
                'name': branch.name,
                'phone': branch.phone or '',
                'address': branch.address or '',
            }
            for branch in branches
        ],
    })

@csrf_exempt
def api_customer_search_list(request):
    """Partial phone/name/whatsapp search for suggestions in New Job screen."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized or invalid token'}, status=401)
        
    q = request.GET.get('q', '').strip()
    search_by = request.GET.get('search_by', '').strip().lower()
    min_len = 1 if (search_by == 'name' and request.GET.get('explicit') == '1') else 2
    if not q or len(q) < min_len:
        return JsonResponse({'success': True, 'customers': []})

    company = getattr(user.profile, 'company', None) if hasattr(user, 'profile') else None
    branch_id = request.GET.get('branch_id', '').strip()

    customers = Customer.objects.filter(is_deleted=False).select_related('customer_type', 'branch')
    if user.profile.role.name == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
        customers = customers.filter(branch=user.managed_branch)
    elif company:
        customers = customers.filter(company=company)
    elif branch_id:
        from client_management.models import Branch
        b_target = Branch.objects.filter(id=branch_id, is_deleted=False).first()
        if b_target and b_target.company:
            customers = customers.filter(company=b_target.company)

    from django.db.models import Q
    if search_by == 'name':
        customers = customers.filter(name__icontains=q)[:20]
    else:
        customers = customers.filter(
            Q(phone__icontains=q) |
            Q(whatsapp_number__icontains=q) |
            Q(name__icontains=q)
        )[:20]
    
    results = []
    for c in customers:
        results.append({
            'id': str(c.id),
            'name': c.name,
            'phone': c.phone,
            'whatsapp_number': c.whatsapp_number,
            'customer_type': c.customer_type.name if c.customer_type else '',
            'branch_name': c.branch.name if c.branch else '',
        })
        
    return JsonResponse({'success': True, 'customers': results})


@csrf_exempt
def api_customer_search(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized or invalid token'}, status=401)
        
    mobile = request.GET.get('mobile', '').strip()
    vehicle_number = request.GET.get('vehicle_number', '').strip().upper()
    customer_id = request.GET.get('customer_id', '').strip()
    branch_id = request.GET.get('branch_id', '').strip()

    if not mobile and not vehicle_number and not customer_id:
        return JsonResponse({'success': False, 'message': 'Mobile number, Vehicle number or Customer ID is required'}, status=400)
        
    # Get user scope
    company = getattr(user.profile, 'company', None) if hasattr(user, 'profile') else None
    
    # Filter customers by scope
    customers = Customer.objects.filter(is_deleted=False)
    if user.profile.role.name == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
        customers = customers.filter(branch=user.managed_branch)
    elif branch_id:
        # Check within selected branch or company of branch
        from client_management.models import Branch
        b_target = Branch.objects.filter(id=branch_id, is_deleted=False).first()
        if b_target and b_target.company:
            customers = customers.filter(company=b_target.company)
        elif company:
            customers = customers.filter(company=company)
    elif company:
        customers = customers.filter(company=company)
        
    customer = None
    if customer_id:
        try:
            customer = customers.filter(id=customer_id).first()
        except Exception:
            customer = None
    elif mobile:
        from django.db.models import Q
        clean_m = mobile.replace(' ', '').replace('-', '').lstrip('+')
        customer = customers.filter(
            Q(phone=mobile) | Q(phone=clean_m) | Q(whatsapp_number=mobile) | Q(whatsapp_number=clean_m)
        ).first()
        if not customer and len(clean_m) >= 7:
            last_digits = clean_m[-10:] if len(clean_m) >= 10 else clean_m[-7:]
            customer = customers.filter(
                Q(phone__endswith=last_digits) | Q(whatsapp_number__endswith=last_digits)
            ).first()
    elif vehicle_number:
        from django.db.models.functions import Replace
        from django.db.models import Value
        clean_v_num = vehicle_number.replace(' ', '').replace('-', '')
        
        # Find vehicle within scope
        vehicle_qs = CustomerVehicle.objects.annotate(
            clean_vnum=Replace(Replace('vehicle_number', Value(' '), Value('')), Value('-'), Value(''))
        ).filter(
            clean_vnum__iexact=clean_v_num,
            is_deleted=False
        )
        if user.profile.role.name == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
            vehicle_qs = vehicle_qs.filter(customer__branch=user.managed_branch)
        elif branch_id:
            from client_management.models import Branch
            b_target = Branch.objects.filter(id=branch_id, is_deleted=False).first()
            if b_target and b_target.company:
                vehicle_qs = vehicle_qs.filter(customer__company=b_target.company)
            elif company:
                vehicle_qs = vehicle_qs.filter(customer__company=company)
        elif company:
            vehicle_qs = vehicle_qs.filter(customer__company=company)
            
        vehicle = vehicle_qs.first()
        if vehicle:
            customer = vehicle.customer
        
    if not customer:
        msg = 'Customer not found' if (mobile or customer_id) else 'Vehicle not found or does not belong to any customer'
        return JsonResponse({'success': False, 'message': msg}, status=404)
        
    # Format vehicle data
    today = timezone.now().date()
    vehicles_data = []
    
    for v in customer.vehicles.filter(is_deleted=False).order_by('-date_added', '-auto_id'):
        from finance_management.models import Invoice
        scheme_name = None
        paid_visits = 0
        free_visits = 0
        visits_count = Invoice.objects.filter(vehicle=v, is_deleted=False).count()
        is_eligible = False

        # Check if customer's branch has scheme facility
        if customer.branch and customer.branch.scheme_types.exists() and customer.customer_type and v.vehicle_type_model and v.vehicle_type_model.vehicle_type:
            # Find active scheme
            scheme = Scheme.objects.filter(
                company=company,
                start_date__lte=today,
                end_date__gte=today,
                customer_types=customer.customer_type,
                vehicle_types=v.vehicle_type_model.vehicle_type,
                is_deleted=False
            ).first()
            
            if scheme:
                scheme_name = scheme.name
                paid_visits = scheme.paid_visits or 0
                free_visits = scheme.free_visits or 0
                
        eff_es = v.emission_standard or (v.vehicle_type_model.emission_standard if (v.vehicle_type_model and v.vehicle_type_model.emission_standard) else None)
        std_name = eff_es.name if eff_es else ''
        vehicles_data.append({
            'id': str(v.id),
            'no': v.vehicle_number,
            'vehicle_type_model_id': str(v.vehicle_type_model_id) if v.vehicle_type_model_id else '',
            'vehicle_type_id': str(v.vehicle_type_model.vehicle_type_id) if v.vehicle_type_model_id and v.vehicle_type_model.vehicle_type_id else '',
            'make_id': str(v.make_id or ''),
            'brand_model_id': str(v.brand_model_id or ''),
            'color_id': str(v.color_id or ''),
            'type': v.vehicle_type_model.name if v.vehicle_type_model else 'Unknown',
            'vehicle_type': v.vehicle_type_model.vehicle_type.name if (v.vehicle_type_model and v.vehicle_type_model.vehicle_type) else '',
            'wheel_type': v.wheel_type or 'normal_wheel',
            'fuel_type': v.fuel_type or '',
            'fuel_type_display': v.get_fuel_type_display() if v.fuel_type else '',
            'emission_standard_id': str(eff_es.id) if eff_es else None,
            'emission_standard_name': std_name,
            'emission_standard': std_name,
            'scheme_name': scheme_name,
            'paid_visits': paid_visits,
            'free_visits': free_visits,
            'visits': visits_count,
            'is_eligible': is_eligible,
            'chassis_number': getattr(v, 'chassis_number', None) or '',
            'engine_number': getattr(v, 'engine_number', None) or '',
            'model_year': getattr(v, 'model_year', None) or '',
            'variant_trim': getattr(v, 'variant_trim', None) or '',
            'segment': getattr(v, 'segment', None) or '',
            'transmission_type': getattr(v, 'transmission_type', None) or '',
            'make': v.make.name if (v and v.make) else '',
            'model': (v.brand_model.name if (v and v.brand_model) else '') or (v.vehicle_type_model.name if (v and v.vehicle_type_model) else ''),
            'color': v.color.name if (v and v.color) else '',
            'current_odometer_km': getattr(v, 'current_odometer_km', None) or 0,
            'auto_id': v.auto_id,
            'date_added': v.date_added.isoformat() if v.date_added else ''
        })
        
    data = {
        'success': True,
        'customer': {
            'id': str(customer.id),
            'name': customer.name,
            'type': customer.customer_type.name if customer.customer_type else 'Regular',
            'phone': customer.phone,
            'whatsapp': customer.whatsapp_number or '',
            'email': customer.email or '',
            'address': customer.address or '',
            'city': getattr(customer, 'city', None) or '',
            'state': getattr(customer, 'state', None) or '',
            'country': getattr(customer, 'country', None) or '',
            'tax_number': customer.tax_number or '',
            'tin_number': customer.tin_number or '',
            'pan_number': customer.pan_number or '',
            'branch_id': str(customer.branch.id) if customer.branch else '',
            'branch_name': customer.branch.name if customer.branch else '',
            'vehicles': vehicles_data
        }
    }
    
    return JsonResponse(data)

from master.models import VehicleType
from service_management.models import BranchService, BranchVehiclePrice, ServiceVehicleTypePrice
from tax_management.models import Tax
from finance_management.models import Invoice, InvoiceItem

@csrf_exempt
def api_get_services(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    customer_id = request.GET.get('customer_id')
    vehicle_id = request.GET.get('vehicle_id')
    is_direct_sale = request.GET.get('is_direct_sale') in ('1', 'true', 'True')
    
    if not is_direct_sale and not customer_id:
        return JsonResponse({'success': False, 'message': 'customer_id is required'}, status=400)
        
    try:
        customer = None
        if customer_id:
            customer = Customer.objects.filter(id=customer_id, is_deleted=False).first()
            if not customer and not is_direct_sale:
                return JsonResponse({'success': False, 'message': 'Customer not found'}, status=404)

        vehicle = None
        if not is_direct_sale and customer:
            if vehicle_id:
                vehicle = CustomerVehicle.objects.filter(id=vehicle_id, customer=customer, is_deleted=False).first()
            if not vehicle:
                vehicle = CustomerVehicle.objects.filter(customer=customer, is_deleted=False).first()
            if not vehicle:
                from master.models import VehicleTypeModel
                vm = VehicleTypeModel.objects.filter(is_deleted=False).first()
                vehicle = CustomerVehicle.objects.create(
                    customer=customer,
                    vehicle_number='NON-MOTOR',
                    vehicle_type_model=vm,
                    creator=user,
                    auto_id=get_auto_id(CustomerVehicle),
                )
        
        branch_id = request.GET.get('branch_id')
        branch = None
        if branch_id:
            from client_management.models import Branch
            branch = Branch.objects.filter(id=branch_id, is_deleted=False).first()
        if not branch and customer:
            branch = customer.branch
        if not branch:
            if hasattr(user, 'managed_branch') and user.managed_branch:
                branch = user.managed_branch
            elif hasattr(user, 'profile') and user.profile.company:
                branch = user.profile.company.branches.filter(is_deleted=False).first()
        
        vehicle_type = vehicle.vehicle_type_model.vehicle_type if (vehicle and vehicle.vehicle_type_model) else None
        
        if not branch:
            return JsonResponse({'success': False, 'message': 'Branch is required'}, status=400)

        # ── Get branch-enabled service CATEGORIES ─────────────────────────────
        from service_management.models import ServiceType
        
        disabled_category_slugs = set(
            BranchServiceCategory.objects.filter(
                branch=branch, is_enabled=False, is_deleted=False
            ).values_list('service_type__slug', flat=True)
        )

        all_category_slugs = list(
            ServiceType.objects.filter(is_deleted=False).values_list('slug', flat=True)
        )

        enabled_category_slugs = [s for s in all_category_slugs if s and s not in disabled_category_slugs]

        # ── Get enabled Service IDs for this branch (filtered by category) ────
        from service_management.models import Service as ServiceModel, ServiceType, CompanyService
        company_enabled_service_ids = CompanyService.objects.filter(
            company=branch.company, is_enabled=True
        ).values_list('service_id', flat=True)

        enabled_service_ids = BranchService.objects.filter(
            branch=branch,
            service_id__in=company_enabled_service_ids,
            is_enabled=True,
            is_deleted=False
        ).values_list('service_id', flat=True)

        # Filter to only services belonging to enabled categories
        individual_services = list(
            ServiceModel.objects.filter(
                id__in=enabled_service_ids,
                is_active=True,
                is_deleted=False,
                service_type__slug__in=enabled_category_slugs,
            ).select_related('service_type').order_by('service_type__name', 'name')
        )
        svc_ids = [s.id for s in individual_services]

        from service_management.models import SmokeTestPrice
        direct_price_map = {}
        model_price_map = {}
        smoke_exact_price = 0.0
        smoke_fuel_price = 0.0

        if svc_ids:
            if vehicle is None:
                for sid, p in ServiceVehicleTypePrice.objects.filter(
                    branch=branch,
                    service_id__in=svc_ids,
                    is_active=True,
                    is_deleted=False,
                ).order_by('service_id', 'price').values_list('service_id', 'price'):
                    if sid not in direct_price_map:
                        direct_price_map[sid] = float(p)
            else:
                for sid, p in ServiceVehicleTypePrice.objects.filter(
                    branch=branch,
                    service_id__in=svc_ids,
                    vehicle_model=vehicle.vehicle_type_model,
                    is_active=True,
                    is_deleted=False,
                ).values_list('service_id', 'price'):
                    model_price_map[sid] = float(p)

                has_smoke_svc = any(
                    (s.service_type and s.service_type.slug == 'smoke_test')
                    or 'smoke' in s.name.lower()
                    or 'pollution' in s.name.lower()
                    for s in individual_services
                )
                if has_smoke_svc and vehicle.vehicle_type_model:
                    eff_emission = getattr(vehicle, 'emission_standard', None) or (
                        vehicle.vehicle_type_model.emission_standard if vehicle.vehicle_type_model else None
                    )
                    v_fuel = getattr(vehicle, 'fuel_type', None)
                    stp_rows = list(
                        SmokeTestPrice.objects.filter(
                            branch=branch,
                            vehicle_model=vehicle.vehicle_type_model,
                            is_active=True,
                            is_deleted=False,
                        ).select_related('emission_standard')
                    )
                    for stp in stp_rows:
                        if eff_emission and stp.emission_standard_id == eff_emission.id and smoke_exact_price == 0.0:
                            smoke_exact_price = float(stp.price)
                        if v_fuel and stp.emission_standard and stp.emission_standard.fuel_type in [v_fuel, 'ALL']:
                            smoke_fuel_price = max(smoke_fuel_price, float(stp.price))

        services_data = []
        for svc in individual_services:
            is_smoke = (svc.service_type and svc.service_type.slug == 'smoke_test') or 'smoke' in svc.name.lower() or 'pollution' in svc.name.lower()
            rate = 0.0

            if vehicle is None:
                rate = direct_price_map.get(svc.id, 0.0)
            elif is_smoke:
                rate = smoke_exact_price or smoke_fuel_price
                if rate == 0.0:
                    rate = model_price_map.get(svc.id, 0.0)
            else:
                rate = model_price_map.get(svc.id, 0.0)

            is_insurance = bool(svc.service_type and ('insurance' in (svc.service_type.slug or '').lower() or 'insurance' in (svc.service_type.name or '').lower())) or 'insurance' in svc.name.lower()
            if is_direct_sale or rate > 0 or is_smoke or is_insurance:
                services_data.append({
                    'id': str(svc.id),
                    'name': svc.name,
                    'service_type': svc.service_type.name if svc.service_type else 'Auto Insurance',
                    'service_type_slug': svc.service_type.slug if svc.service_type else 'auto_insurance',
                    'rate': rate,
                    'has_price': True,
                })
            
        # Tax - get company-enabled taxes only
        from tax_management.models import CompanyTax
        company = customer.company if customer else (branch.company if branch else getattr(user.profile, 'company', None))
        taxes_data = []
        if company:
            enabled_company_taxes = CompanyTax.objects.filter(
                company=company, is_enabled=True
            ).select_related('tax')
            for ct in enabled_company_taxes:
                taxes_data.append({
                    'id': str(ct.tax.id),
                    'name': ct.tax.name,
                    'percent': float(ct.tax.percent),
                })

        eff_es = getattr(vehicle, 'emission_standard', None) or (vehicle.vehicle_type_model.emission_standard if (vehicle and vehicle.vehicle_type_model) else None)
        from .models import WhatsAppSetting
        from booking_management.api_views import company_has_whatsapp_setting
        has_whatsapp_setting = company_has_whatsapp_setting(company)
        whatsapp_setting = WhatsAppSetting.objects.filter(company=company, is_deleted=False).first() if company else None
        whatsapp_invoice_enabled = bool(
            whatsapp_setting
            and whatsapp_setting.is_official_api
            and whatsapp_setting.username
            and whatsapp_setting.password
        )
        effective_branch = customer.branch if (customer and customer.branch) else branch
        branch_customisation = getattr(effective_branch, 'invoice_customisation', None) if effective_branch else None
        send_invoice_via_whatsapp = bool(branch_customisation.send_invoice_via_whatsapp) if branch_customisation else False
        oil_change_odometer_required = branch_customisation.oil_change_odometer_required if branch_customisation else True
        oil_change_reminder_required = branch_customisation.oil_change_reminder_required if branch_customisation else True
        enable_invoice_signatures = bool(branch_customisation.enable_invoice_signatures) if branch_customisation else False
        enable_custom_final_total = bool(branch_customisation.enable_custom_final_total) if branch_customisation else False

        from master.models import get_smoke_test_validity_options
        smoke_test_validity_options = get_smoke_test_validity_options(company=company)

        return JsonResponse({
            'success': True,
            'services': services_data,
            'taxes': taxes_data,
            'is_tax_inclusive': bool(getattr(company, 'is_tax_inclusive', False)),
            'vehicle_type': vehicle_type.name if vehicle_type else '',
            'wheel_type': vehicle.wheel_type if hasattr(vehicle, 'wheel_type') else 'normal_wheel',
            'current_odometer_km': getattr(vehicle, 'current_odometer_km', None) or 0 if vehicle else 0,
            'emission_standard': eff_es.name if eff_es else '',
            'enabled_categories': enabled_category_slugs,  # ← branch-level category filter
            'has_whatsapp_setting': has_whatsapp_setting,
            'send_invoice_via_whatsapp': send_invoice_via_whatsapp,
            'whatsapp_invoice_enabled': whatsapp_invoice_enabled,
            'oil_change_odometer_required': oil_change_odometer_required,
            'oil_change_reminder_required': oil_change_reminder_required,
            'enable_invoice_signatures': enable_invoice_signatures,
            'enable_custom_final_total': enable_custom_final_total,
            'smoke_test_validity_options': smoke_test_validity_options,
        })
        
    except (Customer.DoesNotExist, CustomerVehicle.DoesNotExist) as e:
        return JsonResponse({'success': False, 'message': 'Customer or Vehicle not found'}, status=404)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


def get_customer_available_schemes_message(customer):
    if not customer:
        return ""
    try:
        from django.utils import timezone
        from client_management.models import Scheme
        
        today = timezone.now().date()
        schemes = Scheme.objects.filter(
            company=customer.company,
            customer_types=customer.customer_type,
            start_date__lte=today,
            end_date__gte=today,
            is_deleted=False
        ).distinct()
        
        if not schemes.exists():
            return ""
            
        msg = "\n\nDear customer following schemes are available for you:\n"
        for s in schemes:
            msg += f"\n* {s.name}"
            # Check quantity
            if s.paid_visits and s.free_visits:
                msg += f"\n(Pay for {s.paid_visits} services and get {s.free_visits} free service. Limited to a plate no.)"
            # Check discount
            elif s.discount_percentage:
                disc_str = str(s.discount_percentage).rstrip('0').rstrip('.')
                msg += f"\n({disc_str}% Discount)"
            # Check voucher
            elif s.vouchers.filter(is_deleted=False).exists():
                msg += f"\n(Gift Voucher scheme available)"
        return msg
    except Exception:
        return ""


def get_invoice_scheme_progress_message(invoice):
    from django.utils import timezone
    from client_management.models import Scheme
    from finance_management.models import Invoice
    
    vehicle = invoice.vehicle
    customer = invoice.customer
    if not vehicle or not customer:
        return ""
        
    today = timezone.now().date()
    if not (customer.branch and customer.branch.scheme_types.exists() and customer.customer_type and vehicle.vehicle_type_model and vehicle.vehicle_type_model.vehicle_type):
        return ""
        
    schemes = Scheme.objects.filter(
        company=customer.company,
        start_date__lte=today,
        end_date__gte=today,
        customer_types=customer.customer_type,
        vehicle_types=vehicle.vehicle_type_model.vehicle_type,
        is_deleted=False
    ).distinct()
    
    progress_msgs = []
    for scheme in schemes:
        if not (scheme.paid_visits and scheme.free_visits):
            continue
            
        # Count only invoices where THIS scheme was explicitly chosen by the customer
        # Progress only advances when the customer actively selects this quantity scheme
        invoices_qs = Invoice.objects.filter(vehicle=vehicle, scheme=scheme, is_deleted=False)
        visits_count = invoices_qs.count()
        scheme_services = scheme.services.all()
        
        service_names = ", ".join([srv.name for srv in scheme_services]) if scheme_services.exists() else "services"
        
        remaining = scheme.paid_visits - visits_count
        if remaining > 0:
            progress_msgs.append(
                f"\n*Scheme Status:* Dear customer, after {remaining} consecutive {service_names} service(s), you will get one free service! "
                f"(Progress: {visits_count}/{scheme.paid_visits})"
            )
        else:
            progress_msgs.append(
                f"\n*Scheme Status:* Congratulations! You have completed {visits_count} visits and are eligible for a free service under our '{scheme.name}' scheme!"
            )
            
    return "\n".join(progress_msgs)


def send_invoice_whatsapp_background(invoice_id, base_url):
    import traceback as _tb
    # Immediate log — written before any DB/PDF call so we know the thread started
    _log_path = '/tmp/whatsapp_invoice.log'
    def _log(msg):
        try:
            from datetime import datetime as _dt
            with open(_log_path, 'a') as _f:
                _f.write(f"[{_dt.now()}] {msg}\n")
        except Exception:
            pass

    _log(f"BG START: invoice_id={invoice_id}, base_url={base_url}")
    try:
        from datetime import datetime
        from finance_management.models import Invoice
        from finance_management.views import generate_invoice_pdf_file
        from booking_management.api_views import send_whatsapp_template, clean_whatsapp_number
        from client_management.models import WhatsAppSetting

        if not base_url or '127.0.0.1' in base_url or 'localhost' in base_url:
            base_url = 'http://68.183.94.11:78'

        invoice = Invoice.objects.get(id=invoice_id)
        _log(f"Invoice found: {invoice.invoice_number}")

        # 1. Generate the PDF (non-fatal — WhatsApp still sent if PDF fails)
        pdf_url = ""
        try:
            pdf_url = generate_invoice_pdf_file(invoice, base_url)
            _log(f"PDF URL: {pdf_url}")
        except Exception as pdf_err:
            _log(f"PDF generation failed (continuing without PDF): {pdf_err}")
        
        # 2. Get customer details
        customer = invoice.customer
        phone_to_send = customer.whatsapp_number or customer.phone
        if not phone_to_send:
            with open('/tmp/whatsapp_invoice.log', 'a') as f:
                f.write(f"[{datetime.now()}] Invoice {invoice_id}: No phone for customer {customer.name}\n")
            return
            
        cleaned_num = clean_whatsapp_number(phone_to_send)
        if not cleaned_num:
            with open('/tmp/whatsapp_invoice.log', 'a') as f:
                f.write(f"[{datetime.now()}] Invoice {invoice_id}: Invalid phone number '{phone_to_send}'\n")
            return
            
        # 3. Format message text
        company_name = invoice.branch.company.company_name if invoice.branch and invoice.branch.company else "Wash Pilot"
        currency = "₹"
        if invoice.branch and invoice.branch.company and invoice.branch.company.country:
            currency = getattr(invoice.branch.company.country, 'currency_symbol', '₹') or '₹'
            
        # Services summary (skip operational/zero-rate stock items)
        services_list = []
        services_single_line_list = []
        for item in invoice.items.filter(is_operational=False):
            qty = float(item.qty) if item.qty else 1.0
            qty_text = f" (x{int(qty) if qty % 1 == 0 else qty})" if qty > 1 else ""
            item_price = float(item.net_taxable_amount) if (item.net_taxable_amount is not None and item.net_taxable_amount > 0) else (float(item.rate or 0) * qty)
            price_text = f": {currency}{item_price:.2f}" if item_price > 0 else ""
            services_list.append(f"- {item.service_name}{qty_text}{price_text}")
            services_single_line_list.append(f"{item.service_name}{qty_text}")
        services_str = "\n".join(services_list)
        services_single_line = ", ".join(services_single_line_list)
        
        progress_msg = get_invoice_scheme_progress_message(invoice)
        progress_suffix = f"\n{progress_msg}\n" if progress_msg else ""
        
        branch_name = invoice.branch.name if invoice.branch else "our service"
        logo_url = ""
        if invoice.branch and invoice.branch.company and invoice.branch.company.logo_color:
            logo_url = base_url.rstrip('/') + '/' + invoice.branch.company.logo_color.url.lstrip('/')
        logo_suffix = f"\n\nCompany Logo: {logo_url}" if logo_url else ""

        subtotal_val = float(invoice.subtotal) if invoice.subtotal is not None else float(invoice.total or 0.0)
        discount_val = float(invoice.discount) if invoice.discount is not None else 0.0
        tax_val = float(invoice.tax_amount) if invoice.tax_amount is not None else 0.0
        total_val = float(invoice.total) if invoice.total is not None else 0.0
        paid_val = float(invoice.amount_collected) if invoice.amount_collected is not None else 0.0
        balance_val = total_val - paid_val

        subtotal_line = f"Subtotal: {currency}{subtotal_val:.2f}\n"
        discount_line = f"Discount: -{currency}{discount_val:.2f}\n" if discount_val > 0 else ""
        tax_line = f"Tax: {currency}{tax_val:.2f}\n" if tax_val > 0 else ""

        has_tax = bool(tax_val > 0)
        inv_type_title = "Tax Invoice" if has_tax else "Proforma Invoice"
        inv_type_lower = "tax invoice" if has_tax else "proforma invoice"

        country_obj = getattr(invoice.branch.company, 'country', None) if (invoice.branch and invoice.branch.company) else None
        is_uae_inv = False
        if country_obj:
            _iso = (getattr(country_obj, 'phone_iso_code', None) or '').strip().upper()
            _curr = (getattr(country_obj, 'currency_code', None) or '').strip().upper()
            _cname = (getattr(country_obj, 'name', None) or '').strip().lower()
            is_uae_inv = _iso == 'AE' or _curr == 'AED' or 'emirates' in _cname or 'uae' in _cname

        message_text = (
            f"Dear {customer.name},\n\n"
            f"Your {inv_type_lower} *{invoice.invoice_number}* has been generated successfully at {company_name}.\n\n"
            f"*{inv_type_title} Details:*\n"
            f"Vehicle: {invoice.vehicle.vehicle_number if invoice.vehicle else ''}\n"
            f"Services:\n{services_str}\n"
            f"{subtotal_line}"
            f"{discount_line}"
            f"{tax_line}"
            f"Total: {currency}{total_val:.2f}\n"
            f"Paid: {currency}{paid_val:.2f}\n"
            f"Balance: {currency}{balance_val:.2f}\n\n"
            f"Please find the attached PDF invoice for your reference:\n"
            f"{pdf_url}\n"
            f"{progress_suffix}\n"
            f"Thank you for choosing {branch_name}!\n"
            f"Powered by Mobiz Technologies{' FZE' if is_uae_inv else ''}"
            f"{logo_suffix}"
        )
        
        # 4. Fetch branch/company whatsapp setting
        company = (invoice.branch.company if invoice.branch else None) or (customer.company if customer else None)
        setting = None
        if company:
            setting = WhatsAppSetting.objects.filter(company=company, is_deleted=False).first()

        if not setting or not setting.username or not setting.password:
            _log(f"Invoice {invoice_id}: Missing/incomplete WhatsAppSetting for company {company}")
            return

        _log(f"Setting found: company={company}, username={setting.username}, is_official_api={setting.is_official_api}")

        # 5. Determine category for WhatsApp template dispatch
        is_wheel_alignment = False
        is_carwash = False
        is_detailing = False
        next_align_km = None

        for item in invoice.items.all():
            sname = (item.service_name or "").lower()

            # Check wheel alignment / balancing
            if hasattr(item, 'service_detail') and item.service_detail:
                sd = item.service_detail
                if getattr(sd, 'service_category', None) in ['alignment', 'wheel_balancing']:
                    is_wheel_alignment = True
                if getattr(sd, 'next_alignment_km', None):
                    next_align_km = str(sd.next_alignment_km)
            if 'align' in sname or ('wheel' in sname and 'wash' not in sname and 'clean' not in sname) or ('balance' in sname and 'wash' not in sname):
                is_wheel_alignment = True

            # Check carwash
            if item.service and item.service.service_type:
                st_slug = (item.service.service_type.slug or "").lower()
                st_name = (item.service.service_type.name or "").lower()
                if st_slug in ['washing', 'car_wash', 'carwash', 'wash'] or 'wash' in st_slug or 'wash' in st_name:
                    is_carwash = True
            if hasattr(item, 'service_detail') and item.service_detail:
                sd = item.service_detail
                if getattr(sd, 'service_category', None) in ['washing', 'car_wash', 'carwash', 'wash']:
                    is_carwash = True
            if 'wash' in sname and 'align' not in sname and 'wheel' not in sname and 'balance' not in sname:
                is_carwash = True

            # Check detailing
            if 'detail' in sname or 'ceramic' in sname or 'coating' in sname or 'ppf' in sname or 'polish' in sname:
                is_detailing = True
            if item.service and item.service.service_type:
                st_slug = (item.service.service_type.slug or "").lower()
                st_name = (item.service.service_type.name or "").lower()
                if st_slug in ['car_detailing', 'detailing', 'polish'] or 'detail' in st_slug or 'detail' in st_name:
                    is_detailing = True
            if hasattr(item, 'service_detail') and item.service_detail:
                sd = item.service_detail
                if getattr(sd, 'service_category', None) in ['car_detailing', 'detailing']:
                    is_detailing = True

        _log(f"Categories: is_wheel_alignment={is_wheel_alignment}, is_carwash={is_carwash}, is_detailing={is_detailing}")
        _log(f"cleaned_num={cleaned_num}, pdf_url={pdf_url}, is_official_api={setting.is_official_api}")

        # Only send push templates for Official API accounts
        if not setting.is_official_api:
            _log(f"Invoice {invoice_id}: is_official_api=False — No WhatsApp push templates sent. Enable Official API in settings.")
            return

        disc_text = f" (Discount: -{currency}{discount_val:.2f})" if discount_val > 0 else ""
        services_clean_with_disc = services_single_line + disc_text

        inv_number_display = f"{invoice.invoice_number} ({inv_type_title})"

        invoice_values = [
            customer.name,
            inv_number_display,
            company_name,
            invoice.vehicle.vehicle_number if invoice.vehicle else "your vehicle",
            services_clean_with_disc,
            f"{currency}{total_val:.2f}",
            f"{currency}{paid_val:.2f}",
            f"{currency}{balance_val:.2f}"
        ]

        # 1. ALWAYS dispatch official 'invoice' template with PDF
        res_inv = send_whatsapp_template(
            to_number=cleaned_num,
            template_name='invoice',
            values=invoice_values,
            doc_url=pdf_url,
            setting=setting
        )
        _log(f"Invoice {invoice_id} Main Invoice Template sent to {cleaned_num}: {res_inv}")

        # 2. ALSO dispatch category-specific template if applicable
        if is_wheel_alignment:
            if not next_align_km and invoice.vehicle and getattr(invoice.vehicle, 'next_alignment_km', None):
                next_align_km = str(invoice.vehicle.next_alignment_km)
            if not next_align_km and invoice.vehicle and getattr(invoice.vehicle, 'current_odometer_km', None):
                try:
                    next_align_km = str(int(invoice.vehicle.current_odometer_km) + 5000)
                except Exception:
                    next_align_km = "5000 KM"
            if not next_align_km:
                next_align_km = "5000 KM"

            veh_num = invoice.vehicle.vehicle_number if invoice.vehicle else "your vehicle"
            wheel_service_name = "Wheel Alignment"
            for item in invoice.items.all():
                sname = item.service_name or ""
                if 'align' in sname.lower() or 'wheel' in sname.lower() or 'balance' in sname.lower():
                    wheel_service_name = sname
                    break

            wheel_values = [customer.name, veh_num, next_align_km, wheel_service_name, branch_name]
            res_cat = send_whatsapp_template(
                to_number=cleaned_num,
                template_name='alignmentinvoicemsg',
                values=wheel_values,
                doc_url='',
                setting=setting
            )
            _log(f"Invoice {invoice_id} Alignment Invoice Message sent to {cleaned_num}: {res_cat}")

        elif is_carwash:
            veh_num = invoice.vehicle.vehicle_number if invoice.vehicle else "your vehicle"
            wash_values = [customer.name, veh_num, branch_name]
            res_cat = send_whatsapp_template(
                to_number=cleaned_num,
                template_name='thanks1',
                values=wash_values,
                doc_url='',
                setting=setting
            )
            _log(f"Invoice {invoice_id} Thanks Invoice Message sent to {cleaned_num}: {res_cat}")

        elif is_detailing:
            inv_date = invoice.date.date() if hasattr(invoice.date, 'date') else invoice.date
            if not inv_date:
                from django.utils import timezone
                inv_date = timezone.now().date()

            try:
                from dateutil.relativedelta import relativedelta
                rem_date = inv_date + relativedelta(months=6)
            except Exception:
                import calendar, datetime as dt
                m = inv_date.month - 1 + 6
                y = inv_date.year + m // 12
                m = m % 12 + 1
                d = min(inv_date.day, calendar.monthrange(y, m)[1])
                rem_date = dt.date(y, m, d)

            reminder_date_str = rem_date.strftime("%d-%m-%Y")
            veh_num = invoice.vehicle.vehicle_number if invoice.vehicle else "your vehicle"
            detailing_values = [customer.name, veh_num, reminder_date_str, branch_name]
            res_cat = send_whatsapp_template(
                to_number=cleaned_num,
                template_name='detailinginvoicemsg',
                values=detailing_values,
                doc_url='',
                setting=setting
            )
            _log(f"Invoice {invoice_id} Detailing Invoice Message sent to {cleaned_num}: {res_cat}")

        _log(f"BG DONE: invoice_id={invoice_id}")

    except Exception as e:
        import traceback
        _log(f"ERROR for invoice {invoice_id}: {str(e)}\n{traceback.format_exc()}")



def _save_invoice_service_detail(item, detail_data, invoice, vehicle, user):
    """Helper: Create InvoiceServiceDetail for an InvoiceItem + side effects.
    Called from api_create_invoice for each item that has 'service_detail' data.
    """
    from finance_management.models import InvoiceServiceDetail
    from master.models import OilProduct, TyreBrand, OilStock, OilStockTransaction
    from client_management.models import VehicleOdometerLog
    from django.utils import timezone
    from decimal import Decimal

    category = detail_data.get('service_category') or detail_data.get('type') or ''

    detail = InvoiceServiceDetail(
        invoice_item=item,
        service_category=category,
        auto_id=get_auto_id(InvoiceServiceDetail),
        creator=user,
    )

    if category == InvoiceServiceDetail.CATEGORY_OIL:
        oil_product_id = detail_data.get('oil_product_id')
        if oil_product_id:
            try:
                detail.oil_product = OilProduct.objects.get(id=oil_product_id)
            except OilProduct.DoesNotExist:
                pass
        detail.oil_litres_used = detail_data.get('oil_litres_used') or None
        detail.oil_filter_changed = bool(detail_data.get('oil_filter_changed', False))
        oil_filter_id = detail_data.get('oil_filter_id')
        if oil_filter_id:
            try:
                from master.models import OilFilter
                detail.oil_filter = OilFilter.objects.get(id=oil_filter_id)
                detail.oil_filter_changed = True
            except Exception:
                pass
        if detail_data.get('oil_filter_price') is not None:
            detail.oil_filter_price = detail_data.get('oil_filter_price')
        elif detail.oil_filter and detail.oil_filter.price:
            detail.oil_filter_price = detail.oil_filter.price

        detail.odometer_at_service = detail_data.get('odometer_at_service') or None
        detail.next_oil_change_km = detail_data.get('next_oil_change_km') or None
        detail.next_oil_change_date = detail_data.get('next_oil_change_date') or None

        # Deduct from OilStock
        if detail.oil_product:
            stock, _ = OilStock.objects.get_or_create(
                branch=invoice.branch,
                oil_product=detail.oil_product,
                defaults={'auto_id': get_auto_id(OilStock), 'creator': user}
            )
            qty_deduct = Decimal(str(detail.oil_litres_used or detail.oil_product.recommended_qty_litres or 1.0))
            stock.quantity_litres = stock.quantity_litres - qty_deduct
            stock.save()
            OilStockTransaction.objects.create(
                branch=invoice.branch,
                oil_product=detail.oil_product,
                transaction_type=OilStockTransaction.TYPE_OUT,
                quantity_litres=qty_deduct,
                reference_invoice=invoice,
                notes=f"Service invoice {invoice.invoice_number} ({qty_deduct}L)",
                auto_id=get_auto_id(OilStockTransaction),
                creator=user,
            )

        # Update vehicle denormalized fields
        if vehicle:
            update_fields = []
            if detail.next_oil_change_km:
                vehicle.next_oil_change_km = detail.next_oil_change_km
                update_fields.append('next_oil_change_km')
            if detail.odometer_at_service:
                vehicle.current_odometer_km = detail.odometer_at_service
                update_fields.append('current_odometer_km')
            vehicle.last_oil_change_date = timezone.now().date()
            update_fields.append('last_oil_change_date')
            if update_fields:
                vehicle.save(update_fields=update_fields)

    elif category == InvoiceServiceDetail.CATEGORY_TYRE:
        tyre_items = detail_data.get('tyre_items')
        tyre_brand_id = detail_data.get('tyre_brand_id')

        if not tyre_brand_id and tyre_items and len(tyre_items) > 0:
            tyre_brand_id = tyre_items[0].get('tyre_brand_id')

        if tyre_brand_id:
            try:
                detail.tyre_brand = TyreBrand.objects.get(id=tyre_brand_id)
            except TyreBrand.DoesNotExist:
                pass

        if tyre_items and len(tyre_items) > 0:
            sizes = [str(i.get('size', '')) for i in tyre_items if i.get('size')]
            detail.tyre_size = ', '.join(sizes) if sizes else detail_data.get('tyre_size', '')
            detail.tyres_changed_count = sum(int(i.get('quantity', 1)) for i in tyre_items)
        else:
            detail.tyre_size = detail_data.get('tyre_size', '')
            detail.tyres_changed_count = detail_data.get('tyres_changed_count', 0)

        detail.odometer_at_service = detail_data.get('odometer_at_service') or detail_data.get('odometer') or None
        detail.next_tyre_change_km = detail_data.get('next_tyre_change_km') or None
        detail.next_tyre_change_date = detail_data.get('next_tyre_change_date') or None

        # Update vehicle denormalized fields
        if vehicle:
            update_fields = []
            if detail.next_tyre_change_km:
                vehicle.next_tyre_change_km = detail.next_tyre_change_km
                update_fields.append('next_tyre_change_km')
            odometer = detail_data.get('odometer_at_service')
            if odometer:
                vehicle.current_odometer_km = odometer
                update_fields.append('current_odometer_km')
            vehicle.last_tyre_change_date = timezone.now().date()
            update_fields.append('last_tyre_change_date')
            if update_fields:
                vehicle.save(update_fields=update_fields)

    elif category == InvoiceServiceDetail.CATEGORY_ALIGNMENT:
        detail.alignment_done = bool(detail_data.get('alignment_done', False))
        detail.balancing_done = bool(detail_data.get('balancing_done', False))
        detail.alignment_notes = detail_data.get('alignment_notes', '')
        detail.odometer_at_service = detail_data.get('odometer_at_service') or None
        detail.next_alignment_km = detail_data.get('next_alignment_km') or None

        # Update vehicle denormalized fields
        if vehicle:
            update_fields = []
            if detail.next_alignment_km:
                vehicle.next_alignment_km = detail.next_alignment_km
                update_fields.append('next_alignment_km')
            odometer = detail_data.get('odometer_at_service')
            if odometer:
                vehicle.current_odometer_km = odometer
                update_fields.append('current_odometer_km')
            vehicle.last_alignment_date = timezone.now().date()
            update_fields.append('last_alignment_date')
            w_type = detail_data.get('wheel_type')
            if w_type in ['alloy_wheel', 'normal_wheel']:
                vehicle.wheel_type = w_type
                update_fields.append('wheel_type')
            if update_fields:
                vehicle.save(update_fields=update_fields)

    elif category == InvoiceServiceDetail.CATEGORY_SMOKE:
        from datetime import timedelta

        # Prefer the value explicitly sent by the app (user-selected 6 or 12 months)
        app_sent_months = detail_data.get('smoke_test_period_months')
        if app_sent_months is not None:
            try:
                validity_months = int(app_sent_months)
            except (ValueError, TypeError):
                validity_months = None
        else:
            validity_months = None

        # Fall back to vehicle emission standard / model name detection if app didn't send a value
        if not validity_months:
            validity_months = 12
            if vehicle and vehicle.vehicle_type_model:
                vtm = vehicle.vehicle_type_model
                if vtm.emission_standard:
                    validity_months = vtm.emission_standard.validity_months
                else:
                    name_upper = (vtm.name or '').upper()
                    bs3_keywords = ['BS-1', 'BS-2', 'BS-3', 'BS 1', 'BS 2', 'BS 3', 'BS1', 'BS2', 'BS3', 'BS -1', 'BS -2', 'BS -3']
                    if any(k in name_upper for k in bs3_keywords):
                        validity_months = 6

        from master.models import compute_smoke_test_days
        detail.smoke_test_period_months = validity_months
        company_for_smoke = getattr(invoice.branch, 'company', None) if (invoice and invoice.branch) else None
        days = compute_smoke_test_days(validity_months, company=company_for_smoke)
        next_date = invoice.date + timedelta(days=days)
        detail.next_smoke_test_date = next_date

        if vehicle:
            vehicle.last_smoke_test_date = invoice.date
            vehicle.next_smoke_test_date = next_date
            update_fields = ['last_smoke_test_date', 'next_smoke_test_date']
            odometer = detail_data.get('odometer_at_service') or detail_data.get('odometer')
            if odometer:
                detail.odometer_at_service = odometer
                vehicle.current_odometer_km = odometer
                update_fields.append('current_odometer_km')
            vehicle.save(update_fields=update_fields)

    elif category in (InvoiceServiceDetail.CATEGORY_INSURANCE, 'insurance'):
        expiry_value = detail_data.get('insurance_expiry_date')
        if expiry_value:
            try:
                from datetime import datetime as _insurance_date
                detail.insurance_expiry_date = _insurance_date.strptime(
                    str(expiry_value), '%Y-%m-%d'
                ).date()
            except (TypeError, ValueError):
                detail.insurance_expiry_date = None

        ins_company_id = detail_data.get('insurance_company_id') or detail_data.get('insurance_company')
        if ins_company_id:
            try:
                from master.models import InsuranceCompany
                detail.insurance_company = InsuranceCompany.objects.filter(id=ins_company_id).first()
            except Exception:
                detail.insurance_company = None

    elif category == InvoiceServiceDetail.CATEGORY_DETAILING or category == 'car_detailing':
        detail.service_category = InvoiceServiceDetail.CATEGORY_DETAILING
        w_val = detail_data.get('warranty_value')
        w_unit = detail_data.get('warranty_unit')
        if w_val:
            detail.warranty_value = int(w_val)
        if w_unit:
            detail.warranty_unit = str(w_unit).lower().strip()

    detail.save()

    # Log odometer reading for ALL service categories (if odometer provided and vehicle exists)
    odometer_km = detail_data.get('odometer_at_service') or detail_data.get('odometer')
    if odometer_km and vehicle:
        try:
            VehicleOdometerLog.objects.create(
                vehicle=vehicle,
                invoice=invoice,
                odometer_km=int(odometer_km),
                auto_id=get_auto_id(VehicleOdometerLog),
                creator=user,
            )
        except Exception:
            pass


def _save_invoice_signatures_from_payload(invoice, data):
    """Decode base64 PNG signatures (if provided) and save onto Invoice."""
    import base64
    from django.core.files.base import ContentFile

    changed = False
    for payload_key, field_name, prefix in (
        ('supervisor_signature_base64', 'supervisor_signature', 'sup'),
        ('customer_signature_base64', 'customer_signature', 'cust'),
    ):
        if payload_key not in data:
            continue
        raw_val = data.get(payload_key)
        if raw_val is None or str(raw_val).strip() == '':
            setattr(invoice, field_name, None)
            changed = True
            continue
        b64_str = str(raw_val).strip()
        if ',' in b64_str and b64_str.lower().startswith('data:'):
            b64_str = b64_str.split(',', 1)[1]
        try:
            img_bytes = base64.b64decode(b64_str)
            if img_bytes:
                fname = f"{prefix}_{invoice.id}.png"
                getattr(invoice, field_name).save(fname, ContentFile(img_bytes), save=False)
                changed = True
        except Exception:
            pass
    if changed:
        invoice.save(update_fields=['supervisor_signature', 'customer_signature'])


@csrf_exempt
def api_create_invoice(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        data = json.loads(request.body)
        customer_id = data.get('customer_id')
        vehicle_id = data.get('vehicle_id')
        is_direct_sale = bool(data.get('is_direct_sale', False))
        
        role = user.profile.role.name if user.profile.role else None

        cust_trn = (data.get('customer_trn') or data.get('trn_number') or data.get('tax_number') or '').strip()
        cust_tin = (data.get('customer_tin') or data.get('tin_number') or '').strip()
        cust_address = (data.get('customer_address') or data.get('address') or '').strip()
        cust_state = (data.get('customer_state') or data.get('state') or '').strip()
        cust_type_id = (data.get('customer_type_id') or '').strip()

        def _sync_quick_customer_fields(c_obj_inst):
            changed_fields = []
            if cust_trn and c_obj_inst.tax_number != cust_trn:
                c_obj_inst.tax_number = cust_trn
                changed_fields.append('tax_number')
            if cust_tin and c_obj_inst.tin_number != cust_tin:
                c_obj_inst.tin_number = cust_tin
                changed_fields.append('tin_number')
            if cust_address and c_obj_inst.address != cust_address:
                c_obj_inst.address = cust_address
                changed_fields.append('address')
            if cust_state and c_obj_inst.state != cust_state:
                c_obj_inst.state = cust_state
                changed_fields.append('state')
            if cust_type_id and str(c_obj_inst.customer_type_id or '') != cust_type_id:
                c_obj_inst.customer_type_id = cust_type_id
                changed_fields.append('customer_type')
            if changed_fields:
                c_obj_inst.save(update_fields=changed_fields)

        customer = None
        if customer_id:
            customer_qs = Customer.objects.filter(id=customer_id, is_deleted=False)
            if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
                customer_qs = customer_qs.filter(branch=user.managed_branch)
            elif role == 'COMPANY_ADMIN' and user.profile.company:
                customer_qs = customer_qs.filter(company=user.profile.company)
            customer = customer_qs.first()
            if customer:
                _sync_quick_customer_fields(customer)

        if not customer:
            cust_phone = (data.get('customer_phone') or data.get('phone') or '').strip()
            cust_name = (data.get('customer_name') or data.get('name') or 'Walk-in Customer').strip()

            b_obj = None
            c_obj = None
            if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
                b_obj = user.managed_branch
                c_obj = user.managed_branch.company
            elif role == 'COMPANY_ADMIN' and user.profile.company:
                c_obj = user.profile.company
                req_branch_id = data.get('branch_id')
                if req_branch_id:
                    b_obj = Branch.objects.filter(id=req_branch_id, company=c_obj, is_deleted=False).first()
                if not b_obj:
                    b_obj = c_obj.branches.filter(is_deleted=False).first()
            elif hasattr(user, 'managed_branch') and user.managed_branch:
                b_obj = user.managed_branch
                c_obj = user.managed_branch.company
            elif hasattr(user, 'profile') and user.profile.company:
                c_obj = user.profile.company
                b_obj = c_obj.branches.filter(is_deleted=False).first()

            if cust_phone:
                cust_filter = Q(phone=cust_phone) | Q(whatsapp_number=cust_phone)
                cust_qs = Customer.objects.filter(cust_filter, is_deleted=False)
                if role == 'BRANCH_ADMIN' and b_obj:
                    cust_qs = cust_qs.filter(branch=b_obj)
                elif c_obj:
                    cust_qs = cust_qs.filter(company=c_obj)
                customer = cust_qs.first()
                if customer:
                    _sync_quick_customer_fields(customer)

            if not customer and (cust_phone or is_direct_sale):
                customer = Customer.objects.create(
                    name=cust_name or 'Walk-in Customer',
                    phone=cust_phone,
                    customer_type_id=cust_type_id or None,
                    address=cust_address or None,
                    state=cust_state or None,
                    tax_number=cust_trn or None,
                    tin_number=cust_tin or None,
                    company=c_obj,
                    branch=b_obj,
                    creator=user,
                    auto_id=get_auto_id(Customer),
                )

        if not customer:
            return JsonResponse({'success': False, 'message': 'Customer name or phone is required'}, status=400)

        vehicle = None
        if not is_direct_sale:
            if vehicle_id:
                vehicle = CustomerVehicle.objects.filter(id=vehicle_id, customer=customer, is_deleted=False).first()
            if not vehicle:
                vehicle = CustomerVehicle.objects.filter(customer=customer, is_deleted=False).first()
            if not vehicle:
                from master.models import VehicleTypeModel
                vm = VehicleTypeModel.objects.filter(is_deleted=False).first()
                vehicle = CustomerVehicle.objects.create(
                    customer=customer,
                    vehicle_number='NON-MOTOR',
                    vehicle_type_model=vm,
                    creator=user,
                    auto_id=get_auto_id(CustomerVehicle),
                )
        
        # Generate invoice number using a unique branch-specific prefix and sequence.
        branch_id = data.get('branch_id')
        branch = None
        if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
            branch = user.managed_branch
        elif branch_id:
            from client_management.models import Branch
            branch = Branch.objects.filter(id=branch_id, is_deleted=False).first()
        if not branch:
            branch = customer.branch
        prefix = _resolve_branch_invoice_prefix(branch)

        prefix_base = f"INV-{prefix}{branch.auto_id}-"
        last_invoice = (
            Invoice.objects.filter(branch=branch, invoice_number__startswith=prefix_base)
            .order_by('-auto_id')
            .first()
        )

        next_sequence = 1
        if last_invoice:
            try:
                next_sequence = int(last_invoice.invoice_number.rsplit('-', 1)[-1]) + 1
            except (TypeError, ValueError):
                next_sequence = (
                    Invoice.objects.filter(
                        branch=branch,
                        invoice_number__startswith=prefix_base,
                    ).count()
                    + 1
                )

        inv_number = f"{prefix_base}{next_sequence}"
        while Invoice.objects.filter(invoice_number=inv_number).exists():
            next_sequence += 1
            inv_number = f"{prefix_base}{next_sequence}"
        
        scheme_id = data.get('scheme_id')
        voucher_id = data.get('voucher_id')
        scheme_obj = None
        if scheme_id:
            from client_management.models import Scheme
            scheme_obj = Scheme.objects.filter(id=scheme_id).first()
        elif voucher_id:
            from client_management.models import SchemeVoucher
            v_obj = SchemeVoucher.objects.filter(id=voucher_id).first()
            if v_obj:
                scheme_obj = v_obj.scheme

        wheel_type_val = data.get('wheel_type')
        if vehicle and wheel_type_val in ['alloy_wheel', 'normal_wheel']:
            vehicle.wheel_type = wheel_type_val
            vehicle.save(update_fields=['wheel_type'])
            
        from decimal import Decimal, ROUND_HALF_UP
        def _round2(v):
            try:
                return Decimal(str(v or 0)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            except Exception:
                return Decimal('0.00')

        total_val = _round2(data.get('total', 0))
        amt_collected_val = _round2(data.get('amount_collected', 0))
        subtotal_val = _round2(data.get('subtotal', 0))
        discount_val = _round2(data.get('discount', 0))
        tax_val = _round2(data.get('tax_amount', 0))
        inv_type = 'cashinvoice' if amt_collected_val >= total_val else 'creditinvoice'

        remarks_text = (data.get('remarks') or '').strip() or None
        show_warranty_val = bool(data.get('show_warranty_in_pdf', False))
        invoice = Invoice.objects.create(
            invoice_number=inv_number,
            customer=customer,
            vehicle=vehicle,
            is_direct_sale=is_direct_sale,
            branch=branch,
            scheme=scheme_obj,
            subtotal=subtotal_val,
            discount=discount_val,
            tax_amount=tax_val,
            total=total_val,
            amount_collected=amt_collected_val,
            invoice_type=inv_type,
            remarks=remarks_text,
            show_warranty_in_pdf=show_warranty_val,
            creator=user,
            auto_id=get_auto_id(Invoice)
        )

        inv_date_str = data.get('date') or data.get('invoice_date')
        if inv_date_str:
            try:
                from datetime import datetime as _dt_parse
                parsed_date = _dt_parse.strptime(str(inv_date_str), '%Y-%m-%d').date()
                invoice.date = parsed_date
                invoice.save(update_fields=['date'])
            except Exception:
                pass

        _save_invoice_signatures_from_payload(invoice, data)

        # Link assigned staff members
        staff_ids = data.get('staff_ids') or data.get('staffs') or []
        if staff_ids and isinstance(staff_ids, list):
            from client_management.models import Staff
            clean_ids = [s.get('id') if isinstance(s, dict) else str(s) for s in staff_ids if s]
            if clean_ids:
                staff_objs = Staff.objects.filter(id__in=clean_ids, is_deleted=False)
                invoice.assigned_staffs.set(staff_objs)
        
        # Create Receipt if amount_collected > 0
        from finance_management.models import Receipt
        from decimal import Decimal
        amount_collected = Decimal(str(data.get('amount_collected', 0)))
        if amount_collected > 0:
            receipt_auto_id = get_auto_id(Receipt)
            receipt_number = f"RCPT-{str(receipt_auto_id).zfill(5)}"
            Receipt.objects.create(
                auto_id=receipt_auto_id,
                creator=user,
                receipt_number=receipt_number,
                invoice=invoice,
                amount=amount_collected,
                payment_mode=data.get('payment_mode') or 'cash',
                remarks=remarks_text or 'Invoice time collection'
            )
        
        # Create Services & Items
        services_list = data.get('services', [])
        trading_items_list = data.get('trading_items', [])
        if not services_list and not trading_items_list and (data.get('extras') or data.get('items')):
            services_list = data.get('extras') or data.get('items')

        if not services_list and not trading_items_list:
            return JsonResponse({'success': False, 'message': 'At least one service or trading item is required'}, status=400)

        for svc in services_list:
            from service_management.models import Service
            from client_management.models import Extra
            svc_id = svc.get('id')
            service_obj = None
            extra_obj = None
            is_extra_flag = bool(svc.get('is_extra'))
            extra_id_val = svc.get('extra_id')

            if is_extra_flag or extra_id_val:
                try:
                    extra_obj = Extra.objects.filter(id=extra_id_val or svc_id).first()
                except Exception:
                    extra_obj = None
            elif svc_id:
                try:
                    service_obj = Service.objects.get(id=svc_id)
                except Exception:
                    service_obj = None
                if not service_obj:
                    try:
                        extra_obj = Extra.objects.filter(id=svc_id).first()
                    except Exception:
                        extra_obj = None
                
            svc_name = svc.get('name', 'Unknown Item')
            if not service_obj and not extra_obj and svc_name:
                clean_name = svc_name.strip()
                base_name = clean_name.split('(')[0].strip()
                service_obj = Service.objects.filter(name__iexact=base_name, is_deleted=False).first()
                if not service_obj:
                    company_obj = invoice.branch.company if invoice.branch else None
                    extra_obj = Extra.objects.filter(
                        Q(company=company_obj) | Q(company__isnull=True),
                        name__iexact=base_name,
                        is_deleted=False
                    ).first()

            qty_val = Decimal(str(svc.get('qty', 1)))
            rate_val = Decimal(str(svc.get('rate', 0)))
            disc_val = Decimal(str(svc.get('discount', 0)))
            net_val = (rate_val * qty_val) - disc_val

            item_kwargs = {
                'invoice': invoice,
                'service': service_obj,
                'service_name': svc_name,
                'qty': qty_val,
                'rate': rate_val,
                'discount': disc_val,  # per-item scheme/manual discount
                'net_taxable_amount': net_val,
                'creator': user,
                'auto_id': get_auto_id(InvoiceItem),
            }
            if hasattr(InvoiceItem, 'extra') and extra_obj:
                item_kwargs['extra'] = extra_obj
            remark_val = svc.get('remark') or svc.get('remarks')
            if remark_val:
                clean_remark = str(remark_val).strip()
                item_kwargs['remarks'] = clean_remark
                if is_extra_flag or extra_obj:
                    _save_extra_remark(invoice.branch.company if invoice.branch else None, clean_remark, user=user)

            item = InvoiceItem.objects.create(**item_kwargs)

            # ── Save category-specific service detail (oil/tyre/alignment) ───
            svc_detail = svc.get('service_detail')
            if svc_detail:
                _save_invoice_service_detail(item, svc_detail, invoice, vehicle, user)

        # Process Stock Items (Trading / Operational)
        from client_management.models import Stock
        for t in trading_items_list:
            stock_id = t.get('id')
            stock_obj = Stock.objects.filter(id=stock_id).first() if stock_id else None
            is_op = bool(t.get('is_operational', False))
            
            t_qty = Decimal(str(t.get('qty', 1)))
            if is_op:
                t_rate = Decimal('0.00')
                t_disc = Decimal('0.00')
                t_net = Decimal('0.00')
            else:
                t_rate = Decimal(str(t.get('rate', 0)))
                t_disc = Decimal(str(t.get('discount', 0)))
                t_net = (t_rate * t_qty) - t_disc

            t_remarks = (t.get('remarks') or t.get('remark') or '').strip()
            t_tax_mode = (t.get('tax_mode') or '').strip().lower()
            if t_tax_mode not in ('none', 'exclusive', 'inclusive'):
                t_tax_mode = 'exclusive' if bool(t.get('apply_tax', False)) else 'none'
            if is_op:
                t_tax_mode = 'none'
            t_apply_tax = t_tax_mode in ('exclusive', 'inclusive')

            item = InvoiceItem.objects.create(
                invoice=invoice,
                stock_item=stock_obj,
                service_name=t.get('item_name') or (stock_obj.item_name if stock_obj else 'Stock Item'),
                qty=t_qty,
                rate=t_rate,
                discount=t_disc,
                net_taxable_amount=t_net,
                is_operational=is_op,
                apply_tax=t_apply_tax,
                tax_mode=t_tax_mode,
                remarks=t_remarks or None,
                creator=user,
                auto_id=get_auto_id(InvoiceItem)
            )

            # Decrement Stock Inventory Quantity
            if stock_obj and t_qty > 0:
                allow_neg = bool(getattr(getattr(invoice.branch, 'invoice_customisation', None), 'allow_negative_stock', False))
                new_qty = Decimal(str(stock_obj.quantity or 0)) - t_qty
                stock_obj.quantity = new_qty if allow_neg else max(Decimal('0'), new_qty)
                stock_obj.save(update_fields=['quantity'])


        # Create scheduled ReminderPlan entries
        from booking_management.utils import create_reminder_plans_for_invoice
        import logging as _logging
        _reminder_logger = _logging.getLogger(__name__)
        try:
            custom_reminders = data.get('reminders') or data.get('custom_reminders')
            _reminder_logger.info(f"[Reminder] Invoice {invoice.invoice_number} | custom_reminders payload: {custom_reminders}")
            create_reminder_plans_for_invoice(invoice, custom_reminders=custom_reminders)
            _reminder_logger.info(f"[Reminder] Reminder plans created for invoice {invoice.invoice_number}")
        except Exception as e:
            import traceback
            _reminder_logger.error(f"[Reminder] Error creating reminder plans for {invoice.invoice_number}: {e}\n{traceback.format_exc()}")
            
        booking_id = data.get('booking_id')
        if booking_id:
            from booking_management.models import Booking
            try:
                booking = Booking.objects.get(id=booking_id)
                booking.status = Booking.STATUS_COMPLETED
                booking.save()
                
                # Trigger ready alert automatically on completion
                import threading
                from booking_management.api_views import send_booking_ready_alert_background
                threading.Thread(
                    target=send_booking_ready_alert_background,
                    args=(str(booking.id),),
                    daemon=True
                ).start()
            except Booking.DoesNotExist:
                pass
            
        # Check branch invoice customisation for WhatsApp auto-send
        customisation = getattr(invoice.branch, 'invoice_customisation', None) if invoice.branch_id else None
        customisation_wa_enabled = customisation.send_invoice_via_whatsapp if customisation else False

        whatsapp_triggered = False
        from booking_management.api_views import company_has_whatsapp_setting
        whatsapp_company = (invoice.branch.company if invoice.branch_id else None) or (invoice.customer.company if invoice.customer_id else None)
        whatsapp_setting_enabled = company_has_whatsapp_setting(whatsapp_company)

        # Obey explicit per-invoice toggle from app; fall back to branch customisation when omitted
        if 'send_whatsapp' in data and data.get('send_whatsapp') is not None:
            raw_send_wa = data.get('send_whatsapp')
            if isinstance(raw_send_wa, str):
                should_send_whatsapp = raw_send_wa.strip().lower() in ('true', '1', 'yes', 'on')
            else:
                should_send_whatsapp = bool(raw_send_wa)
        else:
            should_send_whatsapp = customisation_wa_enabled

        if should_send_whatsapp and whatsapp_setting_enabled:
            import threading
            base_url = request.build_absolute_uri('/')
            _wa_thread = threading.Thread(
                target=send_invoice_whatsapp_background,
                args=(invoice.id, base_url),
                daemon=False
            )
            _wa_thread.start()
            whatsapp_triggered = True
            
        _b_obj = invoice.branch
        _c_obj = (_b_obj.company if _b_obj else None)
        _logo_f = (_b_obj.logo if (_b_obj and _b_obj.logo) else None) or (_c_obj.logo_color if _c_obj else None)
        _seal_f = (_b_obj.seal if (_b_obj and getattr(_b_obj, 'seal', None)) else None) or (_c_obj.company_seal if _c_obj and getattr(_c_obj, 'company_seal', None) else None)
        company_logo = request.build_absolute_uri(_logo_f.url) if _logo_f else ''
        company_seal = request.build_absolute_uri(_seal_f.url) if _seal_f else ''
        branch_logo = request.build_absolute_uri(_b_obj.logo.url) if _b_obj and _b_obj.logo else ''
        company_trn = (invoice.branch.gst_number if invoice.branch and invoice.branch.gst_number else (invoice.branch.company.gst_number or invoice.branch.company.tin_pan_no if invoice.branch and invoice.branch.company else '')) or ''

        from finance_management.models import Receipt
        receipt_obj = invoice.receipts.filter(is_deleted=False).order_by('-date_added').first()
        payment_mode = (
            dict(Receipt.PAYMENT_CHOICES).get(receipt_obj.payment_mode, receipt_obj.payment_mode.replace('_', ' ').title())
            if receipt_obj
            else ('Credit' if invoice.invoice_type == 'creditinvoice' else 'Cash')
        )

        return JsonResponse({
            'success': True,
            'message': 'Invoice created successfully',
            'invoice_id': str(invoice.id),
            'invoice_number': invoice.invoice_number,
            'company_logo': company_logo,
            'company_seal': company_seal,
            'branch_logo': branch_logo,
            'supervisor_signature_url': request.build_absolute_uri(invoice.supervisor_signature.url) if getattr(invoice, 'supervisor_signature', None) else '',
            'customer_signature_url': request.build_absolute_uri(invoice.customer_signature.url) if getattr(invoice, 'customer_signature', None) else '',
            'branch': invoice.branch.name if invoice.branch else '',
            'branch_address': invoice.branch.address if invoice.branch and hasattr(invoice.branch, 'address') else '',
            'branch_phone': invoice.branch.phone if invoice.branch and hasattr(invoice.branch, 'phone') else '',
            'branch_email': invoice.branch.email if invoice.branch and hasattr(invoice.branch, 'email') else '',
            'branch_gst': invoice.branch.gst_number if invoice.branch and hasattr(invoice.branch, 'gst_number') else '',
            'company_trn': company_trn,
            'payment_mode': payment_mode,
            'whatsapp_triggered': whatsapp_triggered,
        })
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_update_invoice(request):
    """
    Mobile + Web API: Update/Edit an existing invoice.
    """
    import json
    from decimal import Decimal
    from django.db import transaction

    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    from client_management.permissions import user_has_permission
    if not user_has_permission(user, 'bill', 'edit'):
        return JsonResponse({'success': False, 'message': 'Permission denied to edit invoice'}, status=403)

    try:
        data = json.loads(request.body)
        invoice_id = data.get('invoice_id') or data.get('id')
        if not invoice_id:
            return JsonResponse({'success': False, 'message': 'invoice_id is required'}, status=400)

        with transaction.atomic():
            invoice = Invoice.objects.select_for_update().get(id=invoice_id, is_deleted=False)

            role = user.profile.role.name if hasattr(user, 'profile') and user.profile.role else None
            if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
                if invoice.branch != user.managed_branch:
                    return JsonResponse({'success': False, 'message': 'Access denied'}, status=403)
            elif role == 'COMPANY_ADMIN' and hasattr(user.profile, 'company') and user.profile.company:
                if invoice.branch.company != user.profile.company:
                    return JsonResponse({'success': False, 'message': 'Access denied'}, status=403)

            # Restore stock for existing stock items on this invoice
            for old_item in invoice.items.filter(stock_item__isnull=False):
                if old_item.stock_item and old_item.qty > 0:
                    stock_obj = old_item.stock_item
                    stock_obj.quantity = (stock_obj.quantity or 0) + old_item.qty
                    stock_obj.save(update_fields=['quantity'])

            # Delete existing items
            invoice.items.all().delete()

            # Update main invoice fields
            from decimal import Decimal, ROUND_HALF_UP
            def _round2(v):
                try:
                    return Decimal(str(v or 0)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                except Exception:
                    return Decimal('0.00')

            subtotal_val = _round2(data.get('subtotal', 0))
            discount_val = _round2(data.get('discount', 0))
            tax_val = _round2(data.get('tax_amount', 0))
            total_val = _round2(data.get('total', 0))
            amt_collected_val = _round2(data.get('amount_collected', 0))
            inv_type = 'cashinvoice' if amt_collected_val >= total_val else 'creditinvoice'
            remarks_text = (data.get('remarks') or '').strip() or None

            invoice.subtotal = subtotal_val
            invoice.discount = discount_val
            invoice.tax_amount = tax_val
            invoice.total = total_val
            invoice.amount_collected = amt_collected_val
            invoice.invoice_type = inv_type
            invoice.remarks = remarks_text
            if 'show_warranty_in_pdf' in data:
                invoice.show_warranty_in_pdf = bool(data.get('show_warranty_in_pdf'))
            invoice.updater = user

            inv_date_str = data.get('date') or data.get('invoice_date')
            if inv_date_str:
                try:
                    from datetime import datetime as _dt_parse
                    parsed_date = _dt_parse.strptime(str(inv_date_str), '%Y-%m-%d').date()
                    invoice.date = parsed_date
                except Exception:
                    pass

            invoice.save()
            _save_invoice_signatures_from_payload(invoice, data)

            # Update assigned staff members
            staff_ids = data.get('staff_ids') or data.get('staffs') or []
            if isinstance(staff_ids, list):
                from client_management.models import Staff
                clean_ids = [s.get('id') if isinstance(s, dict) else str(s) for s in staff_ids if s]
                if clean_ids:
                    staff_objs = Staff.objects.filter(id__in=clean_ids, is_deleted=False)
                    invoice.assigned_staffs.set(staff_objs)
                else:
                    invoice.assigned_staffs.clear()

            # Update or Create Receipt
            from finance_management.models import Receipt
            if amt_collected_val > 0:
                receipt = Receipt.objects.filter(invoice=invoice, is_deleted=False).first()
                if receipt:
                    receipt.amount = amt_collected_val
                    receipt.payment_mode = data.get('payment_mode') or receipt.payment_mode or 'cash'
                    if remarks_text:
                        receipt.remarks = remarks_text
                    receipt.save()
                else:
                    receipt_auto_id = get_auto_id(Receipt)
                    receipt_number = f"RCPT-{str(receipt_auto_id).zfill(5)}"
                    Receipt.objects.create(
                        auto_id=receipt_auto_id,
                        creator=user,
                        receipt_number=receipt_number,
                        invoice=invoice,
                        amount=amt_collected_val,
                        payment_mode=data.get('payment_mode') or 'cash',
                        remarks=remarks_text or 'Invoice time collection'
                    )

            # Re-create Services & Items
            services_list = data.get('services', [])
            trading_items_list = data.get('trading_items', [])
            if not services_list and not trading_items_list and (data.get('extras') or data.get('items')):
                services_list = data.get('extras') or data.get('items')

            for svc in services_list:
                from service_management.models import Service
                from client_management.models import Extra
                svc_id = svc.get('id')
                service_obj = None
                extra_obj = None
                is_extra_flag = bool(svc.get('is_extra'))
                extra_id_val = svc.get('extra_id')

                if is_extra_flag or extra_id_val:
                    try:
                        extra_obj = Extra.objects.filter(id=extra_id_val or svc_id).first()
                    except Exception:
                        extra_obj = None
                elif svc_id:
                    try:
                        service_obj = Service.objects.get(id=svc_id)
                    except Exception:
                        service_obj = None
                    if not service_obj:
                        try:
                            extra_obj = Extra.objects.filter(id=svc_id).first()
                        except Exception:
                            extra_obj = None

                svc_name = svc.get('name', 'Unknown Item')
                if not service_obj and not extra_obj and svc_name:
                    clean_name = svc_name.strip()
                    base_name = clean_name.split('(')[0].strip()
                    service_obj = Service.objects.filter(name__iexact=base_name, is_deleted=False).first()
                    if not service_obj:
                        company_obj = invoice.branch.company if invoice.branch else None
                        extra_obj = Extra.objects.filter(
                            Q(company=company_obj) | Q(company__isnull=True),
                            name__iexact=base_name,
                            is_deleted=False
                        ).first()

                qty_val = Decimal(str(svc.get('qty', 1)))
                rate_val = Decimal(str(svc.get('rate', 0)))
                disc_val = Decimal(str(svc.get('discount', 0)))
                net_val = (rate_val * qty_val) - disc_val

                item_kwargs = {
                    'invoice': invoice,
                    'service': service_obj,
                    'service_name': svc_name,
                    'qty': qty_val,
                    'rate': rate_val,
                    'discount': disc_val,
                    'net_taxable_amount': net_val,
                    'creator': user,
                    'auto_id': get_auto_id(InvoiceItem),
                }
                if hasattr(InvoiceItem, 'extra') and extra_obj:
                    item_kwargs['extra'] = extra_obj
                remark_val = svc.get('remark') or svc.get('remarks')
                if remark_val:
                    clean_remark = str(remark_val).strip()
                    item_kwargs['remarks'] = clean_remark
                    if is_extra_flag or extra_obj:
                        _save_extra_remark(invoice.branch.company if invoice.branch else None, clean_remark, user=user)

                item = InvoiceItem.objects.create(**item_kwargs)

                svc_detail = svc.get('service_detail')
                if svc_detail:
                    _save_invoice_service_detail(item, svc_detail, invoice, invoice.vehicle, user)

            # Process Trading / Stock Items
            from client_management.models import Stock
            for t in trading_items_list:
                stock_id = t.get('id')
                stock_obj = Stock.objects.filter(id=stock_id).first() if stock_id else None
                is_op = bool(t.get('is_operational', False))

                t_qty = Decimal(str(t.get('qty', 1)))
                if is_op:
                    t_rate = Decimal('0.00')
                    t_disc = Decimal('0.00')
                    t_net = Decimal('0.00')
                else:
                    t_rate = Decimal(str(t.get('rate', 0)))
                    t_disc = Decimal(str(t.get('discount', 0)))
                    t_net = (t_rate * t_qty) - t_disc

                t_remarks = (t.get('remarks') or t.get('remark') or '').strip()
                t_tax_mode = (t.get('tax_mode') or '').strip().lower()
                if t_tax_mode not in ('none', 'exclusive', 'inclusive'):
                    t_tax_mode = 'exclusive' if bool(t.get('apply_tax', False)) else 'none'
                if is_op:
                    t_tax_mode = 'none'
                t_apply_tax = t_tax_mode in ('exclusive', 'inclusive')

                item = InvoiceItem.objects.create(
                    invoice=invoice,
                    stock_item=stock_obj,
                    service_name=t.get('item_name') or (stock_obj.item_name if stock_obj else 'Stock Item'),
                    qty=t_qty,
                    rate=t_rate,
                    discount=t_disc,
                    net_taxable_amount=t_net,
                    is_operational=is_op,
                    apply_tax=t_apply_tax,
                    tax_mode=t_tax_mode,
                    remarks=t_remarks or None,
                    creator=user,
                    auto_id=get_auto_id(InvoiceItem)
                )

                if stock_obj and t_qty > 0:
                    allow_neg = bool(getattr(getattr(invoice.branch, 'invoice_customisation', None), 'allow_negative_stock', False))
                    new_qty = Decimal(str(stock_obj.quantity or 0)) - t_qty
                    stock_obj.quantity = new_qty if allow_neg else max(Decimal('0'), new_qty)
                    stock_obj.save(update_fields=['quantity'])

            # Update scheduled ReminderPlan entries
            from booking_management.utils import create_reminder_plans_for_invoice
            import logging as _logging
            _reminder_logger = _logging.getLogger(__name__)
            try:
                custom_reminders = data.get('reminders') or data.get('custom_reminders')
                if custom_reminders is not None or data.get('reminders_enabled'):
                    invoice.reminder_plans.filter(is_sent=False).delete()
                    create_reminder_plans_for_invoice(invoice, custom_reminders=custom_reminders)
                    _reminder_logger.info(f"[Reminder] Reminder plans updated for invoice {invoice.invoice_number}")
            except Exception as e:
                import traceback
                _reminder_logger.error(f"[Reminder] Error updating reminder plans for {invoice.invoice_number}: {e}\n{traceback.format_exc()}")

            _b_obj = invoice.branch
            _c_obj = (_b_obj.company if _b_obj else None)
            _logo_f = (_b_obj.logo if (_b_obj and _b_obj.logo) else None) or (_c_obj.logo_color if _c_obj else None)
            _seal_f = (_b_obj.seal if (_b_obj and getattr(_b_obj, 'seal', None)) else None) or (_c_obj.company_seal if _c_obj and getattr(_c_obj, 'company_seal', None) else None)
            company_logo = request.build_absolute_uri(_logo_f.url) if _logo_f else ''
            company_seal = request.build_absolute_uri(_seal_f.url) if _seal_f else ''
            branch_logo = request.build_absolute_uri(_b_obj.logo.url) if _b_obj and _b_obj.logo else ''
            company_trn = (invoice.branch.gst_number if invoice.branch and invoice.branch.gst_number else (invoice.branch.company.gst_number or invoice.branch.company.tin_pan_no if invoice.branch and invoice.branch.company else '')) or ''

            from finance_management.models import Receipt
            receipt_obj = invoice.receipts.filter(is_deleted=False).order_by('-date_added').first()
            payment_mode = (
                dict(Receipt.PAYMENT_CHOICES).get(receipt_obj.payment_mode, receipt_obj.payment_mode.replace('_', ' ').title())
                if receipt_obj
                else ('Credit' if invoice.invoice_type == 'creditinvoice' else 'Cash')
            )

        # Regenerate invoice PDF file with newly updated items and totals
        pdf_url = ''
        try:
            from finance_management.views import generate_invoice_pdf_file
            base_url = request.build_absolute_uri('/')
            if not base_url or '127.0.0.1' in base_url or 'localhost' in base_url:
                base_url = 'http://68.183.94.11:78'
            pdf_url = generate_invoice_pdf_file(invoice, base_url)
        except Exception as pdf_err:
            import logging
            logging.getLogger(__name__).warning(f"Could not regenerate invoice PDF on update: {pdf_err}")

        return JsonResponse({
            'success': True,
            'message': 'Invoice updated successfully',
            'invoice_id': str(invoice.id),
            'invoice_number': invoice.invoice_number,
            'pdf_url': pdf_url,
            'company_logo': company_logo,
            'company_seal': company_seal,
            'branch_logo': branch_logo,
            'supervisor_signature_url': request.build_absolute_uri(invoice.supervisor_signature.url) if getattr(invoice, 'supervisor_signature', None) else '',
            'customer_signature_url': request.build_absolute_uri(invoice.customer_signature.url) if getattr(invoice, 'customer_signature', None) else '',
            'branch': invoice.branch.name if invoice.branch else '',
            'branch_address': invoice.branch.address if invoice.branch and hasattr(invoice.branch, 'address') else '',
            'branch_phone': invoice.branch.phone if invoice.branch and hasattr(invoice.branch, 'phone') else '',
            'branch_email': invoice.branch.email if invoice.branch and hasattr(invoice.branch, 'email') else '',
            'branch_gst': invoice.branch.gst_number if invoice.branch and hasattr(invoice.branch, 'gst_number') else '',
            'company_trn': company_trn,
            'payment_mode': payment_mode,
        })

    except Invoice.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Invoice not found'}, status=404)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_send_invoice_whatsapp(request):
    """Trigger WhatsApp invoice message manually for a given invoice_id."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        import json
        data = json.loads(request.body)
        invoice_id = data.get('invoice_id', '')

        from finance_management.models import Invoice
        try:
            invoice = Invoice.objects.get(id=invoice_id)
        except Invoice.DoesNotExist:
            return JsonResponse({'success': False, 'message': 'Invoice not found'}, status=404)

        from client_management.models import WhatsAppSetting
        company = invoice.branch.company if invoice.branch else None
        setting = None
        if company:
            setting = WhatsAppSetting.objects.filter(company=company, is_deleted=False).first()

        has_api = bool(setting and setting.username and setting.password)

        clean_no = str(invoice.invoice_number).replace('/', '_')
        base_url = request.build_absolute_uri('/')
        if not base_url or '127.0.0.1' in base_url or 'localhost' in base_url:
            base_url = 'http://68.183.94.11:78'
        pdf_url = f"{base_url.rstrip('/')}/media/invoices/invoice-{clean_no}.pdf"
        phone = (invoice.customer.whatsapp_number or invoice.customer.phone or '') if invoice.customer else ''

        if has_api:
            # Trigger background task
            import threading
            threading.Thread(
                target=send_invoice_whatsapp_background,
                args=(invoice.id, base_url),
                daemon=True
            ).start()

            return JsonResponse({
                'success': True,
                'action': 'auto',
                'has_api': True,
                'message': f'Invoice PDF sent successfully via WhatsApp API to {phone}',
                'pdf_url': pdf_url,
                'phone': phone,
                'customer_name': invoice.customer.name if invoice.customer else '',
                'invoice_number': invoice.invoice_number
            })
        else:
            return JsonResponse({
                'success': True,
                'action': 'manual',
                'has_api': False,
                'message': 'WhatsApp API is not configured. Use manual PDF sharing.',
                'pdf_url': pdf_url,
                'phone': phone,
                'customer_name': invoice.customer.name if invoice.customer else '',
                'invoice_number': invoice.invoice_number
            })

    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_vehicle_search_list(request):
    """Partial vehicle number search — returns a list of matching vehicles (for auto-suggest)."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = _get_api_or_session_user(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    query = request.GET.get('q', '').strip().upper()
    if not query or len(query) < 2:
        return JsonResponse({'success': True, 'vehicles': []})

    branch_id = (request.GET.get('branch_id') or '').strip()
    company = _resolve_user_company(user, branch_id=branch_id)
    role_name = getattr(getattr(getattr(user, 'profile', None), 'role', None), 'name', None)

    from django.db.models.functions import Replace
    from django.db.models import Value

    clean_query = query.replace(' ', '').replace('-', '')

    vehicles_qs = CustomerVehicle.objects.annotate(
        clean_vnum=Replace(Replace('vehicle_number', Value(' '), Value('')), Value('-'), Value(''))
    ).filter(
        is_deleted=False,
        customer__is_deleted=False,
    ).select_related('customer', 'customer__branch', 'vehicle_type_model', 'vehicle_type_model__vehicle_type')

    include_customer = request.GET.get('include_customer') in ('1', 'true', 'True')
    if include_customer:
        vehicles_qs = vehicles_qs.filter(
            Q(clean_vnum__icontains=clean_query)
            | Q(customer__name__icontains=query)
            | Q(customer__phone__icontains=clean_query)
        )
    else:
        vehicles_qs = vehicles_qs.filter(clean_vnum__icontains=clean_query)

    if company:
        vehicles_qs = vehicles_qs.filter(customer__company=company)
    elif role_name != 'SUPER_ADMIN' and not user.is_superuser:
        return JsonResponse({'success': True, 'vehicles': []})

    if role_name == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
        vehicles_qs = vehicles_qs.filter(customer__branch=user.managed_branch)

    results = []
    for v in vehicles_qs[:20]:  # limit to 20 suggestions
        results.append({
            'vehicle_id': str(v.id),
            'customer_id': str(v.customer_id) if v.customer_id else '',
            'vehicle_number': v.vehicle_number,
            'customer_name': v.customer.name if v.customer else '',
            'customer_phone': v.customer.phone if v.customer else '',
            'vehicle_model': v.vehicle_type_model.name if v.vehicle_type_model else '',
            'branch_name': v.customer.branch.name if (v.customer and v.customer.branch) else '',
        })

    return JsonResponse({'success': True, 'vehicles': results})


@csrf_exempt
def api_vehicle_search(request):
    """Search a vehicle by its number and return owner + visit + scheme info."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    vehicle_number = request.GET.get('vehicle_number', '').strip().upper()
    if not vehicle_number:
        return JsonResponse({'success': False, 'message': 'vehicle_number is required'}, status=400)

    company = user.profile.company

    from django.db.models.functions import Replace
    from django.db.models import Value

    clean_query = vehicle_number.replace(' ', '')

    # Scope vehicles to the company's customers with space-insensitive match
    vehicles = CustomerVehicle.objects.annotate(
        clean_vehicle_number=Replace('vehicle_number', Value(' '), Value(''))
    ).filter(
        clean_vehicle_number__iexact=clean_query,
        customer__company=company,
        is_deleted=False,
    ).select_related('customer', 'customer__customer_type', 'customer__branch', 'vehicle_type_model', 'vehicle_type_model__vehicle_type')

    # Branch admin: only their branch
    if user.profile.role.name == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        vehicles = vehicles.filter(customer__branch=user.managed_branch)

    vehicle = vehicles.first()
    if not vehicle:
        return JsonResponse({'success': False, 'message': 'Vehicle not found'}, status=404)

    customer = vehicle.customer
    today = timezone.now().date()

    # Scheme eligibility
    from finance_management.models import Invoice
    scheme_name = None
    paid_visits = 0
    free_visits = 0
    visits_count = Invoice.objects.filter(vehicle=vehicle, is_deleted=False).count()
    is_eligible = False

    if customer.branch and customer.branch.scheme_types.exists() and customer.customer_type and vehicle.vehicle_type_model and vehicle.vehicle_type_model.vehicle_type:
        scheme = Scheme.objects.filter(
            company=company,
            start_date__lte=today,
            end_date__gte=today,
            customer_types=customer.customer_type,
            vehicle_types=vehicle.vehicle_type_model.vehicle_type,
            is_deleted=False
        ).first()

        if scheme:
            scheme_name = scheme.name
            paid_visits = scheme.paid_visits or 0
            free_visits = scheme.free_visits or 0
            if paid_visits > 0 and visits_count >= paid_visits:
                is_eligible = True

    return JsonResponse({
        'success': True,
        'vehicle': {
            'id': str(vehicle.id),
            'number': vehicle.vehicle_number,
            'model': vehicle.vehicle_type_model.name if vehicle.vehicle_type_model else 'Unknown',
            'vehicle_type': vehicle.vehicle_type_model.vehicle_type.name if vehicle.vehicle_type_model and vehicle.vehicle_type_model.vehicle_type else '',
            'emission_standard': (vehicle.emission_standard.name if vehicle.emission_standard else (vehicle.vehicle_type_model.emission_standard.name if vehicle.vehicle_type_model and vehicle.vehicle_type_model.emission_standard else '')),
            'current_odometer_km': vehicle.current_odometer_km,
            'next_oil_change_km': vehicle.next_oil_change_km,
            'next_tyre_change_km': vehicle.next_tyre_change_km,
            'next_alignment_km': vehicle.next_alignment_km,
            'last_oil_change_date': str(vehicle.last_oil_change_date) if vehicle.last_oil_change_date else None,
            'last_tyre_change_date': str(vehicle.last_tyre_change_date) if vehicle.last_tyre_change_date else None,
            'last_alignment_date': str(vehicle.last_alignment_date) if vehicle.last_alignment_date else None,
        },
        'customer': {
            'id': str(customer.id),
            'name': customer.name,
            'phone': customer.phone,
            'whatsapp': customer.whatsapp_number or '',
            'email': customer.email or '',
            'address': customer.address or '',
            'type': customer.customer_type.name if customer.customer_type else 'Regular',
            'tax_number': customer.tax_number or '',
            'tin_number': customer.tin_number or '',
            'pan_number': customer.pan_number or '',
            'branch': customer.branch.name if customer.branch else '',
        },
        'visits': {
            'total_visits': visits_count,
            'scheme_name': scheme_name,
            'paid_visits': paid_visits,
            'free_visits': free_visits,
            'is_eligible': is_eligible,
        }
    })



def _build_company_stock_items_payload(company):
    """Build stock_items payload with effective selling rate for a company in 2 queries."""
    from .models import Stock
    from master.models import PurchaseInvoiceItem

    stock_items_qs = (
        Stock.objects.filter(company=company, is_deleted=False)
        if company else Stock.objects.none()
    )
    stock_items_list = list(stock_items_qs.select_related('group', 'sub_group').order_by('item_name'))
    latest_purchases = {}
    if company and stock_items_list:
        pi_items = PurchaseInvoiceItem.objects.filter(
            stock_item__company=company, is_deleted=False
        ).order_by('date_added').values_list('stock_item_id', 'rate')
        for s_id, r in pi_items:
            latest_purchases[s_id] = float(r or 0.0)

    stock_items_data = []
    for s in stock_items_list:
        purchase_price = latest_purchases.get(s.id, 0.0) or float(getattr(s, 'purchase_rate', 0.0) or 0.0)
        profit_margin = float(s.profit_margin_percent or 0.0)
        calculated_rate = s.get_effective_selling_rate(purchase_price)
        stock_items_data.append({
            'id': str(s.id),
            'item_name': s.item_name,
            'brand': s.brand or '',
            'group_id': str(s.group.id) if s.group else '',
            'group_name': s.group.name if s.group else '',
            'sub_group_id': str(s.sub_group.id) if s.sub_group else '',
            'sub_group_name': s.sub_group.name if s.sub_group else '',
            'unit': s.get_unit_display() if hasattr(s, 'get_unit_display') else (s.unit or ''),
            'unit_name': s.unit or 'Pcs',
            'quantity': float(s.quantity or 0.0),
            'purchase_price': purchase_price,
            'profit_margin_percent': profit_margin,
            'is_trading': s.is_trading,
            'is_operational': s.is_operational,
            'product_code': s.product_code or '',
            'part_number': s.part_number or '',
            'alternate_part_number': s.alternate_part_number or '',
            'rate': calculated_rate,
        })
    return stock_items_data


@csrf_exempt
def api_get_form_data(request):
    """Returns customer types and vehicle hierarchy data for the add-customer form (or lightweight stock data for mode=invoice)."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    company = getattr(user.profile, 'company', None) if hasattr(user, 'profile') else None

    from master.models import VehicleTypeModel, VehicleType, VehicleColor, VehicleBrandModel, OilBrand, OilGrade
    from .models import CustomerType, Branch

    # --- Branch resolution (shared by invoice & full form-data modes) ---
    role = user.profile.role.name if user.profile.role else None
    branch = None
    branch_id_param = request.GET.get('branch_id') or request.GET.get('branch')
    if branch_id_param:
        branch = Branch.objects.select_related('invoice_customisation').filter(id=branch_id_param, is_deleted=False).first()
    elif role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        branch = Branch.objects.select_related('invoice_customisation').filter(id=user.managed_branch.id).first()
    elif company:
        branch = Branch.objects.select_related('invoice_customisation').filter(company=company, is_deleted=False).first()

    mode = (request.GET.get('mode') or '').strip().lower()
    if mode == 'invoice':
        stock_items_data = _build_company_stock_items_payload(company)
        branch_cust = getattr(branch, 'invoice_customisation', None) if branch else None
        return JsonResponse({
            'success': True,
            'is_tax_inclusive': bool(getattr(company, 'is_tax_inclusive', False)) if company else False,
            'stock_items': stock_items_data,
            'allow_negative_stock': bool(getattr(branch_cust, 'allow_negative_stock', False)) if branch_cust else False,
            'enable_custom_final_total': bool(getattr(branch_cust, 'enable_custom_final_total', False)) if branch_cust else False,
        })

    customer_types = CustomerType.objects.filter(is_deleted=False).exclude(name__icontains='Workshop').order_by('auto_id')

    if branch and branch.enabled_vehicle_types.exists():
        vehicle_types_qs = branch.enabled_vehicle_types.filter(is_active=True, is_deleted=False).order_by('name')
    else:
        vehicle_types_qs = VehicleType.objects.filter(is_active=True, is_deleted=False).order_by('name')

    # --- Vehicle Segments (per vehicle type) ---
    vehicle_type_models_qs = VehicleTypeModel.objects.filter(
        vehicle_type__in=vehicle_types_qs, is_active=True, is_deleted=False, vehicle_type__is_deleted=False
    )
    if company:
        vehicle_type_models_qs = vehicle_type_models_qs.filter(
            Q(company=company) | Q(company__isnull=True)
        ).exclude(disabled_companies=company)
    else:
        vehicle_type_models_qs = vehicle_type_models_qs.filter(company__isnull=True)

    if branch and branch.enabled_vehicle_segments.exists():
        vehicle_type_models_qs = vehicle_type_models_qs.filter(id__in=branch.enabled_vehicle_segments.values_list('id', flat=True))

    vehicle_type_models_qs = vehicle_type_models_qs.select_related('vehicle_type').order_by('vehicle_type__name', 'name')

    # Only include vehicle types that have at least one active/enabled segment for this branch/company
    enabled_vtype_ids = vehicle_type_models_qs.values_list('vehicle_type_id', flat=True).distinct()
    vehicle_types_qs = vehicle_types_qs.filter(id__in=enabled_vtype_ids).order_by('name')

    # --- Brand Models (per segment) ---
    brand_models_qs = VehicleBrandModel.objects.filter(
        vehicle_type_model__in=vehicle_type_models_qs, is_active=True, is_deleted=False
    ).select_related('vehicle_type_model', 'make').order_by('vehicle_type_model__name', 'name')

    # --- Makes ---
    from master.models import VehicleMake
    makes_qs = VehicleMake.objects.filter(is_active=True, is_deleted=False).order_by('name')

    # --- Colors ---
    colors_qs = VehicleColor.objects.filter(is_deleted=False).order_by('name')

    legacy_vehicle_models = []
    for vm in vehicle_type_models_qs.select_related('emission_standard'):
        validity = 12
        std_name = ''
        if vm.emission_standard:
            validity = vm.emission_standard.validity_months
            std_name = vm.emission_standard.name
        else:
            name_upper = (vm.name or '').upper()
            bs3_keywords = ['BS-1', 'BS-2', 'BS-3', 'BS 1', 'BS 2', 'BS 3', 'BS1', 'BS2', 'BS3', 'BS -1', 'BS -2', 'BS -3']
            if any(k in name_upper for k in bs3_keywords):
                validity = 6
                std_name = 'BS-3 or Older'
            else:
                std_name = 'BS-4 or Newer'

        legacy_vehicle_models.append({
            'id': str(vm.id),
            'name': vm.name,
            'vehicle_type': vm.vehicle_type.name,
            'vehicle_type_id': str(vm.vehicle_type.id),
            'smoke_test_validity_months': validity,
            'emission_standard_name': std_name,
        })
    stock_items_data = _build_company_stock_items_payload(company)

    branches_qs = Branch.objects.filter(is_deleted=False)
    if company:
        branches_qs = branches_qs.filter(company=company)
    branches_data = [{'id': str(b.id), 'name': b.name} for b in branches_qs]

    from .models import WhatsAppTemplate
    templates_qs = WhatsAppTemplate.objects.filter(is_deleted=False)
    if company:
        templates_qs = templates_qs.filter(company=company)
    whatsapp_templates = [{'id': str(t.id), 'name': t.template_name} for t in templates_qs.order_by('template_name')]
    default_template_names = ['servicesreminder', 'reminderservice', 'servicereminder', 'batteryservice', 'wheelbalancing', 'smoketest', 'oilservice', 'tyreservice']
    for dt in default_template_names:
        if not any(t['name'] == dt for t in whatsapp_templates):
            whatsapp_templates.append({'id': dt, 'name': dt})

    from master.models import EmissionStandard, State
    emission_standards_qs = EmissionStandard.objects.filter(is_active=True, is_deleted=False).order_by('validity_months', 'name')
    emission_standards_data = [
        {
            'id': str(es.id),
            'name': es.name,
            'fuel_type': es.fuel_type,
            'validity_months': es.validity_months,
        }
        for es in emission_standards_qs
    ]

    return JsonResponse({
        'success': True,
        'is_tax_inclusive': bool(getattr(company, 'is_tax_inclusive', False)) if company else False,
        'customer_types': [{'id': str(ct.id), 'name': ct.name} for ct in customer_types],
        # New hierarchy data
        'vehicle_types': [{'id': str(vt.id), 'name': vt.name} for vt in vehicle_types_qs],
        'vehicle_type_models': legacy_vehicle_models,
        'makes': [{'id': str(mk.id), 'name': mk.name} for mk in makes_qs],
        'brand_models': [
            {
                'id': str(bm.id),
                'name': bm.name,
                'vehicle_type_model_id': str(bm.vehicle_type_model.id),
                'make_id': str(bm.make.id) if bm.make else '',
            }
            for bm in brand_models_qs
        ],
        'colors': [{'id': str(c.id), 'name': c.name} for c in colors_qs],
        'emission_standards': emission_standards_data,
        'states': [{'id': str(s.id), 'name': s.name} for s in State.objects.filter(country_id=company.country_id, is_deleted=False).order_by('name')] if company and company.country_id else [{'id': str(s.id), 'name': s.name} for s in State.objects.filter(is_deleted=False).order_by('name')],
        'fuel_types': [{'id': code, 'name': label} for code, label in CustomerVehicle.FUEL_TYPE_CHOICES],
        'oil_brands': [{'id': str(ob.id), 'name': ob.name} for ob in OilBrand.objects.filter(is_active=True, is_deleted=False).order_by('name')],
        'oil_grades': [{'id': str(og.id), 'name': og.name} for og in OilGrade.objects.filter(is_active=True, is_deleted=False).order_by('name')],
        # Legacy field (still used by other screens)
        'vehicle_models': legacy_vehicle_models,
        'branches': branches_data,
        'stock_items': stock_items_data,
        'allow_negative_stock': bool(getattr(getattr(branch, 'invoice_customisation', None), 'allow_negative_stock', False)),
        'enable_custom_final_total': bool(getattr(getattr(branch, 'invoice_customisation', None), 'enable_custom_final_total', False)),
        'whatsapp_templates': whatsapp_templates,
    })




@csrf_exempt
def api_add_customer(request):
    """Creates a new customer with one or more vehicles."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)

        name = data.get('name', '').strip()
        phone = data.get('phone', '').strip()
        customer_type_id = data.get('customer_type_id')
        vehicles = data.get('vehicles', [])
        customer_category = data.get('customer_category', 'motor').strip() or 'motor'
        if customer_category not in ('motor', 'non_motor'):
            customer_category = 'motor'
        aadhaar_number = data.get('aadhaar_number', '').strip() or None
        dob_str = data.get('date_of_birth', '').strip() or None

        if not name or not phone or not customer_type_id:
            return JsonResponse({'success': False, 'message': 'Name, phone, and customer type are required'}, status=400)
        if not isinstance(vehicles, list):
            vehicles = []

        # Determine branch
        branch = None
        role = user.profile.role.name if user.profile.role else None
        if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
            branch = user.managed_branch
        elif role == 'COMPANY_ADMIN':
            branch_id = data.get('branch_id')
            if branch_id:
                from .models import Branch
                branch = Branch.objects.filter(id=branch_id, is_deleted=False).first()
            else:
                branch = user.profile.company.branches.filter(is_deleted=False).first()

        if not branch:
            return JsonResponse({'success': False, 'message': 'No branch found for this user'}, status=400)

        company = user.profile.company

        if Customer.objects.filter(phone=phone, company=company, is_deleted=False).exists():
            return JsonResponse({'success': False, 'message': 'A customer with this phone number already exists'}, status=400)

        from .models import CustomerType, CustomerVehicle
        from master.models import VehicleTypeModel
        from core.functions import get_auto_id
        from django.db import transaction

        customer_type = CustomerType.objects.filter(id=customer_type_id, is_deleted=False).first()
        if not customer_type:
            return JsonResponse({'success': False, 'message': 'Invalid customer type'}, status=400)

        tax_number = data.get('tax_number', '').strip() or None
        tin_number = data.get('tin_number', '').strip() or None
        pan_number = data.get('pan_number', '').strip() or None

        if customer_type and 'corporate' in customer_type.name.lower():
            if not tax_number:
                return JsonResponse({'success': False, 'message': 'Tax number is required for Corporate customers'}, status=400)

        # Parse date_of_birth if provided
        parsed_dob = None
        if dob_str:
            from datetime import datetime as _dt
            for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y'):
                try:
                    parsed_dob = _dt.strptime(dob_str, fmt).date()
                    break
                except ValueError:
                    pass

        with transaction.atomic():
            customer = Customer.objects.create(
                company=company,
                branch=branch,
                name=name,
                phone=phone,
                customer_type=customer_type,
                customer_category=customer_category,
                aadhaar_number=aadhaar_number,
                date_of_birth=parsed_dob,
                tax_number=tax_number,
                tin_number=tin_number,
                pan_number=pan_number,
                whatsapp_number=data.get('whatsapp_number', '').strip() or None,
                email=data.get('email', '').strip() or None,
                address=data.get('address', '').strip() or None,
                city=data.get('city', '').strip() or None,
                state=data.get('state', '').strip() or None,
                country=data.get('country', '').strip() or None,
                creator=user,
                auto_id=get_auto_id(Customer),
            )

            vehicles_data = []
            for v in vehicles:
                vehicle_number = v.get('vehicle_number', '').strip().upper()
                vehicle_model_id = v.get('vehicle_model_id')
                brand_model_id = v.get('brand_model_id')
                make_id = v.get('make_id')
                color_id = v.get('color_id')
                emission_standard_id = v.get('emission_standard_id')

                from master.models import VehicleBrandModel, VehicleColor, VehicleMake, EmissionStandard
                brand_model = None
                if brand_model_id:
                    brand_model = VehicleBrandModel.objects.filter(id=brand_model_id, is_deleted=False).first()

                make = None
                if make_id:
                    make = VehicleMake.objects.filter(id=make_id, is_deleted=False).first()
                elif brand_model and brand_model.make:
                    make = brand_model.make

                vm = None
                if vehicle_model_id:
                    vm = VehicleTypeModel.objects.filter(id=vehicle_model_id, is_deleted=False).first()
                elif brand_model and brand_model.vehicle_type_model:
                    vm = brand_model.vehicle_type_model

                if not vehicle_number or not vm:
                    continue

                # Optional color
                color = None
                if color_id:
                    color = VehicleColor.objects.filter(id=color_id, is_deleted=False).first()

                # Optional emission standard
                emission_standard = None
                if emission_standard_id:
                    emission_standard = EmissionStandard.objects.filter(id=emission_standard_id, is_deleted=False).first()

                wheel_type = v.get('wheel_type', 'normal_wheel')
                if wheel_type not in ['alloy_wheel', 'normal_wheel']:
                    wheel_type = 'normal_wheel'

                fuel_type = v.get('fuel_type')
                insurance_expiry_date = _parse_optional_insurance_date(v.get('insurance_expiry_date'))

                cv = CustomerVehicle.objects.create(
                    customer=customer,
                    vehicle_type_model=vm,
                    vehicle_type=vm.vehicle_type if vm else None,
                    vehicle_number=vehicle_number,
                    make=make,
                    brand_model=brand_model,
                    color=color,
                    emission_standard=emission_standard,
                    fuel_type=fuel_type,
                    wheel_type=wheel_type,
                    chassis_number=v.get('chassis_number', '').strip() or None,
                    engine_number=v.get('engine_number', '').strip() or None,
                    model_year=v.get('model_year', '').strip() or None,
                    variant_trim=v.get('variant_trim', '').strip() or None,
                    segment=v.get('segment', '').strip() or None,
                    transmission_type=v.get('transmission_type', '').strip() or None,
                    insurance_expiry_date=insurance_expiry_date,
                    creator=user,
                    auto_id=get_auto_id(CustomerVehicle),
                )
                eff_es = cv.emission_standard or (vm.emission_standard if vm else None)
                vehicles_data.append({
                    'id': str(cv.id),
                    'no': cv.vehicle_number,
                    'type': vm.name,
                    'vehicle_type': vm.vehicle_type.name if vm.vehicle_type else '',
                    'make': make.name if make else '',
                    'brand_model': brand_model.name if brand_model else '',
                    'color': color.name if color else '',
                    'fuel_type': cv.fuel_type or '',
                    'fuel_type_display': cv.get_fuel_type_display() if cv.fuel_type else '',
                    'emission_standard_id': str(cv.emission_standard.id) if cv.emission_standard else (str(vm.emission_standard.id) if vm and vm.emission_standard else None),
                    'emission_standard_name': cv.emission_standard.name if cv.emission_standard else (vm.emission_standard.name if vm and vm.emission_standard else ''),
                    'wheel_type': cv.wheel_type or 'normal_wheel',
                    'insurance_expiry_date': cv.insurance_expiry_date.strftime('%Y-%m-%d') if cv.insurance_expiry_date else '',
                })

        # Check WhatsApp settings configuration
        from client_management.models import WhatsAppSetting
        has_api = False
        setting = WhatsAppSetting.objects.filter(company=company, is_deleted=False).first()
        if setting and setting.username and setting.password:
            has_api = True

        if has_api:
            # Send automatically in background
            def send_welcome_message():
                try:
                    from booking_management.api_views import send_whatsapp_simple, send_whatsapp_template
                    import re
                    phone_to_send = customer.whatsapp_number or customer.phone
                    cleaned_num = re.sub(r'\D', '', str(phone_to_send))
                    if cleaned_num.startswith('0'):
                        cleaned_num = cleaned_num[1:]
                    
                    branch_name = branch.name if branch else "our branch"
                    
                    # Fetch first vehicle number if available
                    vehicle_no = ""
                    first_vehicle = customer.vehicles.filter(is_deleted=False).first()
                    if first_vehicle:
                        vehicle_no = first_vehicle.vehicle_number
                    
                    if setting.is_official_api:
                        values = [customer.name, branch_name, vehicle_no]
                        send_whatsapp_template(
                            to_number=cleaned_num,
                            template_name='welcoming',
                            values=values,
                            setting=setting
                        )
                    else:
                        message_text = f"Dear {customer.name}, Thank you for choosing {branch_name}."
                        schemes_msg = get_customer_available_schemes_message(customer)
                        if schemes_msg:
                            message_text += schemes_msg
                            
                        send_whatsapp_simple(
                            to_number=cleaned_num,
                            message=message_text,
                            setting=setting
                        )
                except Exception as e:
                    with open('/tmp/welcome_message_error.log', 'a') as f:
                        f.write(f"Error sending welcome message for customer {customer.id}: {str(e)}\n")

            import threading
            threading.Thread(target=send_welcome_message, daemon=True).start()
            whatsapp_action = 'auto'
        else:
            whatsapp_action = 'manual'

        return JsonResponse({
            'success': True,
            'message': 'Customer added successfully',
            'whatsapp_action': whatsapp_action,
            'customer': {
                'id': str(customer.id),
                'name': customer.name,
                'phone': customer.phone,
                'whatsapp_number': customer.whatsapp_number or customer.phone,
                'branch_name': branch.name or "our branch",
                'type': customer_type.name,
                'customer_category': customer.customer_category,
                'address': customer.address or '',
                'tax_number': customer.tax_number or '',
                'tin_number': customer.tin_number or '',
                'pan_number': customer.pan_number or '',
                'aadhaar_number': customer.aadhaar_number or '',
                'date_of_birth': customer.date_of_birth.strftime('%Y-%m-%d') if customer.date_of_birth else '',
                'vehicles': vehicles_data,
            }
        })

    except Exception as e:
        import traceback
        traceback.print_exc()
        return JsonResponse({'success': False, 'message': str(e)}, status=500)



@csrf_exempt
def api_list_customers(request):
    """List all customers for the branch/company (for mobile customer list)."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        company = user.profile.company
        role = user.profile.role.name if user.profile.role else None

        customers_qs = Customer.objects.filter(company=company, is_deleted=False).order_by('name')
        if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
            customers_qs = customers_qs.filter(branch=user.managed_branch)

        from django.db.models import Max
        customers_qs = customers_qs.annotate(last_invoice_date=Max('invoices__date'))

        search = request.GET.get('search', '').strip()
        if search:
            from django.db.models import Q
            customers_qs = customers_qs.filter(
                Q(name__icontains=search) | Q(phone__icontains=search)
            )

        customers_data = []
        for c in customers_qs.select_related('customer_type', 'branch'):
            customers_data.append({
                'id': str(c.id),
                'name': c.name,
                'phone': c.phone,
                'customer_type': c.customer_type.name if c.customer_type else '',
                'vehicle_count': c.vehicles.filter(is_deleted=False).count(),
                'date_added': c.date_added.strftime('%Y-%m-%d') if c.date_added else '',
                'last_invoice_date': c.last_invoice_date.strftime('%Y-%m-%d') if c.last_invoice_date else '',
                'branch_name': c.branch.name if c.branch else '',
            })

        return JsonResponse({'success': True, 'customers': customers_data})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_inactive_customers(request):
    """Return customers who have not had any invoice in the last N days (default 60)."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from django.utils.timezone import now
        from datetime import timedelta
        from django.db.models import Max, Q

        company = user.profile.company
        role = user.profile.role.name if user.profile.role else None
        inactive_days = int(request.GET.get('days', 60))
        cutoff_date = now().date() - timedelta(days=inactive_days)

        customers_qs = Customer.objects.filter(
            company=company, is_deleted=False
        ).annotate(
            last_invoice_date=Max('invoices__date')
        ).filter(
            Q(last_invoice_date__lt=cutoff_date) | Q(last_invoice_date__isnull=True)
        ).order_by('name')

        if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
            customers_qs = customers_qs.filter(branch=user.managed_branch)

        customers_data = []
        for c in customers_qs.select_related('branch').prefetch_related('vehicles'):
            first_vehicle = c.vehicles.filter(is_deleted=False).first()
            customers_data.append({
                'id': str(c.id),
                'name': c.name,
                'phone': c.whatsapp_number or c.phone,
                'vehicle_number': first_vehicle.vehicle_number if first_vehicle else '',
                'branch': c.branch.name if c.branch else '',
                'branch_name': c.branch.name if c.branch else '',
                'last_invoice_date': c.last_invoice_date.strftime('%Y-%m-%d') if c.last_invoice_date else 'Never',
                'inactive_days': inactive_days,
            })

        return JsonResponse({
            'success': True,
            'customers': customers_data,
            'total': len(customers_data),
            'inactive_days': inactive_days,
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_whatsapp_templates(request):
    """Return WhatsApp templates for the company (for mobile broadcast screen)."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from .models import WhatsAppTemplate
        from .wawy_service import ACTIVE_SYSTEM_TEMPLATES
        company = user.profile.company

        wa_setting = _get_company_active_whatsapp_setting(company)
        wa_number = (wa_setting.whatsapp_number or wa_setting.sender_id or '') if wa_setting else ''

        if wa_setting:
            templates = WhatsAppTemplate.objects.filter(
                company=company, is_deleted=False
            ).order_by('template_name')
            templates_data = [
                {
                    'id': str(t.id),
                    'name': t.template_name,
                    'content': t.content,
                    'wawy_template_name': t.wawy_template_name or '',
                }
                for t in templates
            ]
        else:
            festival = next(
                (t for t in ACTIVE_SYSTEM_TEMPLATES if t['key'] == 'festivalgreeting'),
                None,
            )
            templates_data = [
                {
                    'id': 'festivalgreeting',
                    'name': festival['template_name'] if festival else 'Festival & Special Offers',
                    'content': festival['content'] if festival else 'Hello Dear {{1}}, Wishing you and your family a very Happy {{2}}! Warm wishes from {{3}} Team.',
                    'wawy_template_name': 'festivalgreeting',
                }
            ]

        return JsonResponse({
            'success': True,
            'templates': templates_data,
            'booking_wa_number': wa_number,
            'has_whatsapp_setting': bool(wa_setting),
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_whatsapp_broadcast(request):
    """
    Queue WhatsApp broadcast / wish messages in DB (WishCampaign + WishRecipient)
    so large lists (1000+ customers) NEVER time out HTTP/Gunicorn workers.
    Background command `process_wish_campaigns` delivers them safely in batches.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from django.db.models import Max, Q
        from django.utils.timezone import now
        from datetime import timedelta
        from .models import WishCampaign, WishRecipient
        from client_management.permissions import get_user_data_scope
        from booking_management.api_views import clean_whatsapp_number
        from core.functions import get_auto_id as _get_auto_id

        data = json.loads(request.body or '{}')
        recipient_type = (data.get('recipient_type') or 'all_customers').strip()
        if recipient_type not in ('all_customers', 'inactive_customers', 'specific_customers'):
            recipient_type = 'all_customers'
        message_template = (data.get('message') or '').strip()
        var_2 = (data.get('var_2') or '').strip()
        raw_template_name = (data.get('template_name') or data.get('template_id') or '').strip()
        title = (data.get('title') or '').strip()
        try:
            daily_limit = max(0, int(data.get('daily_limit') or 0))
        except (ValueError, TypeError):
            daily_limit = 0

        if not message_template:
            return JsonResponse({'success': False, 'message': 'Message cannot be empty'}, status=400)

        scope_type, scoped_company, scoped_branch = get_user_data_scope(user)
        company = scoped_company or (user.profile.company if hasattr(user, 'profile') and user.profile else None)
        if not company:
            return JsonResponse({'success': False, 'message': 'Company not found'}, status=400)

        wa_setting = _get_company_active_whatsapp_setting(company)
        if not wa_setting:
            return JsonResponse({
                'success': False,
                'message': 'WhatsApp API not configured for this company.',
            }, status=400)

        booking_wa_number = wa_setting.whatsapp_number or wa_setting.sender_id or ''

        # Build customer queryset with proper branch scoping
        base_qs = Customer.objects.filter(
            company=company, is_deleted=False
        ).prefetch_related('vehicles').select_related('branch')

        if scope_type == 'branch' and scoped_branch:
            base_qs = base_qs.filter(branch=scoped_branch)

        if recipient_type == 'specific_customers':
            customer_ids = data.get('customer_ids', [])
            if not customer_ids:
                return JsonResponse({'success': False, 'message': 'No customer IDs provided'}, status=400)
            customers = base_qs.filter(id__in=customer_ids)
        elif recipient_type == 'inactive_customers':
            inactive_days = int(data.get('inactive_days', 60))
            cutoff = now().date() - timedelta(days=inactive_days)
            customers = base_qs.annotate(
                last_inv=Max('invoices__date')
            ).filter(
                Q(last_inv__lt=cutoff) | Q(last_inv__isnull=True)
            )
        else:  # all_customers
            customers = base_qs

        # Build deduplicated recipient queue rows
        seen_phones = set()
        recipients = []
        skipped_duplicates = 0
        skipped_invalid = 0
        company_name = (company.company_name or '').strip()
        is_festival = raw_template_name.lower() == 'festivalgreeting'

        for customer in customers.iterator(chunk_size=500):
            raw_phone = (customer.whatsapp_number or customer.phone or '').strip()
            phone = clean_whatsapp_number(raw_phone) if raw_phone else ''
            if not phone or len(phone) < 8:
                skipped_invalid += 1
                continue
            if phone in seen_phones:
                skipped_duplicates += 1
                continue
            seen_phones.add(phone)

            name = (customer.name or 'Customer').strip()
            branch_name = (
                customer.branch.name.strip()
                if customer.branch and customer.branch.name
                else (scoped_branch.name.strip() if scoped_branch and scoped_branch.name else company_name)
            ) or 'Team'

            first_v = customer.vehicles.filter(is_deleted=False).first()
            vehicle_no = (first_v.vehicle_number or '') if first_v else ''
            v2_val = var_2 if var_2 else branch_name
            v3_val = branch_name if is_festival else vehicle_no

            final_msg = (
                message_template
                .replace('{{1}}', name)
                .replace('{{2}}', v2_val)
                .replace('{{3}}', v3_val)
                .replace('{{4}}', booking_wa_number)
                .replace('{{5}}', branch_name)
            )

            recipients.append((customer, name, branch_name, phone, final_msg))

        if not recipients:
            return JsonResponse({
                'success': False,
                'message': 'No valid unique phone numbers found to queue.',
            }, status=400)

        campaign_title = title or (
            f"{var_2} Wishes" if is_festival and var_2 else (raw_template_name or 'WhatsApp Broadcast')
        )
        campaign = WishCampaign.objects.create(
            company=company,
            branch=scoped_branch if scope_type == 'branch' else None,
            auto_id=_get_auto_id(WishCampaign),
            creator=user,
            title=campaign_title[:200],
            template_name=raw_template_name[:120],
            wawy_template_name=raw_template_name[:100],
            message_template=message_template,
            var_2=var_2[:200],
            recipient_type=recipient_type,
            status='queued',
            total_count=len(recipients),
            skipped_count=skipped_duplicates + skipped_invalid,
            daily_limit=daily_limit,
        )

        WishRecipient.objects.bulk_create(
            [
                WishRecipient(
                    campaign=campaign,
                    customer=cust,
                    customer_name=name[:200],
                    branch_name=b_name[:200],
                    phone=phone[:30],
                    message=final_msg,
                    status='pending',
                )
                for (cust, name, b_name, phone, final_msg) in recipients
            ],
            batch_size=500,
        )

        return JsonResponse({
            'success': True,
            'queued': True,
            'campaign_id': str(campaign.id),
            'title': campaign.title,
            'status': campaign.status,
            'total': len(recipients),
            'pending': len(recipients),
            'sent': 0,
            'failed': 0,
            'skipped_duplicates': skipped_duplicates,
            'skipped_invalid': skipped_invalid,
            'message': f'{len(recipients)} message(s) queued for background delivery.',
        })

    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


def _serialize_wish_campaign(campaign, include_errors=False):
    from django.db.models import Count, Q
    counts = campaign.recipients.aggregate(
        total=Count('id'),
        sent=Count('id', filter=Q(status='sent')),
        failed=Count('id', filter=Q(status='failed')),
        skipped=Count('id', filter=Q(status='skipped')),
        pending=Count('id', filter=Q(status__in=('pending', 'processing'))),
    )
    total = counts['total']
    done = counts['sent'] + counts['failed'] + counts['skipped']
    progress = round((done / total) * 100, 1) if total > 0 else 0.0
    data = {
        'id': str(campaign.id),
        'title': campaign.title or campaign.wawy_template_name or 'Broadcast',
        'template_name': campaign.wawy_template_name or campaign.template_name or '',
        'var_2': campaign.var_2 or '',
        'status': campaign.status,
        'total': total,
        'sent': counts['sent'],
        'failed': counts['failed'],
        'skipped': counts['skipped'],
        'pending': counts['pending'],
        'progress_percent': progress,
        'daily_limit': campaign.daily_limit,
        'date_added': campaign.date_added.isoformat() if campaign.date_added else '',
        'started_at': campaign.started_at.isoformat() if campaign.started_at else '',
        'completed_at': campaign.completed_at.isoformat() if campaign.completed_at else '',
    }
    if include_errors:
        failed_rows = campaign.recipients.filter(status='failed').order_by('-updated_at')[:10]
        data['errors'] = [
            f"{r.customer_name or r.phone} ({r.phone}): {r.error_message or 'Failed'}"
            for r in failed_rows
        ]
    return data


@csrf_exempt
def api_whatsapp_broadcast_status(request, campaign_id=None):
    """GET: Status of a specific WishCampaign or list recent campaigns for company/branch."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from .models import WishCampaign
        from client_management.permissions import get_user_data_scope

        scope_type, scoped_company, scoped_branch = get_user_data_scope(user)
        qs = WishCampaign.objects.filter(is_deleted=False)
        if scope_type == 'company' and scoped_company:
            qs = qs.filter(company=scoped_company)
        elif scope_type == 'branch' and scoped_branch:
            qs = qs.filter(company=scoped_company, branch=scoped_branch)
        elif scope_type != 'all':
            qs = qs.none()

        cid = str(campaign_id or request.GET.get('campaign_id') or '').strip()
        if cid:
            campaign = qs.filter(id=cid).first()
            if not campaign:
                return JsonResponse({'success': False, 'message': 'Campaign not found'}, status=404)
            return JsonResponse({
                'success': True,
                'campaign': _serialize_wish_campaign(campaign, include_errors=True),
            })

        campaigns = qs.order_by('-date_added')[:20]
        return JsonResponse({
            'success': True,
            'campaigns': [_serialize_wish_campaign(c, include_errors=False) for c in campaigns],
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_whatsapp_broadcast_retry(request):
    """POST: Re-queue only failed recipients of a WishCampaign back to pending."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from .models import WishCampaign
        from client_management.permissions import get_user_data_scope

        data = json.loads(request.body or '{}')
        campaign_id = str(data.get('campaign_id') or '').strip()
        if not campaign_id:
            return JsonResponse({'success': False, 'message': 'campaign_id is required'}, status=400)

        scope_type, scoped_company, scoped_branch = get_user_data_scope(user)
        qs = WishCampaign.objects.filter(id=campaign_id, is_deleted=False)
        if scope_type == 'company' and scoped_company:
            qs = qs.filter(company=scoped_company)
        elif scope_type == 'branch' and scoped_branch:
            qs = qs.filter(company=scoped_company, branch=scoped_branch)
        elif scope_type != 'all':
            qs = qs.none()

        campaign = qs.first()
        if not campaign:
            return JsonResponse({'success': False, 'message': 'Campaign not found'}, status=404)

        requeued = campaign.recipients.filter(status='failed').update(
            status='pending',
            error_message='',
        )
        if requeued == 0:
            return JsonResponse({
                'success': False,
                'message': 'No failed recipients to retry.',
            }, status=400)

        campaign.status = 'queued'
        campaign.completed_at = None
        campaign.save(update_fields=['status', 'completed_at'])

        return JsonResponse({
            'success': True,
            'requeued': requeued,
            'campaign': _serialize_wish_campaign(campaign, include_errors=False),
            'message': f'{requeued} failed message(s) re-queued for sending.',
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_get_customer(request):

    """Fetch full customer details for editing on mobile."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    customer_id = request.GET.get('customer_id', '').strip()
    if not customer_id:
        return JsonResponse({'success': False, 'message': 'customer_id is required'}, status=400)

    try:
        company = user.profile.company
        customer = Customer.objects.get(id=customer_id, company=company, is_deleted=False)

        vehicles_data = []
        for v in customer.vehicles.filter(is_deleted=False).order_by('-date_added', '-auto_id'):
            eff_es = v.emission_standard or (v.vehicle_type_model.emission_standard if (v.vehicle_type_model and v.vehicle_type_model.emission_standard) else None)
            std_name = eff_es.name if eff_es else ''
            vehicles_data.append({
                'id': str(v.id),
                'no': v.vehicle_number,
                'vehicle_number': v.vehicle_number,
                'vehicle_model_id': str(v.vehicle_type_model.id) if v.vehicle_type_model else None,
                'vehicle_model_name': v.vehicle_type_model.name if v.vehicle_type_model else '',
                'brand_model_id': str(v.brand_model.id) if v.brand_model else None,
                'brand_model_name': v.brand_model.name if v.brand_model else '',
                'make_id': str(v.make.id) if v.make else None,
                'make_name': v.make.name if v.make else '',
                'make': v.make.name if v.make else '',
                'model': (v.brand_model.name if v.brand_model else '') or (v.vehicle_type_model.name if v.vehicle_type_model else ''),
                'type': v.vehicle_type_model.name if v.vehicle_type_model else '',
                'vehicle_type': v.vehicle_type_model.vehicle_type.name if (v.vehicle_type_model and v.vehicle_type_model.vehicle_type) else '',
                'segment': getattr(v, 'segment', '') or (v.vehicle_type_model.name if v.vehicle_type_model else ''),
                'transmission_type': getattr(v, 'transmission_type', '') or '',
                'chassis_number': getattr(v, 'chassis_number', '') or '',
                'engine_number': getattr(v, 'engine_number', '') or '',
                'model_year': getattr(v, 'model_year', '') or '',
                'variant_trim': getattr(v, 'variant_trim', '') or '',
                'color_id': str(v.color.id) if v.color else None,
                'color_name': v.color.name if v.color else '',
                'color': v.color.name if v.color else '',
                'wheel_type': v.wheel_type or 'normal_wheel',
                'fuel_type': v.fuel_type or '',
                'fuel_type_display': v.get_fuel_type_display() if v.fuel_type else '',
                'emission_standard_id': str(eff_es.id) if eff_es else None,
                'emission_standard_name': std_name,
                'emission_standard': std_name,
                'insurance_expiry_date': v.insurance_expiry_date.strftime('%Y-%m-%d') if v.insurance_expiry_date else '',
            })

        return JsonResponse({
            'success': True,
            'customer': {
                'id': str(customer.id),
                'name': customer.name,
                'phone': customer.phone,
                'whatsapp_number': customer.whatsapp_number or '',
                'email': customer.email or '',
                'address': customer.address or '',
                'customer_type_id': str(customer.customer_type.id) if customer.customer_type else None,
                'customer_type_name': customer.customer_type.name if customer.customer_type else '',
                'tax_number': customer.tax_number or '',
                'tin_number': customer.tin_number or '',
                'pan_number': customer.pan_number or '',
                'customer_category': customer.customer_category or 'motor',
                'aadhaar_number': customer.aadhaar_number or '',
                'date_of_birth': customer.date_of_birth.strftime('%Y-%m-%d') if customer.date_of_birth else '',
                'vehicles': vehicles_data,
            }
        })
    except Customer.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Customer not found'}, status=404)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_edit_customer(request):
    """Update customer basic info, phone, existing vehicles, and add new vehicles."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
        customer_id = data.get('customer_id', '').strip()
        name = data.get('name', '').strip()
        customer_type_id = data.get('customer_type_id')
        new_vehicles = data.get('new_vehicles', [])
        updated_vehicles = data.get('updated_vehicles', [])  # list of {id, vehicle_number, vehicle_model_id}
        new_phone = data.get('phone', '').strip()

        if not customer_id or not name or not customer_type_id:
            return JsonResponse({'success': False, 'message': 'customer_id, name, and customer_type are required'}, status=400)

        company = user.profile.company
        customer = Customer.objects.get(id=customer_id, company=company, is_deleted=False)

        from .models import CustomerType, CustomerVehicle
        from master.models import VehicleTypeModel
        from core.functions import get_auto_id
        from django.db import transaction

        customer_type = CustomerType.objects.filter(id=customer_type_id, is_deleted=False).first()
        if not customer_type:
            return JsonResponse({'success': False, 'message': 'Invalid customer type'}, status=400)

        tax_number = data.get('tax_number', '').strip() or None
        tin_number = data.get('tin_number', '').strip() or None
        pan_number = data.get('pan_number', '').strip() or None

        if customer_type and 'corporate' in customer_type.name.lower():
            if not tax_number and not getattr(customer, 'tax_number', None):
                return JsonResponse({'success': False, 'message': 'Tax number is required for Corporate customers'}, status=400)

        # Check phone uniqueness if changed
        if new_phone and new_phone != customer.phone:
            if Customer.objects.filter(phone=new_phone, company=company, is_deleted=False).exclude(id=customer_id).exists():
                return JsonResponse({'success': False, 'message': 'Another customer with this phone number already exists'}, status=400)

        with transaction.atomic():
            customer.name = name
            customer.customer_type = customer_type
            if 'tax_number' in data:
                customer.tax_number = tax_number
            if 'tin_number' in data:
                customer.tin_number = tin_number
            if 'pan_number' in data:
                customer.pan_number = pan_number
            customer.whatsapp_number = data.get('whatsapp_number', '').strip() or None
            customer.email = data.get('email', '').strip() or None
            customer.address = data.get('address', '').strip() or None
            if new_phone:
                customer.phone = new_phone
            # Insurance category fields
            new_category = data.get('customer_category', '').strip()
            if new_category in ('motor', 'non_motor'):
                customer.customer_category = new_category
            customer.aadhaar_number = data.get('aadhaar_number', '').strip() or None
            dob_edit_str = data.get('date_of_birth', '').strip() or None
            if dob_edit_str:
                from datetime import datetime as _dt2
                for _fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y'):
                    try:
                        customer.date_of_birth = _dt2.strptime(dob_edit_str, _fmt).date()
                        break
                    except ValueError:
                        pass
            elif data.get('date_of_birth') == '':
                customer.date_of_birth = None
            customer.save()

            # Update existing vehicles
            for v in updated_vehicles:
                vehicle_id = v.get('id')
                vehicle_number = v.get('vehicle_number', '').strip().upper()
                vehicle_model_id = v.get('vehicle_model_id')
                brand_model_id = v.get('brand_model_id')
                make_id = v.get('make_id')
                color_id = v.get('color_id')
                wheel_type = v.get('wheel_type')
                emission_standard_id = v.get('emission_standard_id')
                if not vehicle_id or not vehicle_number:
                    continue
                cv = CustomerVehicle.objects.filter(id=vehicle_id, customer=customer, is_deleted=False).first()
                if not cv:
                    continue
                if vehicle_number:
                    cv.vehicle_number = vehicle_number
                if wheel_type and wheel_type in ['alloy_wheel', 'normal_wheel']:
                    cv.wheel_type = wheel_type
                if vehicle_model_id:
                    vm = VehicleTypeModel.objects.filter(id=vehicle_model_id, is_deleted=False).first()
                    if vm:
                        cv.vehicle_type_model = vm
                        cv.vehicle_type = vm.vehicle_type

                from master.models import VehicleBrandModel, VehicleColor, VehicleMake, EmissionStandard
                if make_id:
                    cv.make = VehicleMake.objects.filter(id=make_id, is_deleted=False).first()
                else:
                    cv.make = None

                if brand_model_id:
                    cv.brand_model = VehicleBrandModel.objects.filter(id=brand_model_id, is_deleted=False).first()
                else:
                    cv.brand_model = None

                if color_id:
                    cv.color = VehicleColor.objects.filter(id=color_id, is_deleted=False).first()
                else:
                    cv.color = None

                if emission_standard_id:
                    cv.emission_standard = EmissionStandard.objects.filter(id=emission_standard_id, is_deleted=False).first()
                else:
                    cv.emission_standard = None

                fuel_type = v.get('fuel_type')
                if fuel_type:
                    cv.fuel_type = fuel_type
                if 'chassis_number' in v:
                    cv.chassis_number = (v.get('chassis_number') or '').strip()
                if 'engine_number' in v:
                    cv.engine_number = (v.get('engine_number') or '').strip()
                if 'model_year' in v:
                    cv.model_year = (v.get('model_year') or '').strip()
                if 'variant_trim' in v:
                    cv.variant_trim = (v.get('variant_trim') or '').strip()
                if 'segment' in v and v.get('segment'):
                    cv.segment = v.get('segment').strip()
                elif vm:
                    cv.segment = vm.name
                if 'transmission_type' in v:
                    cv.transmission_type = (v.get('transmission_type') or '').strip()
                if 'current_odometer_km' in v:
                    try:
                        cv.current_odometer_km = int(v.get('current_odometer_km') or 0)
                    except (ValueError, TypeError):
                        pass
                if 'insurance_expiry_date' in v:
                    cv.insurance_expiry_date = _parse_optional_insurance_date(v.get('insurance_expiry_date'))

                cv.save()

            # Add new vehicles
            for v in new_vehicles:
                vehicle_number = v.get('vehicle_number', '').strip().upper()
                vehicle_model_id = v.get('vehicle_model_id')
                brand_model_id = v.get('brand_model_id')
                make_id = v.get('make_id')
                color_id = v.get('color_id')
                wheel_type = v.get('wheel_type', 'normal_wheel')
                emission_standard_id = v.get('emission_standard_id')
                fuel_type = v.get('fuel_type')
                chassis_number = (v.get('chassis_number') or '').strip()
                engine_number = (v.get('engine_number') or '').strip()
                model_year = (v.get('model_year') or '').strip()
                variant_trim = (v.get('variant_trim') or '').strip()
                segment = (v.get('segment') or '').strip()
                transmission_type = (v.get('transmission_type') or '').strip()
                try:
                    current_odometer_km = int(v.get('current_odometer_km') or 0)
                except (ValueError, TypeError):
                    current_odometer_km = 0
                if wheel_type not in ['alloy_wheel', 'normal_wheel']:
                    wheel_type = 'normal_wheel'

                from master.models import VehicleBrandModel, VehicleColor, VehicleMake, EmissionStandard
                brand_model = None
                if brand_model_id:
                    brand_model = VehicleBrandModel.objects.filter(id=brand_model_id, is_deleted=False).first()

                make = None
                if make_id:
                    make = VehicleMake.objects.filter(id=make_id, is_deleted=False).first()
                elif brand_model and brand_model.make:
                    make = brand_model.make

                vm = None
                if vehicle_model_id:
                    vm = VehicleTypeModel.objects.filter(id=vehicle_model_id, is_deleted=False).first()
                elif brand_model and brand_model.vehicle_type_model:
                    vm = brand_model.vehicle_type_model

                if not vehicle_number or not vm:
                    continue
                color = None
                if color_id:
                    color = VehicleColor.objects.filter(id=color_id, is_deleted=False).first()
                emission_standard = None
                if emission_standard_id:
                    emission_standard = EmissionStandard.objects.filter(id=emission_standard_id, is_deleted=False).first()

                CustomerVehicle.objects.create(
                    customer=customer,
                    vehicle_type_model=vm,
                    vehicle_type=vm.vehicle_type if vm else None,
                    vehicle_number=vehicle_number,
                    make=make,
                    brand_model=brand_model,
                    color=color,
                    wheel_type=wheel_type,
                    emission_standard=emission_standard,
                    fuel_type=fuel_type,
                    chassis_number=chassis_number,
                    engine_number=engine_number,
                    model_year=model_year,
                    variant_trim=variant_trim,
                    segment=segment or (vm.name if vm else ''),
                    transmission_type=transmission_type,
                    current_odometer_km=current_odometer_km,
                    insurance_expiry_date=_parse_optional_insurance_date(v.get('insurance_expiry_date')),
                    creator=user,
                    auto_id=get_auto_id(CustomerVehicle),
                )


        return JsonResponse({'success': True, 'message': 'Customer updated successfully'})

    except Customer.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Customer not found'}, status=404)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_available_schemes(request):
    """Return available schemes for a customer + vehicle + service for invoice creation."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    customer_id = request.GET.get('customer_id')
    vehicle_id = request.GET.get('vehicle_id')
    service_id = request.GET.get('service_id')
    if not customer_id or not vehicle_id or not service_id:
        return JsonResponse({'success': False, 'message': 'customer_id, vehicle_id and service_id required'}, status=400)

    try:
        company = user.profile.company
        customer = Customer.objects.get(id=customer_id, company=company, is_deleted=False)
        vehicle = CustomerVehicle.objects.select_related(
            'vehicle_type_model', 'vehicle_type_model__vehicle_type'
        ).get(id=vehicle_id, customer=customer, is_deleted=False)
        service = Service.objects.get(id=service_id, is_deleted=False)

        from finance_management.models import Invoice
        today = timezone.now().date()

        # Eligible schemes: active, matches customer type + vehicle type + service
        schemes_qs = Scheme.objects.filter(
            company=company,
            start_date__lte=today,
            end_date__gte=today,
            services=service,
            is_deleted=False,
        )
        if customer.customer_type:
            schemes_qs = schemes_qs.filter(customer_types=customer.customer_type)
        if vehicle.vehicle_type_model and vehicle.vehicle_type_model.vehicle_type:
            schemes_qs = schemes_qs.filter(vehicle_types=vehicle.vehicle_type_model.vehicle_type)
        
        # Filter by selected service
        service_id = request.GET.get('service_id')
        if service_id:
            schemes_qs = schemes_qs.filter(services__id=service_id)

        result = []
        for scheme in schemes_qs.distinct():
            scheme_type = scheme.scheme_type.name if scheme.scheme_type else 'Quantity'
            entry = {
                'id': str(scheme.id),
                'name': scheme.name,
                'scheme_type': scheme_type,  # 'Quantity', 'Discount', 'Voucher'
            }

            if scheme_type == 'Quantity' or scheme_type == scheme.SCHEME_BENEFIT_QTY:
                paid = scheme.paid_visits or 0
                free = scheme.free_visits or 0

                # Count only invoices where THIS scheme was explicitly chosen by the customer
                # This ensures using a discount scheme on a visit does NOT advance quantity scheme progress
                scheme_used_count = Invoice.objects.filter(
                    vehicle=vehicle, scheme=scheme, is_deleted=False
                ).count()

                # Progress within current cycle:
                # Each complete cycle = paid_visits (scheme-applied) + 1 free wash
                # completed_cycles = how many times they completed the full cycle
                # We track this by seeing how many free washes were redeemed
                # A free wash invoice also has scheme=scheme attached, so:
                # normal_uses = scheme_used_count - completed_free_washes
                # But to keep it simple: visits_in_current_cycle = scheme_used_count % (paid + free)
                if (paid + free) > 0:
                    visits_in_current_cycle = scheme_used_count % (paid + free)
                else:
                    visits_in_current_cycle = scheme_used_count

                is_eligible = paid > 0 and visits_in_current_cycle >= paid
                entry.update({
                    'description': f'Get {free} free wash after every {paid} paid washes',
                    'paid_visits': paid,
                    'free_visits': free,
                    'visits_count': min(visits_in_current_cycle, paid),  # cap at paid for UI bar
                    'is_eligible': is_eligible,
                })

            elif scheme_type == 'Discount' or scheme_type == scheme.SCHEME_BENEFIT_DISCOUNT:
                pct = float(scheme.discount_percentage or 0)
                entry.update({
                    'description': f'Get {pct}% off on total bill',
                    'discount_percentage': pct,
                    'is_eligible': True,
                })
            elif scheme_type == 'Voucher' or scheme_type == scheme.SCHEME_BENEFIT_VOUCHER:
                entry.update({
                    'description': 'Use voucher code and get discount',
                    'is_eligible': True,
                    'requires_voucher': True,
                })

            result.append(entry)

        return JsonResponse({'success': True, 'schemes': result})

    except Customer.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Customer not found'}, status=404)
    except CustomerVehicle.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Vehicle not found'}, status=404)
    except Service.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Service not found'}, status=404)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_validate_voucher(request):
    """Validate a voucher number for a scheme and return the discount."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
        scheme_id = data.get('scheme_id')
        voucher_number = data.get('voucher_number', '').strip()

        if not scheme_id or not voucher_number:
            return JsonResponse({'success': False, 'message': 'scheme_id and voucher_number required'}, status=400)

        from .models import SchemeVoucher
        voucher = SchemeVoucher.objects.filter(
            scheme_id=scheme_id,
            voucher_number=voucher_number,
            is_deleted=False,
        ).first()

        currency_symbol = user.profile.company.country.currency_symbol if user.profile.company.country else '₹'
        if voucher:
            return JsonResponse({
                'success': True,
                'voucher_id': str(voucher.id),
                'discount': float(voucher.discount),
                'message': f'Voucher applied! {currency_symbol}{voucher.discount} off',
            })
        else:
            return JsonResponse({'success': False, 'message': 'Invalid or already used voucher'}, status=404)

    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)

@csrf_exempt
def api_branch_schemes(request):
    """Return all active schemes for the branch or company."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    role = user.profile.role.name if user.profile.role else None
    
    from .models import Scheme
    schemes_qs = Scheme.objects.filter(is_deleted=False)

    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        # Branch can access schemes of its company, filtered by its active scheme types
        schemes_qs = schemes_qs.filter(company=user.managed_branch.company)
        schemes_qs = schemes_qs.filter(scheme_type__in=user.managed_branch.scheme_types.all())
    elif role == 'COMPANY_ADMIN' and user.profile.company:
        schemes_qs = schemes_qs.filter(company=user.profile.company)

    result = []
    for scheme in schemes_qs.distinct():
        scheme_type = scheme.scheme_type.name if scheme.scheme_type else 'Quantity'
        
        services = ", ".join(scheme.services.values_list('name', flat=True)) if scheme.services.exists() else 'All Services'
        vehicle_types = ", ".join(scheme.vehicle_types.values_list('name', flat=True)) if scheme.vehicle_types.exists() else 'All Vehicles'
        customer_types = ", ".join(scheme.customer_types.values_list('name', flat=True)) if scheme.customer_types.exists() else 'All Customers'

        result.append({
            'id': str(scheme.id),
            'name': scheme.name,
            'scheme_type': scheme_type,
            'description': '',
            'start_date': str(scheme.start_date) if scheme.start_date else '',
            'end_date': str(scheme.end_date) if scheme.end_date else '',
            'services': services,
            'vehicle_types': vehicle_types,
            'customer_types': customer_types,
            'paid_visits': scheme.paid_visits or 0,
            'free_visits': scheme.free_visits or 0,
            'discount_percentage': str(scheme.discount_percentage or 0),
            'voucher_amount': '0',
        })

    return JsonResponse({'success': True, 'schemes': result})


def api_scheme_options(request):
    """Mobile API: options needed to create a company scheme."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    role = user.profile.role.name if user.profile.role else None
    if role != 'COMPANY_ADMIN' or not user.profile.company:
        return JsonResponse({'success': False, 'message': 'Only Company Admin can add schemes'}, status=403)

    from service_management.models import CompanyService
    from master.models import VehicleType

    company = user.profile.company
    enabled_service_ids = CompanyService.objects.filter(
        company=company,
        is_enabled=True,
    ).values_list('service_id', flat=True)

    services = Service.objects.filter(
        id__in=enabled_service_ids,
        is_deleted=False,
        is_active=True,
    ).order_by('name')
    customer_types = CustomerType.objects.filter(is_deleted=False).order_by('name')
    vehicle_types = VehicleType.objects.filter(is_deleted=False, is_active=True).order_by('name')

    def serialize(items):
        return [{'id': str(item.id), 'name': item.name} for item in items]

    return JsonResponse({
        'success': True,
        'scheme_types': serialize(company.scheme_types.all().order_by('name')),
        'services': serialize(services),
        'customer_types': serialize(customer_types),
        'vehicle_types': serialize(vehicle_types),
    })


@csrf_exempt
def api_create_scheme(request):
    """Mobile API: create a scheme for the logged-in company."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    role = user.profile.role.name if user.profile.role else None
    if role != 'COMPANY_ADMIN' or not user.profile.company:
        return JsonResponse({'success': False, 'message': 'Only Company Admin can add schemes'}, status=403)

    try:
        from datetime import datetime
        from decimal import Decimal
        from master.models import VehicleType
        from service_management.models import CompanyService

        data = json.loads(request.body)
        company = user.profile.company
        scheme_type_id = data.get('scheme_type_id')
        scheme_type = company.scheme_types.filter(id=scheme_type_id).first()
        if not scheme_type:
            return JsonResponse({'success': False, 'message': 'Select a valid scheme type'}, status=400)

        name = (data.get('name') or '').strip()
        if not name:
            return JsonResponse({'success': False, 'message': 'Scheme name is required'}, status=400)

        def parse_date(field):
            value = data.get(field)
            if not value:
                raise ValueError(f'{field.replace("_", " ").title()} is required')
            return datetime.strptime(value, '%Y-%m-%d').date()

        start_date = parse_date('start_date')
        end_date = parse_date('end_date')
        if end_date < start_date:
            return JsonResponse({'success': False, 'message': 'End date cannot be before start date'}, status=400)

        type_name = scheme_type.name.lower()
        paid_visits = data.get('paid_visits')
        free_visits = data.get('free_visits')
        discount_percentage = data.get('discount_percentage')
        vouchers = data.get('vouchers') or []

        if 'quantity' in type_name and (not paid_visits or not free_visits):
            return JsonResponse({'success': False, 'message': 'Enter paid and free visits'}, status=400)
        if 'discount' in type_name and not discount_percentage:
            return JsonResponse({'success': False, 'message': 'Enter discount percentage'}, status=400)
        if 'voucher' in type_name and not vouchers:
            return JsonResponse({'success': False, 'message': 'Add at least one voucher'}, status=400)

        scheme = Scheme.objects.create(
            company=company,
            scheme_type=scheme_type,
            name=name,
            start_date=start_date,
            end_date=end_date,
            paid_visits=paid_visits or None,
            free_visits=free_visits or None,
            discount_percentage=discount_percentage or None,
            auto_id=get_auto_id(Scheme),
            creator=user,
        )

        enabled_service_ids = set(CompanyService.objects.filter(
            company=company,
            is_enabled=True,
        ).values_list('service_id', flat=True))

        service_ids = [item for item in data.get('service_ids', []) if item]
        if service_ids:
            scheme.services.set(Service.objects.filter(id__in=service_ids).filter(id__in=enabled_service_ids))
        customer_type_ids = [item for item in data.get('customer_type_ids', []) if item]
        if customer_type_ids:
            scheme.customer_types.set(CustomerType.objects.filter(id__in=customer_type_ids, is_deleted=False))
        vehicle_type_ids = [item for item in data.get('vehicle_type_ids', []) if item]
        if vehicle_type_ids:
            scheme.vehicle_types.set(VehicleType.objects.filter(id__in=vehicle_type_ids, is_deleted=False, is_active=True))

        if 'voucher' in type_name:
            for voucher in vouchers:
                voucher_number = (voucher.get('voucher_number') or '').strip()
                discount = voucher.get('discount')
                if voucher_number and discount is not None:
                    SchemeVoucher.objects.create(
                        scheme=scheme,
                        voucher_number=voucher_number,
                        discount=Decimal(str(discount)),
                        auto_id=get_auto_id(SchemeVoucher),
                        creator=user,
                    )

        return JsonResponse({
            'success': True,
            'message': 'Scheme created successfully',
            'scheme_id': str(scheme.id),
        })
    except ValueError as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=400)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


# ──────────────────────────────────────────────────────────────────────────────
# REPORTS API
# ──────────────────────────────────────────────────────────────────────────────

def _report_scope(user, branch_id=None):
    """Returns (company, branch_filter_kwargs) for the logged-in user."""
    company = user.profile.company
    role = user.profile.role.name if user.profile.role else None
    qs_filter = {}
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        qs_filter['branch'] = user.managed_branch
    elif role == 'COMPANY_ADMIN':
        branch = _company_branch_from_request(user, branch_id)
        if branch:
            qs_filter['branch'] = branch
        else:
            qs_filter['branch__company'] = company
    return company, qs_filter


def _parse_dates(request):
    from datetime import date, datetime
    from_date_str = request.GET.get('from_date', '')
    to_date_str = request.GET.get('to_date', '')
    today = date.today()

    def parse_dt(dt_str, default_dt):
        if not dt_str:
            return default_dt
        try:
            return datetime.strptime(dt_str, '%d-%m-%Y').date()
        except ValueError:
            try:
                return date.fromisoformat(dt_str)
            except ValueError:
                return default_dt

    from_date = parse_dt(from_date_str, today.replace(day=1))
    to_date = parse_dt(to_date_str, today)
    return from_date, to_date


@csrf_exempt
def api_report_jobs(request):
    """Job report: all invoices in date range with optional category filter."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from finance_management.models import Invoice
    from service_management.models import ServiceType, BranchServiceCategory
    from django.db.models import Sum, Q

    from_date, to_date = _parse_dates(request)
    branch_id = request.GET.get('branch_id')
    company, scope = _report_scope(user, branch_id)

    qs = Invoice.objects.filter(
        is_deleted=False, date__gte=from_date, date__lte=to_date, **scope
    ).select_related('customer', 'vehicle', 'branch').prefetch_related('items', 'items__service', 'items__service__service_type', 'items__service_detail').order_by('-date', '-auto_id')

    # Fetch Enabled Categories for current branch / scope
    all_types = ServiceType.objects.filter(is_deleted=False).order_by('name')

    target_branch_id = branch_id
    if not target_branch_id and hasattr(user, 'managed_branch') and user.managed_branch:
        target_branch_id = user.managed_branch.id

    if target_branch_id:
        bsc_qs = BranchServiceCategory.objects.filter(branch_id=target_branch_id, is_deleted=False)
        if bsc_qs.filter(is_enabled=True).exists():
            enabled_slugs = set(bsc_qs.filter(is_enabled=True).values_list('service_type__slug', flat=True))
            categories_list = [st for st in all_types if st.slug and st.slug in enabled_slugs]
        else:
            disabled_slugs = set(bsc_qs.filter(is_enabled=False).values_list('service_type__slug', flat=True))
            categories_list = [st for st in all_types if not (st.slug and st.slug in disabled_slugs)]
    elif company:
        bsc_qs = BranchServiceCategory.objects.filter(branch__company=company, is_deleted=False)
        if bsc_qs.filter(is_enabled=True).exists():
            enabled_slugs = set(bsc_qs.filter(is_enabled=True).values_list('service_type__slug', flat=True))
            categories_list = [st for st in all_types if st.slug and st.slug in enabled_slugs]
        else:
            disabled_slugs = set(bsc_qs.filter(is_enabled=False).values_list('service_type__slug', flat=True))
            categories_list = [st for st in all_types if not (st.slug and st.slug in disabled_slugs)]
    else:
        bsc_qs = BranchServiceCategory.objects.filter(is_deleted=False)
        if bsc_qs.filter(is_enabled=True).exists():
            enabled_slugs = set(bsc_qs.filter(is_enabled=True).values_list('service_type__slug', flat=True))
            categories_list = [st for st in all_types if st.slug and st.slug in enabled_slugs]
        else:
            categories_list = list(all_types)

    enabled_categories = [
        {'id': str(st.id), 'name': st.name, 'slug': st.slug or ''}
        for st in categories_list
    ]

    category_param = request.GET.get('category') or request.GET.get('category_id') or request.GET.get('category_slug')
    item_q = None
    if category_param:
        is_uuid = False
        try:
            import uuid
            uuid.UUID(str(category_param))
            is_uuid = True
        except (ValueError, AttributeError, TypeError):
            is_uuid = False

        if is_uuid:
            cat_q = Q(items__service__service_type__id=category_param) | Q(items__service__service_type__slug=category_param)
            item_q = Q(service__service_type__id=category_param) | Q(service__service_type__slug=category_param)
        else:
            cat_q = Q(items__service__service_type__slug=category_param) | Q(items__service_detail__service_category=category_param)
            item_q = Q(service__service_type__slug=category_param) | Q(service_detail__service_category=category_param)

        qs = qs.filter(cat_q).distinct()

    rows = []
    for inv in qs:
        if category_param and item_q:
            matching_items = inv.items.filter(item_q)
            services = ', '.join(matching_items.values_list('service_name', flat=True))
        else:
            services = ', '.join(inv.items.values_list('service_name', flat=True))

        rows.append({
            'invoice_number': inv.invoice_number,
            'date': inv.date.strftime('%d-%m-%Y'),
            'customer': inv.customer.name,
            'phone': inv.customer.phone,
            'vehicle': inv.vehicle.vehicle_number if inv.vehicle else '',
            'branch': inv.branch.name if inv.branch else '',
            'services': services,
            'subtotal': str(inv.subtotal),
            'discount': str(inv.discount),
            'tax': str(inv.tax_amount),
            'total': str(inv.total),
            'collected': str(inv.amount_collected),
            'invoice_type': inv.invoice_type,
        })

    totals = qs.aggregate(
        total_jobs=models.Count('id'),
        total_revenue=Sum('total'),
        total_collected=Sum('amount_collected'),
        total_discount=Sum('discount'),
    )

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_jobs': totals['total_jobs'] or 0,
        'total_revenue': str(totals['total_revenue'] or 0),
        'total_collected': str(totals['total_collected'] or 0),
        'total_discount': str(totals['total_discount'] or 0),
        'categories': enabled_categories,
        'rows': rows,
    })


@csrf_exempt
def api_report_scheme_beneficiary(request):
    """Scheme beneficiary report: invoices where a scheme was redeemed."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from finance_management.models import Invoice
    from django.db.models import Sum, Count

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    qs = Invoice.objects.filter(
        is_deleted=False, date__gte=from_date, date__lte=to_date,
        scheme__isnull=False, **scope
    ).select_related('customer', 'vehicle', 'scheme', 'branch').order_by('-date', '-auto_id')

    rows = []
    for inv in qs:
        rows.append({
            'invoice_number': inv.invoice_number,
            'date': inv.date.strftime('%d-%m-%Y'),
            'customer': inv.customer.name,
            'phone': inv.customer.phone,
            'vehicle': inv.vehicle.vehicle_number if inv.vehicle else '',
            'scheme': inv.scheme.name if inv.scheme else '',
            'scheme_type': inv.scheme.scheme_type.name if inv.scheme and inv.scheme.scheme_type else '',
            'discount': str(inv.discount),
            'total': str(inv.total),
            'branch': inv.branch.name if inv.branch else '',
        })

    totals = qs.aggregate(
        total_count=Count('id'),
        total_discount=Sum('discount'),
    )

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_count': totals['total_count'] or 0,
        'total_discount': str(totals['total_discount'] or 0),
        'rows': rows,
    })


@csrf_exempt
def api_report_collection(request):
    """Collection report: returns all receipts within date range."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from finance_management.models import Receipt
    from django.db.models import Sum

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    receipt_scope = {}
    if 'branch' in scope:
        receipt_scope['invoice__branch'] = scope['branch']
    elif 'branch__company' in scope:
        receipt_scope['invoice__branch__company'] = scope['branch__company']

    rec_qs = Receipt.objects.filter(
        created_at__date__gte=from_date,
        created_at__date__lte=to_date,
        **receipt_scope
    )

    payment_mode = request.GET.get('payment_mode')
    if payment_mode:
        rec_qs = rec_qs.filter(payment_mode=payment_mode)

    # Group by payment mode for summary (using all matching receipts BEFORE filtering by specific payment mode if filtered, or after? Wait, if the user has selected a specific payment mode filter, the summary should still show all or only filtered? Showing all or filtered makes sense either way, let's calculate the summary from the main query but respecting the branch/date scope)
    # Let's compute the summary based on branch & date scope (before specific payment mode filter, so the user can see all totals even if filtering)
    summary_qs = Receipt.objects.filter(
        created_at__date__gte=from_date,
        created_at__date__lte=to_date,
        **receipt_scope
    )
    grouped = summary_qs.values('payment_mode').annotate(total_amount=Sum('amount')).order_by('-total_amount')
    
    PAYMENT_LABELS = dict(Receipt.PAYMENT_CHOICES)
    summary = []
    for item in grouped:
        mode = item['payment_mode']
        amt = item['total_amount'] or 0
        summary.append({
            'payment_mode': mode,
            'payment_mode_display': PAYMENT_LABELS.get(mode, mode.title()),
            'total_amount': str(amt),
        })

    existing_modes = {item['payment_mode'] for item in grouped}
    for mode, label in Receipt.PAYMENT_CHOICES:
        if mode not in existing_modes:
            summary.append({
                'payment_mode': mode,
                'payment_mode_display': label,
                'total_amount': '0.00',
            })

    rec_qs = rec_qs.select_related('invoice', 'invoice__customer', 'invoice__vehicle', 'invoice__branch').order_by('-created_at')

    rows = []
    for rec in rec_qs:
        rows.append({
            'receipt_number': rec.receipt_number,
            'date': rec.created_at.date().strftime('%d-%m-%Y'),
            'invoice_number': rec.invoice.invoice_number,
            'customer': rec.invoice.customer.name,
            'phone': rec.invoice.customer.phone,
            'vehicle': rec.invoice.vehicle.vehicle_number if rec.invoice.vehicle else '',
            'branch': rec.invoice.branch.name if rec.invoice.branch else '',
            'amount': str(rec.amount),
            'payment_mode': PAYMENT_LABELS.get(rec.payment_mode, rec.payment_mode.title()),
            'remarks': rec.remarks or '',
        })

    rec_total = rec_qs.aggregate(t=Sum('amount'))['t'] or 0

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_collected': str(rec_total),
        'count': len(rows),
        'summary': summary,
        'rows': rows,
    })


@csrf_exempt
def api_report_outstanding(request):
    """Outstanding report: invoices with unpaid balance."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from finance_management.models import Invoice
    from django.db.models import Sum, F, ExpressionWrapper, DecimalField

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    qs = Invoice.objects.filter(
        is_deleted=False, date__gte=from_date, date__lte=to_date, **scope
    ).annotate(
        balance=ExpressionWrapper(F('total') - F('amount_collected'), output_field=DecimalField())
    ).filter(balance__gt=0).select_related('customer', 'vehicle', 'branch').order_by('-date', '-auto_id')

    rows = []
    for inv in qs:
        rows.append({
            'invoice_number': inv.invoice_number,
            'date': inv.date.strftime('%d-%m-%Y'),
            'customer': inv.customer.name,
            'phone': inv.customer.phone,
            'vehicle': inv.vehicle.vehicle_number if inv.vehicle else '',
            'branch': inv.branch.name if inv.branch else '',
            'total': str(inv.total),
            'collected': str(inv.amount_collected),
            'balance': str(inv.balance),
        })

    agg = qs.aggregate(
        total_outstanding=Sum(ExpressionWrapper(F('total') - F('amount_collected'), output_field=DecimalField())),
        count=models.Count('id'),
    )

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_outstanding': str(agg['total_outstanding'] or 0),
        'count': agg['count'] or 0,
        'rows': rows,
    })


@csrf_exempt
def api_report_stock_consumption(request):
    """Stock Consumption Report: stock items consumed during services / sales."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from finance_management.models import InvoiceItem
        from_date, to_date = _parse_dates(request)
        company, scope = _report_scope(user, request.GET.get('branch_id'))

        invoice_scope = {f'invoice__{k}': v for k, v in scope.items()}

        qs = InvoiceItem.objects.filter(
            stock_item__isnull=False,
            invoice__date__gte=from_date,
            invoice__date__lte=to_date,
            invoice__is_deleted=False,
            is_deleted=False,
            **invoice_scope
        ).select_related(
            'invoice', 'invoice__customer', 'invoice__branch', 'stock_item', 'stock_item__group', 'stock_item__sub_group'
        )

        rows = []
        total_items_consumed = 0
        total_qty_consumed = Decimal('0.00')
        operational_qty = Decimal('0.00')
        trading_qty = Decimal('0.00')

        for item in qs.order_by('-invoice__date', '-date_added'):
            stock = item.stock_item
            qty = Decimal(str(item.qty or 0))
            is_op = item.is_operational or (stock and stock.is_operational and not stock.is_trading)
            usage_type = 'Operational' if is_op else 'Trading'

            group_name = stock.group.name if (stock and stock.group) else ''
            sub_group_name = stock.sub_group.name if (stock and stock.sub_group) else ''
            category = f"{group_name} > {sub_group_name}".strip(" >") if group_name else "Stock Item"

            total_items_consumed += 1
            total_qty_consumed += qty
            if is_op:
                operational_qty += qty
            else:
                trading_qty += qty

            rows.append({
                'id': str(item.id),
                'date': item.invoice.date.strftime('%d-%m-%Y'),
                'invoice_number': item.invoice.invoice_number,
                'customer_name': item.invoice.customer.name if (item.invoice and item.invoice.customer) else 'N/A',
                'stock_item_name': item.service_name or (stock.item_name if stock else 'Stock Item'),
                'category': category,
                'qty': float(qty),
                'unit': stock.get_unit_display() if (stock and hasattr(stock, 'get_unit_display')) else (stock.unit if stock else 'Pcs'),
                'usage_type': usage_type,
                'rate': float(item.rate or 0.0),
                'total_amount': float(item.net_taxable_amount or 0.0),
                'branch_name': item.invoice.branch.name if (item.invoice and item.invoice.branch) else '',
            })

        return JsonResponse({
            'success': True,
            'report_name': 'Stock Consumption Report',
            'from_date': from_date.strftime('%d-%m-%Y'),
            'to_date': to_date.strftime('%d-%m-%Y'),
            'total_items_consumed': total_items_consumed,
            'total_qty_consumed': float(total_qty_consumed),
            'operational_qty': float(operational_qty),
            'trading_qty': float(trading_qty),
            'rows': rows,
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_report_stock_movement(request):
    """Stock Movement Report API: Opening, Stock In, Stock Out, Closing & Ledger."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from finance_management.stock_movement import build_stock_movement_report_data
        from_date, to_date = _parse_dates(request)
        company, scope = _report_scope(user, request.GET.get('branch_id'))
        branch_obj = scope.get('branch')

        movement_filter = request.GET.get('movement_filter', 'all').strip().lower()
        item_type = request.GET.get('item_type', 'all').strip().lower()
        search = request.GET.get('search', '').strip()

        report_data = build_stock_movement_report_data(
            company=company,
            branch=branch_obj,
            from_date=from_date,
            to_date=to_date,
            item_type=item_type,
            movement_filter=movement_filter,
            search=search,
        )

        summary = report_data['summary']
        return JsonResponse({
            'success': True,
            'report_name': 'Stock Movement Report',
            'from_date': from_date.strftime('%d-%m-%Y'),
            'to_date': to_date.strftime('%d-%m-%Y'),
            'summary': summary,
            'total_items': summary['total_items'],
            'moved_items': summary['moved_items'],
            'total_opening_qty': summary['total_opening_qty'],
            'total_in_qty': summary['total_in_qty'],
            'total_out_qty': summary['total_out_qty'],
            'total_closing_qty': summary['total_closing_qty'],
            'total_closing_value': summary['total_closing_value'],
            'total_transactions': summary['total_transactions'],
            'is_branch_filtered': summary['is_branch_filtered'],
            'rows': report_data['rows'],
            'ledger_rows': report_data['ledger_rows'],
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_report_stock_movement(request):
    """Stock Movement Report API: Opening, Stock In, Stock Out, Closing & Ledger."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from finance_management.stock_movement import build_stock_movement_report_data
        from_date, to_date = _parse_dates(request)
        company, scope = _report_scope(user, request.GET.get('branch_id'))
        branch_obj = scope.get('branch')

        movement_filter = request.GET.get('movement_filter', 'all').strip().lower()
        item_type = request.GET.get('item_type', 'all').strip().lower()
        search = request.GET.get('search', '').strip()

        report_data = build_stock_movement_report_data(
            company=company,
            branch=branch_obj,
            from_date=from_date,
            to_date=to_date,
            item_type=item_type,
            movement_filter=movement_filter,
            search=search,
        )

        summary = report_data['summary']
        return JsonResponse({
            'success': True,
            'report_name': 'Stock Movement Report',
            'from_date': from_date.strftime('%d-%m-%Y'),
            'to_date': to_date.strftime('%d-%m-%Y'),
            'summary': summary,
            'total_items': summary['total_items'],
            'moved_items': summary['moved_items'],
            'total_opening_qty': summary['total_opening_qty'],
            'total_in_qty': summary['total_in_qty'],
            'total_out_qty': summary['total_out_qty'],
            'total_closing_qty': summary['total_closing_qty'],
            'total_closing_value': summary['total_closing_value'],
            'total_transactions': summary['total_transactions'],
            'is_branch_filtered': summary['is_branch_filtered'],
            'rows': report_data['rows'],
            'ledger_rows': report_data['ledger_rows'],
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_report_bookings(request):
    """Booking report: all bookings in date range."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from booking_management.models import Booking
    from django.db.models import Count

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    qs = Booking.objects.filter(
        is_deleted=False, booking_date__gte=from_date, booking_date__lte=to_date, **scope
    ).select_related('customer', 'vehicle', 'branch').order_by('-booking_date', '-auto_id')

    rows = []
    for b in qs:
        rows.append({
            'id': str(b.id),
            'auto_id': b.auto_id,
            'date': b.booking_date.strftime('%d-%m-%Y'),
            'time': b.booking_time.strftime('%I:%M %p') if b.booking_time else '',
            'customer': b.customer.name,
            'phone': b.customer.phone,
            'vehicle': b.vehicle.vehicle_number if b.vehicle else '',
            'branch': b.branch.name if b.branch else '',
            'status': b.status,
            'notes': b.notes or '',
        })

    totals = qs.aggregate(
        total_bookings=Count('id'),
        total_pending=Count('id', filter=models.Q(status='pending')),
        total_confirmed=Count('id', filter=models.Q(status='confirmed')),
        total_completed=Count('id', filter=models.Q(status='completed')),
        total_cancelled=Count('id', filter=models.Q(status='cancelled')),
    )

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_bookings': totals['total_bookings'] or 0,
        'total_pending': totals['total_pending'] or 0,
        'total_confirmed': totals['total_confirmed'] or 0,
        'total_completed': totals['total_completed'] or 0,
        'total_cancelled': totals['total_cancelled'] or 0,
        'rows': rows,
    })


@csrf_exempt
def api_report_cancellations(request):
    """Cancellation report: all cancelled bookings in date range."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from booking_management.models import Booking
    from django.db.models import Count

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    qs = Booking.objects.filter(
        is_deleted=False, status='cancelled', booking_date__gte=from_date, booking_date__lte=to_date, **scope
    ).select_related('customer', 'vehicle', 'branch').order_by('-booking_date', '-auto_id')

    rows = []
    for b in qs:
        rows.append({
            'id': str(b.id),
            'auto_id': b.auto_id,
            'date': b.booking_date.strftime('%d-%m-%Y'),
            'time': b.booking_time.strftime('%I:%M %p') if b.booking_time else '',
            'customer': b.customer.name,
            'phone': b.customer.phone,
            'vehicle': b.vehicle.vehicle_number if b.vehicle else '',
            'branch': b.branch.name if b.branch else '',
            'status': b.status,
            'notes': b.notes or '',
        })

    totals = qs.aggregate(
        total_cancelled=Count('id'),
    )

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_cancelled': totals['total_cancelled'] or 0,
        'rows': rows,
    })


@csrf_exempt
def api_report_service_type(request):
    """Service type report: Summary of services performed in date range."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from finance_management.models import InvoiceItem
    from django.db.models import Sum, Count, F

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    # Map scope to parent invoice fields
    invoice_scope = {f'invoice__{k}': v for k, v in scope.items()}

    qs = InvoiceItem.objects.filter(
        invoice__is_deleted=False,
        invoice__date__gte=from_date,
        invoice__date__lte=to_date,
        **invoice_scope
    )

    # Group by service_name
    grouped = qs.values('service_name').annotate(
        count=Count('id'),
        revenue=Sum(F('rate') - F('discount'))
    ).order_by('-revenue')

    rows = []
    total_count = 0
    total_revenue = 0.0

    for item in grouped:
        service_name = item['service_name']
        count = item['count'] or 0
        revenue = float(item['revenue'] or 0.0)
        
        total_count += count
        total_revenue += revenue
        
        rows.append({
            'service_name': service_name,
            'count': count,
            'revenue': str(round(revenue, 2)),
        })

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_count': total_count,
        'total_revenue': str(round(total_revenue, 2)),
        'rows': rows,
    })


@csrf_exempt
def api_report_service_type_detail(request):
    """Detailed view of all invoice items under a specific service name in date range."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from finance_management.models import InvoiceItem

    service_name = request.GET.get('service_name')
    if not service_name:
        return JsonResponse({'success': False, 'message': 'service_name is required'}, status=400)

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    invoice_scope = {f'invoice__{k}': v for k, v in scope.items()}

    filters = {
        'service_name': service_name,
        'invoice__is_deleted': False,
        'invoice__date__gte': from_date,
        'invoice__date__lte': to_date,
    }

    vehicle_type_id = request.GET.get('vehicle_type_id')
    vehicle_type_model_id = request.GET.get('vehicle_type_model_id')

    if vehicle_type_id:
        if vehicle_type_id == 'null':
            filters['invoice__vehicle__vehicle_type__isnull'] = True
        else:
            filters['invoice__vehicle__vehicle_type_id'] = vehicle_type_id

    if vehicle_type_model_id:
        if vehicle_type_model_id == 'null':
            filters['invoice__vehicle__vehicle_type_model__isnull'] = True
        else:
            filters['invoice__vehicle__vehicle_type_model_id'] = vehicle_type_model_id

    qs = InvoiceItem.objects.filter(
        **filters,
        **invoice_scope
    ).select_related('invoice', 'invoice__customer', 'invoice__vehicle', 'invoice__vehicle__vehicle_type').order_by('-invoice__date', '-invoice__auto_id')

    details = []
    for idx, item in enumerate(qs, 1):
        rate = float(item.rate or 0.0)
        discount = float(item.discount or 0.0)
        net_amount = rate - discount
        
        details.append({
            'sl_no': idx,
            'date': item.invoice.date.strftime('%Y-%m-%d'),
            'invoice_number': item.invoice.invoice_number,
            'customer_name': item.invoice.customer.name,
            'customer_phone': item.invoice.customer.phone,
            'vehicle_number': item.invoice.vehicle.vehicle_number if item.invoice.vehicle else '',
            'vehicle_type': item.invoice.vehicle.vehicle_type.name if item.invoice.vehicle and item.invoice.vehicle.vehicle_type else '',
            'amount': str(round(net_amount, 2)),
        })

    return JsonResponse({
        'success': True,
        'service_name': service_name,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'details': details
    })


@csrf_exempt
def api_report_service_type_vehicle_breakdown(request):
    """Breakdown of a specific service's revenue grouped by vehicle type/model."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from finance_management.models import InvoiceItem
    from django.db.models import Sum, Count, F

    service_name = request.GET.get('service_name')
    if not service_name:
        return JsonResponse({'success': False, 'message': 'service_name is required'}, status=400)

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    invoice_scope = {f'invoice__{k}': v for k, v in scope.items()}

    qs = InvoiceItem.objects.filter(
        service_name=service_name,
        invoice__is_deleted=False,
        invoice__date__gte=from_date,
        invoice__date__lte=to_date,
        **invoice_scope
    )

    # Group by vehicle type and model
    grouped = qs.values(
        'invoice__vehicle__vehicle_type__name',
        'invoice__vehicle__vehicle_type_model__name',
        'invoice__vehicle__vehicle_type_id',
        'invoice__vehicle__vehicle_type_model_id'
    ).annotate(
        count=Count('id'),
        revenue=Sum(F('rate') - F('discount'))
    ).order_by('-revenue')

    rows = []
    total_count = 0
    total_revenue = 0.0

    for item in grouped:
        type_name = item['invoice__vehicle__vehicle_type__name'] or ''
        model_name = item['invoice__vehicle__vehicle_type_model__name'] or ''
        type_id = item['invoice__vehicle__vehicle_type_id']
        model_id = item['invoice__vehicle__vehicle_type_model_id']
        
        display_name = ""
        if type_name and model_name:
            display_name = f"{type_name} - {model_name}"
        elif type_name:
            display_name = type_name
        elif model_name:
            display_name = model_name
        else:
            display_name = "Other"

        count = item['count'] or 0
        revenue = float(item['revenue'] or 0.0)
        
        total_count += count
        total_revenue += revenue
        
        rows.append({
            'vehicle_type_id': str(type_id) if type_id else 'null',
            'vehicle_type_model_id': str(model_id) if model_id else 'null',
            'vehicle_type_name': type_name,
            'vehicle_type_model_name': model_name,
            'display_name': display_name,
            'count': count,
            'revenue': str(round(revenue, 2)),
        })

    return JsonResponse({
        'success': True,
        'service_name': service_name,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_count': total_count,
        'total_revenue': str(round(total_revenue, 2)),
        'rows': rows,
    })



@csrf_exempt

def api_list_complaint_types(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    
    company = user.profile.company
    if not company:
        return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
    
    from .models import ComplaintType
    types = ComplaintType.objects.filter(company=company, is_deleted=False).order_by('name')
    
    return JsonResponse({
        'success': True,
        'complaint_types': [{'id': str(t.id), 'name': t.name} for t in types]
    })


@csrf_exempt
def api_create_complaint_type(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    
    company = user.profile.company
    if not company:
        return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
    
    try:
        data = json.loads(request.body)
        name = data.get('name', '').strip()
        if not name:
            return JsonResponse({'success': False, 'message': 'Name is required'}, status=400)
        
        from .models import ComplaintType
        from core.functions import get_auto_id
        
        if ComplaintType.objects.filter(company=company, name__iexact=name, is_deleted=False).exists():
            return JsonResponse({'success': False, 'message': 'This complaint type already exists'}, status=400)
        
        complaint_type = ComplaintType.objects.create(
            company=company,
            name=name,
            auto_id=get_auto_id(ComplaintType)
        )
        return JsonResponse({
            'success': True,
            'complaint_type': {'id': str(complaint_type.id), 'name': complaint_type.name}
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_create_complaint(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    
    role = user.profile.role.name if user.profile.role else None
    branch = None
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        branch = user.managed_branch
    
    if not branch:
        return JsonResponse({'success': False, 'message': 'Only Branch Admin can create complaints'}, status=403)
    
    company = user.profile.company
    if not company:
        return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
    
    try:
        data = json.loads(request.body)
        complaint_type_id = data.get('complaint_type_id')
        priority = data.get('priority', 'low').lower()
        complaint_description = data.get('complaint', '').strip()
        
        if not complaint_type_id or not complaint_description:
            return JsonResponse({'success': False, 'message': 'Complaint type and description are required'}, status=400)
        
        if priority not in ['low', 'medium', 'high']:
            return JsonResponse({'success': False, 'message': 'Invalid priority level'}, status=400)
        
        from .models import ComplaintType, Complaint
        from core.functions import get_auto_id
        
        complaint_type = ComplaintType.objects.filter(id=complaint_type_id, company=company, is_deleted=False).first()
        if not complaint_type:
            return JsonResponse({'success': False, 'message': 'Invalid complaint type'}, status=400)
            
        complaint = Complaint.objects.create(
            company=company,
            branch=branch,
            complaint_type=complaint_type,
            priority=priority,
            complaint_description=complaint_description,
            status='new',
            auto_id=get_auto_id(Complaint)
        )
        
        return JsonResponse({
            'success': True,
            'message': 'Complaint created successfully',
            'complaint': {
                'id': str(complaint.id),
                'auto_id': complaint.auto_id,
                'complaint_type': complaint.complaint_type.name,
                'priority': complaint.priority,
                'complaint': complaint.complaint_description,
                'status': complaint.status,
                'branch': complaint.branch.name,
                'date_added': complaint.date_added.strftime('%d-%m-%Y')
            }
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_list_complaints(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    
    role = user.profile.role.name if user.profile.role else None
    company = user.profile.company
    if not company:
        return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
        
    from .models import Complaint
    from django.utils import timezone
    
    qs = Complaint.objects.filter(company=company, is_deleted=False).select_related('branch', 'complaint_type').order_by('-date_added', '-auto_id')
    
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
        qs = qs.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN':
        pass
    else:
        return JsonResponse({'success': False, 'message': 'Unauthorized role for viewing complaints'}, status=403)
        
    today = timezone.localtime(timezone.now()).date()
    complaints = []
    for c in qs:
        # Dynamic status evaluation
        if c.status == 'resolved':
            computed_status = 'resolved'
        else:
            added_date = timezone.localtime(c.date_added).date()
            if added_date == today:
                computed_status = 'new'
            else:
                computed_status = 'pending'
                
        complaints.append({
            'id': str(c.id),
            'auto_id': c.auto_id,
            'complaint_type_id': str(c.complaint_type.id),
            'complaint_type': c.complaint_type.name,
            'priority': c.priority,
            'complaint': c.complaint_description,
            'status': computed_status,
            'resolve_remarks': c.resolve_remarks or '',
            'branch': c.branch.name,
            'date_added': timezone.localtime(c.date_added).strftime('%d-%m-%Y')
        })
        
    return JsonResponse({
        'success': True,
        'complaints': complaints
    })


@csrf_exempt
def api_update_complaint_status(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    
    role = user.profile.role.name if user.profile.role else None
    if role != 'COMPANY_ADMIN':
        return JsonResponse({'success': False, 'message': 'Only Owner/Company Admin can resolve complaints'}, status=403)
        
    company = user.profile.company
    if not company:
        return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
        
    try:
        data = json.loads(request.body)
        complaint_id = data.get('complaint_id')
        status = data.get('status', '').lower().strip()
        remarks = data.get('remarks', data.get('resolve_remarks', '')).strip()
        
        if not complaint_id or not status:
            return JsonResponse({'success': False, 'message': 'Complaint ID and status are required'}, status=400)
            
        if status not in ['new', 'pending', 'resolved']:
            return JsonResponse({'success': False, 'message': 'Invalid status. Choose from: new, pending, resolved'}, status=400)
            
        from .models import Complaint
        complaint = Complaint.objects.filter(id=complaint_id, company=company, is_deleted=False).first()
        if not complaint:
            return JsonResponse({'success': False, 'message': 'Complaint not found'}, status=404)
            
        complaint.status = status
        if remarks:
            complaint.resolve_remarks = remarks
        complaint.save()
        
        return JsonResponse({
            'success': True,
            'message': f'Complaint status updated to {status}',
            'complaint': {
                'id': str(complaint.id),
                'auto_id': complaint.auto_id,
                'status': complaint.status,
                'resolve_remarks': complaint.resolve_remarks or ''
            }
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_list_suppliers(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
    
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from master.models import Supplier
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
            
        suppliers = Supplier.objects.filter(company=company, is_deleted=False).order_by('name')
        supplier_list = [{
            'id': str(s.id),
            'name': s.name,
            'address': s.address,
            'gst_no': s.gst_no or '',
            'phone_no': s.phone_no,
            'is_active': s.is_active
        } for s in suppliers]
        
        return JsonResponse({'success': True, 'suppliers': supplier_list})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_create_supplier(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from master.models import Supplier
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
            
        data = json.loads(request.body)
        supplier_id = data.get('id')
        name = data.get('name', '').strip()
        address = data.get('address', '').strip()
        gst_no = data.get('gst_no', '').strip() or None
        phone_no = data.get('phone_no', '').strip()
        is_active = data.get('is_active', True)
        supplier_type = data.get('supplier_type', 'cash')
        credit_limit = Decimal(str(data.get('credit_limit', 0))) if data.get('credit_limit') is not None else Decimal('0.00')
        credit_days = int(data.get('credit_days', 30)) if data.get('credit_days') is not None else 30
        no_of_invoices = int(data.get('no_of_invoices', 0)) if data.get('no_of_invoices') is not None else 0
        payables = Decimal(str(data.get('payables', 0))) if data.get('payables') is not None else Decimal('0.00')
        
        if not name or not address or not phone_no:
            return JsonResponse({'success': False, 'message': 'Name, address, and phone number are required'}, status=400)
            
        if supplier_id:
            # Edit
            supplier = Supplier.objects.get(id=supplier_id, company=company, is_deleted=False)
            supplier.name = name
            supplier.address = address
            supplier.gst_no = gst_no
            supplier.phone_no = phone_no
            supplier.supplier_type = supplier_type
            supplier.credit_limit = credit_limit
            supplier.credit_days = credit_days
            supplier.no_of_invoices = no_of_invoices
            supplier.payables = payables
            supplier.is_active = is_active
            supplier.updater = user
            supplier.save()
            msg = "Supplier updated successfully"
        else:
            # Create
            if Supplier.objects.filter(company=company, name__iexact=name, is_deleted=False).exists():
                return JsonResponse({'success': False, 'message': 'A supplier with this name already exists'}, status=400)
                
            supplier = Supplier.objects.create(
                auto_id=get_auto_id(Supplier),
                company=company,
                name=name,
                address=address,
                gst_no=gst_no,
                phone_no=phone_no,
                supplier_type=supplier_type,
                credit_limit=credit_limit,
                credit_days=credit_days,
                no_of_invoices=no_of_invoices,
                payables=payables,
                is_active=is_active,
                creator=user
            )
            msg = "Supplier created successfully"
            
        return JsonResponse({
            'success': True,
            'message': msg,
            'supplier': {
                'id': str(supplier.id),
                'name': supplier.name,
                'address': supplier.address,
                'gst_no': supplier.gst_no or '',
                'phone_no': supplier.phone_no,
                'supplier_type': supplier.supplier_type,
                'credit_limit': float(supplier.credit_limit or 0),
                'credit_days': supplier.credit_days,
                'no_of_invoices': supplier.no_of_invoices,
                'payables': float(supplier.payables or 0),
                'is_active': supplier.is_active
            }
        })
    except Supplier.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Supplier not found'}, status=404)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_delete_supplier(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from master.models import Supplier
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
            
        data = json.loads(request.body)
        supplier_id = data.get('id')
        if not supplier_id:
            return JsonResponse({'success': False, 'message': 'id is required'}, status=400)
            
        supplier = Supplier.objects.get(id=supplier_id, company=company, is_deleted=False)
        supplier.is_deleted = True
        supplier.updater = user
        supplier.save()
        
        return JsonResponse({'success': True, 'message': 'Supplier deleted successfully'})
    except Supplier.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Supplier not found'}, status=404)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


def api_get_expense_heads(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
    
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from master.models import ExpenseHead
        from django.db.models import Q
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if not company and getattr(user, 'managed_branch', None):
            company = user.managed_branch.company

        if not company:
            heads = ExpenseHead.objects.filter(is_deleted=False).exclude(name__iexact='Purchase').order_by('name')
        else:
            heads = ExpenseHead.objects.filter(Q(company=company) | Q(company__isnull=True), is_deleted=False).exclude(name__iexact='Purchase').order_by('name')
        
        seen_names = set()
        unique_heads = []
        for h in heads:
            norm_name = (h.name or '').strip().lower()
            norm_clean = norm_name.replace('&', 'and')
            if (
                norm_name
                and norm_name not in seen_names
                and norm_name != 'purchase'
                and norm_clean not in ['salary', 'salary advance']
            ):
                seen_names.add(norm_name)
                unique_heads.append(h)

        # Ensure only 'Salary & Wages' is present
        required_heads = ['Salary & Wages']
        for req in required_heads:
            norm_req = req.strip().lower()
            if norm_req not in seen_names:
                req_head = ExpenseHead.objects.filter(
                    Q(company=company) | Q(company__isnull=True),
                    name__iexact=req,
                    is_deleted=False
                ).first()
                if not req_head and company:
                    from core.functions import get_auto_id
                    req_head = ExpenseHead.objects.create(
                        name=req,
                        company=company,
                        auto_id=get_auto_id(ExpenseHead),
                        creator=user
                    )
                if req_head:
                    seen_names.add(norm_req)
                    unique_heads.append(req_head)

        head_list = [{'id': str(h.id), 'name': h.name, 'is_deletable': h.is_deletable} for h in unique_heads]
        return JsonResponse({'success': True, 'expense_heads': head_list})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_get_expense_items_by_head(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    expense_head_id = request.GET.get('expense_head_id')
    if not expense_head_id:
        return JsonResponse({'success': False, 'message': 'expense_head_id parameter is required'}, status=400)
        
    try:
        from master.models import ExpenseHead, Expense
        from client_management.models import Stock
        from django.db.models import Q
        from django.shortcuts import get_object_or_404

        head = get_object_or_404(ExpenseHead, Q(company=getattr(getattr(user, 'profile', None), 'company', None)) | Q(company__isnull=True), id=expense_head_id, is_deleted=False)

        company = getattr(getattr(user, 'profile', None), 'company', None)
        if not company and getattr(user, 'managed_branch', None):
            company = user.managed_branch.company
        normalized_head_name = ' '.join(
            head.name.strip().lower().replace('&', 'and').split()
        )
        if normalized_head_name in {'salary and wages', 'salary', 'salary advance'}:
            from client_management.models import Branch, Staff

            staff_qs = Staff.objects.filter(
                company=company,
                is_deleted=False,
            ).order_by('name')
            branch = getattr(user, 'managed_branch', None)
            requested_branch_id = request.GET.get('branch_id')
            if branch:
                staff_qs = staff_qs.filter(branch=branch)
            elif requested_branch_id:
                staff_qs = staff_qs.filter(
                    branch__in=Branch.objects.filter(
                        id=requested_branch_id,
                        company=company,
                        is_deleted=False,
                    )
                )

            staff_items = []
            staff_names = []
            for staff in staff_qs:
                if staff.name and staff.name.strip():
                    name_str = staff.name.strip()
                    if name_str not in staff_names:
                        staff_names.append(name_str)
                    staff_items.append({
                        'id': str(staff.id),
                        'name': name_str,
                        'employee_id': staff.employee_id or '',
                        'salary_mode': staff.salary_mode,
                        'monthly_salary': float(staff.monthly_salary or 0),
                        'daily_wage': float(staff.daily_wage or 0),
                    })

            staff_names = sorted(staff_names, key=str.casefold)
            return JsonResponse({
                'success': True,
                'expense_head_id': str(head.id),
                'expense_head_name': head.name,
                'items': staff_names,
                'staffs': staff_items,
                'is_salary_head': True,
                'salary_type': 'ADVANCE' if normalized_head_name == 'salary advance' else 'SALARY',
            })
        
        items_set = set()

        # 1. Fetch from Expense model under this head (by FK or by matching name)
        expenses = Expense.objects.filter(
            Q(expense_head=head) | Q(expense_head__name__iexact=head.name),
            is_deleted=False
        ).order_by('name')
        for e in expenses:
            if e.name and e.name.strip():
                items_set.add(e.name.strip())

        # 2. Fetch from Stock model under this head (by FK or by matching name)
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if not company and hasattr(user, 'managed_branch') and user.managed_branch:
            company = user.managed_branch.company

        stock_qs = Stock.objects.filter(
            Q(expense_head=head) | Q(expense_head__name__iexact=head.name),
            is_deleted=False
        )
        if company:
            stock_qs = stock_qs.filter(company=company)
        else:
            stock_qs = stock_qs.none()
        for s in stock_qs:
            if s.item_name and s.item_name.strip():
                items_set.add(s.item_name.strip())

        items_list = sorted(list(items_set))
        return JsonResponse({
            'success': True,
            'expense_head_id': str(head.id),
            'expense_head_name': head.name,
            'items': items_list
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_get_all_expenses(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from master.models import ExpenseEntry
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
            
        qs = ExpenseEntry.objects.filter(
            company=company,
            is_deleted=False
        ).select_related('expense', 'expense__expense_head', 'supplier', 'branch').order_by('-expense_date', '-id')
        
        if hasattr(user, 'managed_branch') and user.managed_branch:
            qs = qs.filter(branch=user.managed_branch)
        else:
            branch_id = request.GET.get('branch_id', '').strip()
            if branch_id and branch_id.lower() != 'all':
                qs = qs.filter(branch_id=branch_id)
                
        from_date = request.GET.get('from_date', '').strip()
        to_date = request.GET.get('to_date', '').strip()
        if from_date:
            qs = qs.filter(expense_date__gte=from_date)
        if to_date:
            qs = qs.filter(expense_date__lte=to_date)

        search = request.GET.get('search', '').strip()
        if search:
            from django.db.models import Q
            qs = qs.filter(
                Q(expense__name__icontains=search) |
                Q(expense__expense_head__name__icontains=search) |
                Q(remarks__icontains=search)
            )

        expense_list = []
        for e in qs:
            expense_list.append({
                'id': str(e.id),
                'expense_head_name': e.expense.expense_head.name if (e.expense and e.expense.expense_head) else 'General',
                'expense_name': e.expense.name if e.expense else '',
                'amount': str(e.amount or 0),
                'paid_amount': str(e.paid_amount or 0),
                'balance_amount': str((e.amount or 0) - (e.paid_amount or 0)),
                'expense_date': e.expense_date.strftime('%Y-%m-%d') if e.expense_date else '',
                'remarks': e.remarks or '',
                'supplier_name': e.supplier.name if e.supplier else 'N/A',
                'branch_name': e.branch.name if e.branch else 'N/A',
                'payment_mode': e.payment_mode or 'CASH',
                'payment_mode_display': e.get_payment_mode_display() if hasattr(e, 'get_payment_mode_display') else (e.payment_mode or 'Cash'),
            })
            
        return JsonResponse({'success': True, 'expenses': expense_list})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_list_purchase_expenses(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from master.models import ExpenseEntry
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
            
        role = user.profile.role.name if user.profile.role else None
        
        # Filter expenses where head is 'purchase'
        qs = ExpenseEntry.objects.filter(
            company=company,
            expense__expense_head__name__iexact='purchase',
            is_deleted=False
        ).select_related('expense', 'expense__expense_head', 'supplier', 'branch').order_by('-expense_date', '-auto_id')
        
        # If user is a branch admin, filter by branch
        if hasattr(user, 'managed_branch') and user.managed_branch:
            qs = qs.filter(branch=user.managed_branch)
            
        expense_list = []
        for e in qs:
            expense_list.append({
                'id': str(e.id),
                'expense_name': e.expense.name,
                'amount': str(e.amount or 0),
                'paid_amount': str(e.paid_amount or 0),
                'balance_amount': str((e.amount or 0) - (e.paid_amount or 0)),
                'expense_date': e.expense_date.strftime('%Y-%m-%d'),
                'remarks': e.remarks or '',
                'supplier_name': e.supplier.name if e.supplier else 'N/A',
                'branch_name': e.branch.name if e.branch else 'N/A',
                'payment_mode': e.payment_mode or 'CASH',
                'payment_mode_display': e.get_payment_mode_display() if hasattr(e, 'get_payment_mode_display') else (e.payment_mode or 'Cash'),
            })
            
        return JsonResponse({'success': True, 'purchase_expenses': expense_list})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_update_purchase_expense_payment(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from master.models import ExpenseEntry
        from decimal import Decimal
        
        data = json.loads(request.body)
        expense_id = data.get('id')
        additional_paid = data.get('additional_paid')
        
        if not expense_id or additional_paid is None:
            return JsonResponse({'success': False, 'message': 'id and additional_paid are required'}, status=400)
            
        additional_paid = Decimal(str(additional_paid))
        if additional_paid <= 0:
            return JsonResponse({'success': False, 'message': 'additional_paid must be greater than zero'}, status=400)
            
        company = getattr(getattr(user, 'profile', None), 'company', None)
        expense = ExpenseEntry.objects.get(id=expense_id, company=company, is_deleted=False)
        
        new_paid_amount = (expense.paid_amount or 0) + additional_paid
        if new_paid_amount > (expense.amount or 0):
            return JsonResponse({
                'success': False, 
                'message': f'Paid amount ({new_paid_amount}) cannot exceed total expense amount ({expense.amount or 0})'
            }, status=400)
            
        expense.paid_amount = new_paid_amount
        expense.updater = user
        expense.save()
        
        return JsonResponse({
            'success': True, 
            'message': 'Payment updated successfully',
            'paid_amount': str(expense.paid_amount),
            'balance_amount': str((expense.amount or 0) - expense.paid_amount)
        })
    except ExpenseEntry.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Expense entry not found'}, status=404)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_create_expense_entry(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from master.models import ExpenseHead, Expense, ExpenseEntry
        from .models import Branch
        from django.shortcuts import get_object_or_404
        
        data = json.loads(request.body)
        expense_head_id = data.get('expense_head_id')
        expense_name = data.get('expense_name')
        amount = data.get('amount')
        expense_date = data.get('expense_date') or data.get('date')  # 'yyyy-mm-dd'
        remarks = data.get('remarks', '')
        
        if not expense_head_id or not expense_name or not amount or not expense_date:
            return JsonResponse({'success': False, 'message': 'expense_head_id, expense_name, amount, and date are required'}, status=400)
            
        role = user.profile.role.name if user.profile.role else None
        company = user.profile.company
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
            
        branch = None
        if hasattr(user, 'managed_branch') and user.managed_branch:
            branch = user.managed_branch
        elif role == 'COMPANY_ADMIN':
            branch_id = data.get('branch_id')
            if branch_id:
                branch = get_object_or_404(Branch, id=branch_id, company=company)
            else:
                branch = company.branches.filter(is_deleted=False).first()
                
        if not branch:
            return JsonResponse({'success': False, 'message': 'No branch associated with user'}, status=400)
            
        # Get or create the Expense
        try:
            expense_head = ExpenseHead.objects.get(id=expense_head_id)
        except Exception:
            return JsonResponse({'success': False, 'message': f'Expense Head not found for ID: {expense_head_id}'}, status=400)

        normalized_head_name = ' '.join(
            expense_head.name.strip().lower().replace('&', 'and').split()
        )
        is_salary_head = normalized_head_name in {'salary and wages', 'salary', 'salary advance'}
        
        staff_obj = None
        salary_type = None
        salary_month_date = None

        if is_salary_head:
            from client_management.models import Staff
            from datetime import date as d_date
            
            staff_id = data.get('staff_id')
            if staff_id:
                staff_obj = Staff.objects.filter(id=staff_id, company=company, is_deleted=False).first()
            if not staff_obj and expense_name:
                staff_obj = Staff.objects.filter(
                    company=company,
                    is_deleted=False,
                    name__iexact=str(expense_name).strip()
                ).first()

            if not staff_obj:
                return JsonResponse({
                    'success': False,
                    'message': 'Select a valid staff member for salary expenses.',
                }, status=400)

            # Determine payment type: 'SALARY' or 'ADVANCE'
            req_pay_type = (data.get('salary_payment_type') or '').upper()
            if req_pay_type in ['SALARY', 'ADVANCE']:
                salary_type = req_pay_type
            elif normalized_head_name == 'salary advance' or 'advance' in str(expense_name).lower():
                salary_type = 'ADVANCE'
            else:
                salary_type = 'SALARY'

            # Determine salary month
            raw_month = data.get('salary_month')
            if raw_month:
                try:
                    parts = str(raw_month).split('-')
                    y = int(parts[0])
                    m = int(parts[1])
                    salary_month_date = d_date(y, m, 1)
                except Exception:
                    salary_month_date = None
            if not salary_month_date:
                try:
                    exp_dt = datetime.strptime(str(expense_date), '%Y-%m-%d').date()
                    salary_month_date = d_date(exp_dt.year, exp_dt.month, 1)
                except Exception:
                    now_d = timezone.now().date()
                    salary_month_date = d_date(now_d.year, now_d.month, 1)

            if not expense_name or expense_name == staff_obj.name:
                expense_name = staff_obj.name

        expense = Expense.objects.filter(
            expense_head=expense_head,
            name__iexact=str(expense_name).strip(),
            is_deleted=False
        ).first()

        if not expense:
            expense = Expense.objects.create(
                auto_id=get_auto_id(Expense),
                creator=user,
                expense_head=expense_head,
                name=str(expense_name).strip()
            )
        
        supplier = None
        supplier_id = data.get('supplier_id')
        if supplier_id:
            from master.models import Supplier
            supplier = Supplier.objects.filter(id=supplier_id, is_deleted=False).first()

        paid_amount_raw = data.get('paid_amount')
        if paid_amount_raw is not None and str(paid_amount_raw).strip() != '':
            try:
                paid_amount = float(paid_amount_raw)
            except (ValueError, TypeError):
                paid_amount = float(amount)
        else:
            paid_amount = float(amount)

        bank_account = None
        bank_account_id = data.get('bank_account_id')
        raw_payment_mode = (data.get('payment_mode') or 'CASH').strip().upper()
        if raw_payment_mode in ('DIGITAL', 'DIGITAL_PAYMENTS', 'UPI', 'GPAY'):
            raw_payment_mode = 'DIGITAL_PAYMENT'
        if raw_payment_mode not in ('CASH', 'DIGITAL_PAYMENT', 'CARD', 'BANK'):
            raw_payment_mode = 'CASH'
        payment_mode = raw_payment_mode
        if bank_account_id and payment_mode == 'BANK':
            from master.models import BankAccount
            bank_account = BankAccount.objects.filter(id=bank_account_id, company=company, is_deleted=False).first()
            if bank_account:
                bank_account.current_balance = Decimal(str(bank_account.current_balance)) - Decimal(str(paid_amount))
                bank_account.save()
            
        # Create ExpenseEntry
        entry = ExpenseEntry.objects.create(
            auto_id=get_auto_id(ExpenseEntry),
            creator=user,
            company=company,
            branch=branch,
            expense=expense,
            amount=float(amount),
            expense_date=expense_date,
            remarks=remarks,
            supplier=supplier,
            paid_amount=paid_amount,
            payment_mode=payment_mode,
            bank_account=bank_account,
            staff=staff_obj,
            salary_payment_type=salary_type,
            salary_month=salary_month_date
        )

        # Auto-update payslip record if staff expense
        if staff_obj and salary_month_date:
            try:
                from .views import _get_staff_payslip_data
                _get_staff_payslip_data(company, staff_obj, salary_month_date.year, salary_month_date.month)
            except Exception:
                pass
        
        return JsonResponse({
            'success': True,
            'message': 'Expense created successfully',
            'expense_entry_id': str(entry.id)
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_delete_expense_entry(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    from client_management.permissions import user_has_permission
    if not user_has_permission(user, 'expense', 'delete'):
        return JsonResponse({'success': False, 'message': 'Permission denied to delete expense'}, status=403)

    try:
        from master.models import ExpenseEntry
        data = json.loads(request.body)
        expense_id = data.get('id') or data.get('expense_id')
        if not expense_id:
            return JsonResponse({'success': False, 'message': 'Expense ID is required'}, status=400)
            
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
            
        qs = ExpenseEntry.objects.filter(id=expense_id, company=company, is_deleted=False)
        if hasattr(user, 'managed_branch') and user.managed_branch:
            qs = qs.filter(branch=user.managed_branch)
            
        entry = qs.first()
        if not entry:
            return JsonResponse({'success': False, 'message': 'Expense record not found or permission denied'}, status=404)
            
        entry.is_deleted = True
        entry.updater = user
        entry.save()
        
        return JsonResponse({'success': True, 'message': 'Expense deleted successfully'})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_get_staff_list(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from .models import Staff
        company = user.profile.company
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
            
        role = user.profile.role.name if user.profile.role else None
        staffs = Staff.objects.filter(company=company, is_deleted=False)
        
        # If Branch Admin/Staff, restrict to their managed branch
        if role in ['BRANCH_ADMIN', 'BRANCH_MANAGER', 'MARKETING', 'CLERICAL', 'SERVICE']:
            if hasattr(user, 'managed_branch') and user.managed_branch:
                staffs = staffs.filter(branch=user.managed_branch)
            elif hasattr(user, 'staff_profile') and user.staff_profile and user.staff_profile.branch:
                staffs = staffs.filter(branch=user.staff_profile.branch)
                
        staff_list = [{
            'id': str(s.id),
            'name': s.name,
            'employee_id': s.employee_id or '',
            'branch_id': str(s.branch_id) if s.branch_id else '',
            'branch_name': s.branch.name if s.branch else '',
            'salary_mode': s.salary_mode,
            'monthly_salary': float(s.monthly_salary or 0),
            'daily_wage': float(s.daily_wage or 0),
            'designation': getattr(s, 'designation', '') or (s.role.name if getattr(s, 'role', None) else ''),
        } for s in staffs.order_by('name')]
        
        return JsonResponse({'success': True, 'staffs': staff_list})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_get_staff_leaves(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from .models import StaffLeave
        company = user.profile.company
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
            
        role = user.profile.role.name if user.profile.role else None
        leaves = StaffLeave.objects.filter(staff__company=company, is_deleted=False)
        
        if hasattr(user, 'staff_profile') and user.staff_profile:
            leaves = leaves.filter(staff=user.staff_profile)
        elif role == 'BRANCH_ADMIN':
            if hasattr(user, 'managed_branch') and user.managed_branch:
                leaves = leaves.filter(staff__branch=user.managed_branch)
                
        leave_list = [{
            'id': str(l.id),
            'staff_name': l.staff.name,
            'employee_id': l.staff.employee_id,
            'branch_name': l.staff.branch.name if l.staff.branch else '',
            'start_date': str(l.start_date),
            'end_date': str(l.end_date),
            'reason': l.reason or '',
            'remarks': l.remarks or '',
            'status': l.status
        } for l in leaves.order_by('-start_date')]
        
        return JsonResponse({'success': True, 'leaves': leave_list})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_create_staff_leave(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from .models import Staff, StaffLeave
        from django.shortcuts import get_object_or_404
        
        data = json.loads(request.body)
        staff_id = data.get('staff_id')
        start_date = data.get('start_date')
        end_date = data.get('end_date')
        reason = data.get('reason', '')
        remarks = data.get('remarks', '')
        status = data.get('status', 'APPROVED')
        
        company = user.profile.company
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
            
        role = user.profile.role.name if user.profile.role else None
        
        if not staff_id:
            if hasattr(user, 'staff_profile') and user.staff_profile:
                staff = user.staff_profile
            else:
                return JsonResponse({'success': False, 'message': 'staff_id is required'}, status=400)
        else:
            staff = get_object_or_404(Staff, id=staff_id, company=company, is_deleted=False)
            
        if not start_date or not end_date:
            return JsonResponse({'success': False, 'message': 'start_date and end_date are required'}, status=400)
        
        # Verify branch scope if they are branch admin
        role = user.profile.role.name if user.profile.role else None
        if role in ['BRANCH_ADMIN', 'BRANCH_MANAGER', 'MARKETING', 'CLERICAL', 'SERVICE']:
            user_branch = None
            if hasattr(user, 'managed_branch') and user.managed_branch:
                user_branch = user.managed_branch
            elif hasattr(user, 'staff_profile') and user.staff_profile and user.staff_profile.branch:
                user_branch = user.staff_profile.branch
            
            if user_branch and staff.branch != user_branch:
                return JsonResponse({'success': False, 'message': 'Permission denied for this branch staff member'}, status=403)
                
        # Create StaffLeave
        leave = StaffLeave.objects.create(
            auto_id=get_auto_id(StaffLeave),
            creator=user,
            staff=staff,
            start_date=start_date,
            end_date=end_date,
            reason=reason,
            remarks=remarks,
            status=status
        )
        
        return JsonResponse({
            'success': True,
            'message': 'Staff leave recorded successfully',
            'leave_id': str(leave.id)
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_get_bank_accounts(request):
    """
    Returns active bank accounts for the user's company.
    """
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    company = getattr(getattr(user, 'profile', None), 'company', None)
    if not company and getattr(user, 'managed_branch', None):
        company = user.managed_branch.company
    if not company:
        return JsonResponse({'success': False, 'message': 'No company found'}, status=400)

    from master.models import BankAccount
    accounts = BankAccount.objects.filter(company=company, is_active=True, is_deleted=False).order_by('bank_name')
    return JsonResponse({
        'success': True,
        'bank_accounts': [
            {
                'id': str(b.id),
                'bank_name': b.bank_name,
                'account_number': b.account_number,
                'branch_name': b.branch_name or '',
                'current_balance': float(b.current_balance or 0),
            } for b in accounts
        ]
    })


@csrf_exempt
def api_staff_payslip_list(request):
    """
    Returns monthly payslips and payroll summary for mobile app.
    Query params:
      - year: int (default current)
      - month: int (1-12, default current)
      - branch_id: uuid (optional)
      - search: string (optional)
    """
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    company = getattr(getattr(user, 'profile', None), 'company', None)
    if not company and getattr(user, 'managed_branch', None):
        company = user.managed_branch.company
    if not company:
        return JsonResponse({'success': False, 'message': 'No company found for user'}, status=400)

    from datetime import date as d_date
    from django.utils import timezone
    now_dt = timezone.now().date()

    try:
        year = int(request.GET.get('year', now_dt.year))
        month = int(request.GET.get('month', now_dt.month))
    except (ValueError, TypeError):
        year, month = now_dt.year, now_dt.month

    if month < 1: month = 1
    if month > 12: month = 12

    from .models import Staff, Branch
    from .views import _get_staff_payslip_data
    from django.db.models import Q

    role = getattr(getattr(user, 'profile', None), 'role', None)
    role_name = role.name if role else None

    branch_id = request.GET.get('branch_id', '').strip()
    staff_qs = Staff.objects.filter(company=company, is_deleted=False).select_related('branch')

    if role_name != 'COMPANY_ADMIN':
        managed_branch = getattr(user, 'managed_branch', None)
        if not managed_branch and hasattr(user, 'staff_profile') and user.staff_profile and user.staff_profile.branch:
            managed_branch = user.staff_profile.branch
        if managed_branch:
            staff_qs = staff_qs.filter(branch=managed_branch)
    elif branch_id and branch_id.lower() != 'all':
        staff_qs = staff_qs.filter(branch_id=branch_id)

    search = request.GET.get('search', '').strip()
    if search:
        staff_qs = staff_qs.filter(Q(name__icontains=search) | Q(employee_id__icontains=search))

    staff_qs = staff_qs.order_by('name')

    currency_symbol = '₹'
    if company and getattr(company, 'country', None) and company.country.currency_symbol:
        currency_symbol = company.country.currency_symbol

    tot_gross = Decimal('0.00')
    tot_advance = Decimal('0.00')
    tot_net = Decimal('0.00')
    tot_paid = Decimal('0.00')
    tot_balance = Decimal('0.00')

    payslip_rows = []
    for st in staff_qs:
        data = _get_staff_payslip_data(company, st, year, month)
        tot_gross += data['gross_salary']
        tot_advance += data['advance_deduction']
        tot_net += data['net_salary']
        tot_paid += data['paid_amount']
        tot_balance += data['balance_amount']

        p_obj = data.get('payslip')
        payslip_rows.append({
            'staff_id': str(st.id),
            'name': st.name,
            'employee_id': st.employee_id or '',
            'branch_name': st.branch.name if st.branch else '',
            'salary_mode': st.salary_mode,
            'salary_mode_display': st.get_salary_mode_display(),
            'basic_salary': float(data['basic_salary']),
            'daily_wage_rate': float(data['daily_wage_rate']),
            'working_days': float(data['working_days']),
            'leave_days': float(data['leave_days']),
            'allowances': float(data['allowances']),
            'commissions': float(data['commissions']),
            'gross_salary': float(data['gross_salary']),
            'advance_deduction': float(data['advance_deduction']),
            'other_deductions': float(data['other_deductions']),
            'total_deductions': float(data['total_deductions']),
            'net_salary': float(data['net_salary']),
            'paid_amount': float(data['paid_amount']),
            'balance_amount': float(data['balance_amount']),
            'payment_status': data['payment_status'],
            'payslip_number': p_obj.payslip_number if p_obj else f"PAY-{year}{month:02d}-{st.employee_id or st.id.hex[:6].upper()}",
            'remarks': data.get('remarks') or '',
            'advances': [
                {
                    'id': a['id'],
                    'date': a['date'].strftime('%Y-%m-%d') if hasattr(a['date'], 'strftime') else str(a['date']),
                    'amount': float(a['amount']),
                    'mode': a.get('mode', 'CASH'),
                    'remarks': a.get('remarks', '')
                } for a in data.get('advances_list', [])
            ],
            'payments': [
                {
                    'id': p['id'],
                    'date': p['date'].strftime('%Y-%m-%d') if hasattr(p['date'], 'strftime') else str(p['date']),
                    'amount': float(p['amount']),
                    'mode': p.get('mode', 'CASH'),
                    'remarks': p.get('remarks', '')
                } for p in data.get('payments_list', [])
            ]
        })

    month_date = d_date(year, month, 1)

    return JsonResponse({
        'success': True,
        'year': year,
        'month': month,
        'month_name': month_date.strftime('%B %Y'),
        'currency_symbol': currency_symbol,
        'summary': {
            'total_gross': float(tot_gross),
            'total_advance': float(tot_advance),
            'total_net': float(tot_net),
            'total_paid': float(tot_paid),
            'total_balance': float(tot_balance),
            'total_staff': len(payslip_rows),
        },
        'payslips': payslip_rows
    })


@csrf_exempt
def api_staff_payslip_pdf(request):
    """
    Returns the binary PDF of a staff payslip.
    Query params:
      - staff_id: uuid
      - year: int
      - month: int
    """
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    company = getattr(getattr(user, 'profile', None), 'company', None)
    if not company and getattr(user, 'managed_branch', None):
        company = user.managed_branch.company
    if not company:
        return JsonResponse({'success': False, 'message': 'No company found'}, status=400)

    staff_id = request.GET.get('staff_id')
    if not staff_id:
        return JsonResponse({'success': False, 'message': 'staff_id is required'}, status=400)

    from django.shortcuts import get_object_or_404
    from .models import Staff, StaffPayslip
    staff = get_object_or_404(Staff, id=staff_id, company=company, is_deleted=False)

    from django.utils import timezone
    now_dt = timezone.now().date()
    try:
        year = int(request.GET.get('year', now_dt.year))
        month = int(request.GET.get('month', now_dt.month))
    except (ValueError, TypeError):
        year, month = now_dt.year, now_dt.month

    from .views import _get_staff_payslip_data
    from datetime import date as d_date
    import os, sys
    if sys.platform == 'darwin':
        os.environ['DYLD_FALLBACK_LIBRARY_PATH'] = '/opt/homebrew/lib:' + os.environ.get('DYLD_FALLBACK_LIBRARY_PATH', '')
    from weasyprint import HTML
    from django.template.loader import render_to_string
    from django.http import HttpResponse

    data = _get_staff_payslip_data(company, staff, year, month)

    month_start = d_date(year, month, 1)
    payslip = data.get('payslip')
    if not payslip:
        from core.functions import get_auto_id
        payslip = StaffPayslip.objects.create(
            auto_id=get_auto_id(StaffPayslip),
            creator=user,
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
            remarks=data.get('remarks') or '',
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
        'generated_date': timezone.now().date().strftime('%d %b %Y'),
    }

    html_content = render_to_string('staff/payslip_pdf.html', context)
    pdf_bytes = HTML(string=html_content, base_url=request.build_absolute_uri('/')).write_pdf()

    filename = f"Payslip_{staff.name.replace(' ', '_')}_{year}_{month:02d}.pdf"
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return response


@csrf_exempt
def api_record_payslip_payment(request):
    """
    Quick pay salary or advance for a staff member.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    company = getattr(getattr(user, 'profile', None), 'company', None)
    if not company and getattr(user, 'managed_branch', None):
        company = user.managed_branch.company
    if not company:
        return JsonResponse({'success': False, 'message': 'No company found'}, status=400)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'success': False, 'message': 'Invalid JSON body'}, status=400)

    staff_id = data.get('staff_id')
    pay_type = (data.get('pay_type') or 'SALARY').upper() # 'SALARY' or 'ADVANCE'
    amount_raw = data.get('amount')
    payment_mode = (data.get('payment_mode') or 'CASH').upper()
    bank_account_id = data.get('bank_account_id')
    expense_date = data.get('expense_date') or timezone.now().date().strftime('%Y-%m-%d')
    remarks = data.get('remarks', '').strip()

    from datetime import date as d_date
    now_dt = timezone.now().date()
    try:
        year = int(data.get('year', now_dt.year))
        month = int(data.get('month', now_dt.month))
    except (ValueError, TypeError):
        year, month = now_dt.year, now_dt.month

    from django.shortcuts import get_object_or_404
    from .models import Staff
    staff = get_object_or_404(Staff, id=staff_id, company=company, is_deleted=False)

    try:
        amount = Decimal(str(amount_raw))
        if amount <= 0:
            return JsonResponse({'success': False, 'message': 'Amount must be greater than zero'}, status=400)
    except Exception:
        return JsonResponse({'success': False, 'message': 'Invalid amount'}, status=400)

    from master.models import ExpenseHead, Expense, ExpenseEntry, BankAccount
    from core.functions import get_auto_id

    head_name = 'Salary & Wages'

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
            creator=user
        )

    expense, _ = Expense.objects.get_or_create(
        expense_head=head,
        name=staff.name,
        defaults={'auto_id': get_auto_id(Expense), 'creator': user}
    )

    bank_account = None
    if payment_mode == 'BANK':
        if not bank_account_id:
            return JsonResponse({'success': False, 'message': 'Please select a bank account'}, status=400)
        bank_account = get_object_or_404(BankAccount, id=bank_account_id, company=company, is_deleted=False)
        bank_account.current_balance = Decimal(str(bank_account.current_balance)) - amount
        bank_account.save()
    else:
        payment_mode = 'CASH'

    salary_month_date = d_date(year, month, 1)
    type_display = 'Salary Advance' if pay_type == 'ADVANCE' else 'Salary'

    entry = ExpenseEntry.objects.create(
        auto_id=get_auto_id(ExpenseEntry),
        creator=user,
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

    from .views import _get_staff_payslip_data
    updated_data = _get_staff_payslip_data(company, staff, year, month)

    return JsonResponse({
        'success': True,
        'message': f'Successfully recorded {head_name} of {amount} for {staff.name}',
        'expense_entry_id': str(entry.id),
        'paid_amount': float(updated_data['paid_amount']),
        'balance_amount': float(updated_data['balance_amount']),
        'payment_status': updated_data['payment_status'],
    })


@csrf_exempt
def api_get_stock_list(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from .models import Stock
        from django.db.models import Q
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if company:
            stocks = Stock.objects.filter(
                company=company,
                is_deleted=False
            ).select_related('expense_head', 'group', 'sub_group', 'supplier').order_by('item_name')
        else:
            stocks = Stock.objects.none()

        is_india = True
        if company and company.country and company.country.name.strip().lower() != 'india':
            is_india = False

        stock_list = [{
            'id': str(s.id),
            'item_name': s.item_name,
            'product_code': s.product_code or '',
            'part_number': s.part_number or '',
            'alternate_part_number': s.alternate_part_number or '',
            'brand': s.brand or '',
            'country_of_origin': s.country_of_origin or '',
            'supplier_id': str(s.supplier.id) if s.supplier else None,
            'supplier_name': s.supplier_name or (s.supplier.name if s.supplier else ''),
            'group_id': str(s.group.id) if s.group else None,
            'group_name': s.group.name if s.group else None,
            'sub_group_id': str(s.sub_group.id) if s.sub_group else None,
            'sub_group_name': s.sub_group.name if s.sub_group else None,
            'unit': s.unit,
            'unit_display': s.get_unit_display(),
            'base_unit': s.base_unit or s.unit,
            'main_unit': s.main_unit or s.unit,
            'conversion_count': float(s.conversion_count) if s.conversion_count else 1.0,
            'quantity': float(s.quantity) if s.quantity else 0.0,
            'purchase_rate': float(s.purchase_rate or 0.0),
            'selling_price': float(s.selling_price or 0.0),
            'is_trading': bool(s.is_trading),
            'is_operational': bool(s.is_operational),
            'critical_level': float(s.critical_level) if s.critical_level else 0.0,
            'is_low_stock': (float(s.quantity or 0) <= float(s.critical_level or 0)) if s.critical_level else False,
            'expense_head_id': str(s.expense_head.id) if s.expense_head else None,
            'expense_head_name': s.expense_head.name if s.expense_head else None,
            'hsn_code': s.hsn_code or '',
            'barcode': s.barcode or '',
            'vat_percent': float(getattr(s, 'vat_percent', 0) or 0),
            'cgst_percent': float(s.cgst_percent) if s.cgst_percent else 0.0,
            'sgst_percent': float(s.sgst_percent) if s.sgst_percent else 0.0,
            'igst_percent': float(s.igst_percent) if s.igst_percent else 0.0,
            'tax_percent': float(getattr(s, 'vat_percent', 0) or 0) or (float((s.cgst_percent or 0) + (s.sgst_percent or 0)) if (s.cgst_percent or s.sgst_percent) else float(s.igst_percent or 0.0)),
        } for s in stocks]

        return JsonResponse({'success': True, 'stocks': stock_list, 'is_india': is_india})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_get_stock_groups(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from master.models import StockGroup
        from django.db.models import Q
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if company:
            groups = StockGroup.objects.filter(
                Q(company=company) | Q(company__isnull=True),
                is_deleted=False
            ).prefetch_related('sub_groups').order_by('name')
        else:
            groups = StockGroup.objects.filter(
                is_deleted=False
            ).prefetch_related('sub_groups').order_by('name')
        
        group_list = [{
            'id': str(g.id),
            'name': g.name,
            'sub_groups': [{
                'id': str(sg.id),
                'name': sg.name,
            } for sg in g.sub_groups.filter(is_deleted=False).order_by('name')]
        } for g in groups]
        
        return JsonResponse({'success': True, 'stock_groups': group_list, 'groups': group_list})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)



@csrf_exempt
def api_get_purchase_requests(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from .models import PurchaseRequest
        company = user.profile.company
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
            
        role = user.profile.role.name if user.profile.role else None
        purchases = PurchaseRequest.objects.filter(company=company, is_deleted=False)
        
        if role == 'BRANCH_ADMIN' or hasattr(user, 'managed_branch') or (hasattr(user, 'staff_profile') and user.staff_profile):
            user_branch = None
            if hasattr(user, 'managed_branch') and user.managed_branch:
                user_branch = user.managed_branch
            elif hasattr(user, 'staff_profile') and user.staff_profile and user.staff_profile.branch:
                user_branch = user.staff_profile.branch
            
            if user_branch:
                purchases = purchases.filter(branch=user_branch)
                
        purchase_list = [{
            'id': str(p.id),
            'date': str(p.date),
            'material_id': str(p.material.id),
            'material_name': p.material.item_name,
            'unit': p.material.unit,
            'unit_display': p.material.get_unit_display(),
            'qty': float(p.qty),
            'requested_by_name': p.requested_by.username if p.requested_by else 'Unknown',
            'status': p.status,
            'remarks': p.remarks or ''
        } for p in purchases.order_by('-date', '-date_added')]
        
        return JsonResponse({'success': True, 'purchase_requests': purchase_list})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_create_purchase_request(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    try:
        from .models import Stock, PurchaseRequest
        from django.shortcuts import get_object_or_404
        
        data = json.loads(request.body)
        date = data.get('date')
        material_id = data.get('material_id')
        qty = data.get('qty')
        remarks = data.get('remarks', '')
        
        company = user.profile.company
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
            
        if not date or not material_id or qty is None:
            return JsonResponse({'success': False, 'message': 'date, material_id, and qty are required'}, status=400)
            
        material = get_object_or_404(Stock, id=material_id, is_deleted=False)
        if material.company and material.company != company:
            return JsonResponse({'success': False, 'message': 'Permission denied for this stock material'}, status=403)
            
        user_branch = None
        if hasattr(user, 'managed_branch') and user.managed_branch:
            user_branch = user.managed_branch
        elif hasattr(user, 'staff_profile') and user.staff_profile and user.staff_profile.branch:
            user_branch = user.staff_profile.branch
            
        purchase = PurchaseRequest.objects.create(
            auto_id=get_auto_id(PurchaseRequest),
            creator=user,
            company=company,
            branch=user_branch,
            date=date,
            material=material,
            qty=qty,
            requested_by=user,
            remarks=remarks,
            status='PENDING'
        )
        
        return JsonResponse({
            'success': True,
            'message': 'Purchase request submitted successfully',
            'purchase_id': str(purchase.id)
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_create_expense_head(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    role = user.profile.role.name if user.profile.role else None
    if role != 'COMPANY_ADMIN':
        return JsonResponse({'success': False, 'message': 'Only Owner/Company Admin can create expense heads'}, status=403)
        
    try:
        from master.models import ExpenseHead
        from core.functions import get_auto_id
        
        data = json.loads(request.body)
        name = data.get('name', '').strip()
        if not name:
            return JsonResponse({'success': False, 'message': 'Name is required'}, status=400)
            
        if ExpenseHead.objects.filter(name__iexact=name, is_deleted=False).exists():
            return JsonResponse({'success': False, 'message': 'This expense head already exists'}, status=400)
            
        expense_head = ExpenseHead.objects.create(
            name=name,
            auto_id=get_auto_id(ExpenseHead),
            creator=user
        )
        return JsonResponse({
            'success': True,
            'message': 'Expense head created successfully',
            'expense_head': {'id': str(expense_head.id), 'name': expense_head.name}
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


def _resolve_stock_actor_company(user):
    """Return (allowed: bool, company_or_none) for Stock CRUD APIs."""
    role = user.profile.role.name if (hasattr(user, 'profile') and user.profile and user.profile.role) else None
    allowed = bool(user.is_superuser or role in ('COMPANY_ADMIN', 'BRANCH_ADMIN', 'BRANCH_MANAGER'))
    company = _resolve_user_company(user)
    return allowed, company


@csrf_exempt
def api_create_stock(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    allowed, company = _resolve_stock_actor_company(user)
    if not allowed:
        return JsonResponse({'success': False, 'message': 'Permission denied'}, status=403)

    if not company and not user.is_superuser:
        return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
        
    try:
        from .models import Stock
        from core.functions import get_auto_id
        
        data = json.loads(request.body)
        item_name = data.get('item_name', '').strip()
        product_code = data.get('product_code', '').strip()
        part_number = data.get('part_number', '').strip()
        alternate_part_number = data.get('alternate_part_number', '').strip()
        brand = data.get('brand', '').strip()
        country_of_origin = data.get('country_of_origin', '').strip()
        supplier_id = data.get('supplier_id')
        supplier_name = data.get('supplier_name', '').strip()
        unit = data.get('unit', data.get('base_unit', 'Piece')).strip()
        expense_head_id = data.get('expense_head_id')
        
        group_id = data.get('group_id')
        sub_group_id = data.get('sub_group_id')
        hsn_code = data.get('hsn_code', '').strip()
        barcode = data.get('barcode', '').strip()
        is_trading = bool(data.get('is_trading', True))
        is_operational = bool(data.get('is_operational', False))

        quantity = Decimal(str(data.get('quantity', 0) or 0))
        purchase_rate = Decimal(str(data.get('purchase_rate', 0) or 0))
        selling_price = Decimal(str(data.get('selling_price', 0) or 0))

        if product_code and not part_number:
            part_number = product_code
        elif part_number and not product_code:
            product_code = part_number

        is_india = True
        if company and company.country and company.country.name.strip().lower() != 'india':
            is_india = False

        if is_india:
            cgst_percent = Decimal(str(data.get('cgst_percent', 0) or 0))
            sgst_percent = Decimal(str(data.get('sgst_percent', 0) or 0))
            igst_percent = Decimal(str(data.get('igst_percent', 0) or 0))
            tax_p = Decimal(str(data.get('tax_percent', 0) or 0))

            if igst_percent > 0 and (cgst_percent == 0 and sgst_percent == 0):
                cgst_percent = (igst_percent / Decimal('2.0')).quantize(Decimal('0.01'))
                sgst_percent = igst_percent - cgst_percent
            elif (cgst_percent > 0 or sgst_percent > 0) and igst_percent == 0:
                igst_percent = cgst_percent + sgst_percent
            elif igst_percent == 0 and cgst_percent == 0 and sgst_percent == 0 and tax_p > 0:
                igst_percent = tax_p
                cgst_percent = (tax_p / Decimal('2.0')).quantize(Decimal('0.01'))
                sgst_percent = tax_p - cgst_percent

            total_tax = igst_percent if igst_percent > 0 else (cgst_percent + sgst_percent)
            vat_percent = Decimal('0.00')
            tax_percent = total_tax
        else:
            tax_rate = Decimal(str(data.get('tax_percent', data.get('vat_percent', 0)) or 0))
            cgst_percent = Decimal('0.00')
            sgst_percent = Decimal('0.00')
            igst_percent = tax_rate
            vat_percent = tax_rate
            tax_percent = tax_rate

        profit_margin_percent = Decimal(str(data.get('profit_margin_percent', 0)))
        critical_level = Decimal(str(data.get('critical_level', 0))) if data.get('critical_level') is not None else None

        if not item_name:
            return JsonResponse({'success': False, 'message': 'item_name is required'}, status=400)
            
        if company and Stock.objects.filter(company=company, item_name__iexact=item_name, is_deleted=False).exists():
            return JsonResponse({'success': False, 'message': 'Stock item already exists'}, status=400)

        supplier = None
        if supplier_id:
            from master.models import Supplier
            from django.db.models import Q
            supplier = Supplier.objects.filter(Q(company=company) | Q(company__isnull=True), id=supplier_id, is_deleted=False).first()
            if supplier and not supplier_name:
                supplier_name = supplier.name

        expense_head = None
        if expense_head_id:
            from master.models import ExpenseHead
            from django.db.models import Q
            expense_head = ExpenseHead.objects.filter(Q(company=company) | Q(company__isnull=True), id=expense_head_id, is_deleted=False).first()
        
        if not expense_head:
            from master.models import ExpenseHead
            from django.db.models import Q
            expense_head = ExpenseHead.objects.filter(Q(company=company) | Q(company__isnull=True), name__iexact='Purchase', is_deleted=False).first()
            
        group = None
        if group_id:
            from master.models import StockGroup
            from django.db.models import Q
            group = StockGroup.objects.filter(Q(company=company) | Q(company__isnull=True), id=group_id, is_deleted=False).first()

        sub_group = None
        if sub_group_id:
            from master.models import StockSubGroup
            from django.db.models import Q
            sub_group = StockSubGroup.objects.filter(Q(company=company) | Q(company__isnull=True), id=sub_group_id, is_deleted=False).first()

        stock = Stock.objects.create(
            company=company,
            group=group,
            sub_group=sub_group,
            item_name=item_name,
            product_code=product_code,
            part_number=part_number,
            alternate_part_number=alternate_part_number,
            brand=brand,
            country_of_origin=country_of_origin,
            supplier=supplier,
            supplier_name=supplier_name,
            quantity=quantity,
            purchase_rate=purchase_rate,
            selling_price=selling_price,
            unit=unit,
            base_unit=unit,
            main_unit=unit,
            hsn_code=hsn_code,
            barcode=barcode,
            is_trading=is_trading,
            is_operational=is_operational,
            cgst_percent=cgst_percent,
            sgst_percent=sgst_percent,
            igst_percent=igst_percent,
            vat_percent=vat_percent,
            tax_percent=tax_percent,
            profit_margin_percent=profit_margin_percent,
            critical_level=critical_level,
            expense_head=expense_head,
            auto_id=get_auto_id(Stock),
            creator=user
        )
        return JsonResponse({
            'success': True,
            'message': 'Stock item created successfully',
            'stock': {
                'id': str(stock.id),
                'item_name': stock.item_name,
                'product_code': stock.product_code or '',
                'part_number': stock.part_number or '',
                'alternate_part_number': stock.alternate_part_number or '',
                'brand': stock.brand or '',
                'country_of_origin': stock.country_of_origin or '',
                'supplier_id': str(stock.supplier.id) if stock.supplier else None,
                'supplier_name': stock.supplier_name or '',
                'unit': stock.unit,
                'base_unit': stock.base_unit,
                'quantity': float(stock.quantity or 0.0),
                'purchase_rate': float(stock.purchase_rate or 0.0),
                'selling_price': float(stock.selling_price or 0.0),
                'hsn_code': stock.hsn_code or '',
                'barcode': stock.barcode or '',
                'is_trading': stock.is_trading,
                'is_operational': stock.is_operational,
                'cgst_percent': float(stock.cgst_percent or 0.0),
                'sgst_percent': float(stock.sgst_percent or 0.0),
                'igst_percent': float(stock.igst_percent or 0.0),
                'tax_percent': float(stock.tax_percent or 0.0),
                'vat_percent': float(stock.vat_percent or 0.0),
                'critical_level': float(stock.critical_level or 0),
                'expense_head_id': str(stock.expense_head.id) if stock.expense_head else None,
                'expense_head_name': stock.expense_head.name if stock.expense_head else None,
            }
        }, status=201)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_edit_expense_head(request, id):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    role = user.profile.role.name if user.profile.role else None
    if role != 'COMPANY_ADMIN':
        return JsonResponse({'success': False, 'message': 'Only Owner/Company Admin can edit expense heads'}, status=403)
    try:
        from master.models import ExpenseHead
        expense_head = get_object_or_404(ExpenseHead, id=id, is_deleted=False)
        
        company = user.profile.company
        if expense_head.company != company and not user.is_superuser:
            return JsonResponse({'success': False, 'message': 'Permission denied'}, status=403)

        if not expense_head.is_deletable:
            return JsonResponse({'success': False, 'message': f"Editing is disabled for '{expense_head.name}' expense head."}, status=400)

        data = json.loads(request.body)
        name = data.get('name', '').strip()
        if not name:
            return JsonResponse({'success': False, 'message': 'Name is required'}, status=400)

        if ExpenseHead.objects.filter(company=company, name__iexact=name, is_deleted=False).exclude(id=id).exists():
            return JsonResponse({'success': False, 'message': 'This expense head already exists'}, status=400)

        expense_head.name = name
        expense_head.save()

        return JsonResponse({
            'success': True,
            'message': 'Expense head updated successfully',
            'expense_head': {'id': str(expense_head.id), 'name': expense_head.name}
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_delete_expense_head(request, id):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    role = user.profile.role.name if user.profile.role else None
    if role != 'COMPANY_ADMIN':
        return JsonResponse({'success': False, 'message': 'Only Owner/Company Admin can delete expense heads'}, status=403)
    try:
        from master.models import ExpenseHead
        expense_head = get_object_or_404(ExpenseHead, id=id, is_deleted=False)

        company = user.profile.company
        if expense_head.company != company and not user.is_superuser:
            return JsonResponse({'success': False, 'message': 'Permission denied'}, status=403)

        if not expense_head.is_deletable:
            return JsonResponse({'success': False, 'message': f"Deletion is disabled for '{expense_head.name}' expense head."}, status=400)

        expense_head.is_deleted = True
        expense_head.save()

        return JsonResponse({
            'success': True,
            'message': 'Expense head deleted successfully'
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_edit_stock(request, id):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    allowed, company = _resolve_stock_actor_company(user)
    if not allowed:
        return JsonResponse({'success': False, 'message': 'Permission denied'}, status=403)
    try:
        from .models import Stock
        stock = get_object_or_404(Stock, id=id, is_deleted=False)

        if stock.company != company and not user.is_superuser:
            return JsonResponse({'success': False, 'message': 'Permission denied'}, status=403)

        data = json.loads(request.body)
        item_name = (data.get('item_name') or '').strip()
        product_code = (data.get('product_code') or '').strip()
        part_number = (data.get('part_number') or '').strip()
        alternate_part_number = (data.get('alternate_part_number') or '').strip()
        brand = (data.get('brand') or '').strip()
        country_of_origin = (data.get('country_of_origin') or '').strip()
        supplier_id = data.get('supplier_id')
        supplier_name = (data.get('supplier_name') or '').strip()
        unit = (data.get('unit') or data.get('base_unit') or stock.unit or stock.base_unit or 'Piece').strip()
        expense_head_id = data.get('expense_head_id')
        group_id = data.get('group_id')
        sub_group_id = data.get('sub_group_id')
        hsn_code = (data.get('hsn_code') or '').strip()
        barcode = (data.get('barcode') or '').strip()
        is_trading = bool(data.get('is_trading', True))
        is_operational = bool(data.get('is_operational', False))

        if 'quantity' in data:
            stock.quantity = Decimal(str(data.get('quantity', 0) or 0))
        if 'purchase_rate' in data:
            stock.purchase_rate = Decimal(str(data.get('purchase_rate', 0) or 0))
        if 'selling_price' in data:
            stock.selling_price = Decimal(str(data.get('selling_price', 0) or 0))

        if product_code and not part_number:
            part_number = product_code
        elif part_number and not product_code:
            product_code = part_number

        is_india = True
        if company and company.country and company.country.name.strip().lower() != 'india':
            is_india = False

        if is_india:
            cgst_percent = Decimal(str(data.get('cgst_percent', 0) or 0))
            sgst_percent = Decimal(str(data.get('sgst_percent', 0) or 0))
            igst_percent = Decimal(str(data.get('igst_percent', 0) or 0))
            tax_p = Decimal(str(data.get('tax_percent', 0) or 0))

            if igst_percent > 0 and (cgst_percent == 0 and sgst_percent == 0):
                cgst_percent = (igst_percent / Decimal('2.0')).quantize(Decimal('0.01'))
                sgst_percent = igst_percent - cgst_percent
            elif (cgst_percent > 0 or sgst_percent > 0) and igst_percent == 0:
                igst_percent = cgst_percent + sgst_percent
            elif igst_percent == 0 and cgst_percent == 0 and sgst_percent == 0 and tax_p > 0:
                igst_percent = tax_p
                cgst_percent = (tax_p / Decimal('2.0')).quantize(Decimal('0.01'))
                sgst_percent = tax_p - cgst_percent

            total_tax = igst_percent if igst_percent > 0 else (cgst_percent + sgst_percent)
            stock.vat_percent = Decimal('0.00')
            stock.cgst_percent = cgst_percent
            stock.sgst_percent = sgst_percent
            stock.igst_percent = igst_percent
            stock.tax_percent = total_tax
        else:
            tax_rate = Decimal(str(data.get('tax_percent', data.get('vat_percent', 0)) or 0))
            stock.cgst_percent = Decimal('0.00')
            stock.sgst_percent = Decimal('0.00')
            stock.igst_percent = tax_rate
            stock.vat_percent = tax_rate
            stock.tax_percent = tax_rate

        profit_margin_percent = Decimal(str(data.get('profit_margin_percent', 0)))
        critical_level = Decimal(str(data.get('critical_level', 0))) if data.get('critical_level') is not None else Decimal('0.00')

        if not item_name or not unit:
            return JsonResponse({'success': False, 'message': 'item_name and unit are required'}, status=400)

        valid_units = [u[0] for u in Stock.UNIT_CHOICES]
        if unit not in valid_units:
            return JsonResponse({'success': False, 'message': f'Invalid unit. Valid choices are: {", ".join(valid_units)}'}, status=400)

        if Stock.objects.filter(company=company, item_name__iexact=item_name, is_deleted=False).exclude(id=id).exists():
            return JsonResponse({'success': False, 'message': 'Stock item already exists'}, status=400)

        supplier = None
        if supplier_id:
            from master.models import Supplier
            from django.db.models import Q
            supplier = Supplier.objects.filter(Q(company=company) | Q(company__isnull=True), id=supplier_id, is_deleted=False).first()
            if supplier and not supplier_name:
                supplier_name = supplier.name

        expense_head = None
        if expense_head_id:
            from master.models import ExpenseHead
            from django.db.models import Q
            expense_head = ExpenseHead.objects.filter(Q(company=company) | Q(company__isnull=True), id=expense_head_id, is_deleted=False).first()

        group = None
        if group_id:
            from master.models import StockGroup
            from django.db.models import Q
            group = StockGroup.objects.filter(Q(company=company) | Q(company__isnull=True), id=group_id, is_deleted=False).first()

        sub_group = None
        if sub_group_id:
            from master.models import StockSubGroup
            from django.db.models import Q
            sub_group = StockSubGroup.objects.filter(Q(company=company) | Q(company__isnull=True), id=sub_group_id, is_deleted=False).first()

        stock.item_name = item_name
        stock.product_code = product_code
        stock.part_number = part_number
        stock.alternate_part_number = alternate_part_number
        stock.brand = brand
        stock.country_of_origin = country_of_origin
        stock.supplier = supplier
        stock.supplier_name = supplier_name
        stock.group = group
        stock.sub_group = sub_group
        stock.unit = unit
        stock.base_unit = unit
        stock.main_unit = unit
        stock.hsn_code = hsn_code
        stock.barcode = barcode
        stock.is_trading = is_trading
        stock.is_operational = is_operational
        stock.profit_margin_percent = profit_margin_percent
        stock.critical_level = critical_level
        stock.expense_head = expense_head
        stock.save()

        return JsonResponse({
            'success': True,
            'message': 'Stock item updated successfully',
            'stock': {
                'id': str(stock.id),
                'item_name': stock.item_name,
                'product_code': stock.product_code or '',
                'part_number': stock.part_number or '',
                'alternate_part_number': stock.alternate_part_number or '',
                'brand': stock.brand or '',
                'country_of_origin': stock.country_of_origin or '',
                'supplier_id': str(stock.supplier.id) if stock.supplier else None,
                'supplier_name': stock.supplier_name or '',
                'unit': stock.unit,
                'unit_display': stock.get_unit_display(),
                'base_unit': stock.base_unit,
                'quantity': float(stock.quantity or 0.0),
                'purchase_rate': float(stock.purchase_rate or 0.0),
                'selling_price': float(stock.selling_price or 0.0),
                'is_trading': stock.is_trading,
                'is_operational': stock.is_operational,
                'cgst_percent': float(stock.cgst_percent or 0.0),
                'sgst_percent': float(stock.sgst_percent or 0.0),
                'igst_percent': float(stock.igst_percent or 0.0),
                'tax_percent': float(stock.tax_percent or 0.0),
                'vat_percent': float(stock.vat_percent or 0.0),
                'expense_head_id': str(stock.expense_head.id) if stock.expense_head else None,
                'expense_head_name': stock.expense_head.name if stock.expense_head else None,
            }
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_delete_stock(request, id):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    allowed, company = _resolve_stock_actor_company(user)
    if not allowed:
        return JsonResponse({'success': False, 'message': 'Permission denied'}, status=403)
    try:
        from .models import Stock
        stock = get_object_or_404(Stock, id=id, is_deleted=False)

        if stock.company != company and not user.is_superuser:
            return JsonResponse({'success': False, 'message': 'Permission denied'}, status=403)

        stock.is_deleted = True
        stock.save()

        return JsonResponse({
            'success': True,
            'message': 'Stock item deleted successfully'
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_stock_adjust(request):
    """
    POST: Perform Stock IN or Stock OUT (Adjustment) for a general Stock item.
    Payload:
    - stock_id: UUID (required)
    - transaction_type: 'in' or 'out' (required)
    - quantity: float/decimal > 0 (required)
    - reason: string (e.g. 'purchase', 'opening_stock', 'internal_use', 'damage', 'audit_addition', 'audit_reduction', etc.)
    - unit_cost: float/decimal (optional)
    - notes: string (optional)
    - reference_number: string (optional)
    - branch_id: UUID (optional)
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from decimal import Decimal
        from django.db import transaction
        from .models import Stock, StockTransaction, Branch
        from core.functions import get_auto_id

        data = json.loads(request.body or '{}')
        stock_id = data.get('stock_id')
        transaction_type = (data.get('transaction_type') or '').strip().lower()
        quantity = Decimal(str(data.get('quantity') or 0))
        reason = (data.get('reason') or 'other').strip()
        notes = (data.get('notes') or '').strip()
        ref_no = (data.get('reference_number') or '').strip()
        unit_cost = Decimal(str(data.get('unit_cost') or 0)) if data.get('unit_cost') is not None else Decimal('0.00')

        if not stock_id:
            return JsonResponse({'success': False, 'message': 'stock_id is required'}, status=400)
        if transaction_type not in ['in', 'out']:
            return JsonResponse({'success': False, 'message': 'transaction_type must be "in" or "out"'}, status=400)
        if quantity <= 0:
            return JsonResponse({'success': False, 'message': 'Quantity must be greater than 0'}, status=400)

        company = getattr(getattr(user, 'profile', None), 'company', None)
        branch = None
        branch_id = data.get('branch_id')
        if branch_id:
            branch = Branch.objects.filter(id=branch_id, is_deleted=False).first()
        if not branch and hasattr(user, 'staff_profile') and user.staff_profile.branch:
            branch = user.staff_profile.branch

        with transaction.atomic():
            stock = Stock.objects.select_for_update().filter(id=stock_id, is_deleted=False).first()
            if not stock:
                return JsonResponse({'success': False, 'message': 'Stock item not found'}, status=404)
            if company and stock.company and stock.company != company and not user.is_superuser:
                return JsonResponse({'success': False, 'message': 'Permission denied'}, status=403)

            previous_quantity = stock.quantity or Decimal('0.00')
            if transaction_type == 'in':
                new_quantity = previous_quantity + quantity
            else:
                new_quantity = max(Decimal('0.00'), previous_quantity - quantity)

            stock.quantity = new_quantity
            stock.save(update_fields=['quantity'])

            tx = StockTransaction.objects.create(
                company=stock.company or company,
                branch=branch,
                stock=stock,
                transaction_type=transaction_type,
                quantity=quantity,
                unit_cost=unit_cost,
                reason=reason,
                notes=notes,
                reference_number=ref_no,
                previous_quantity=previous_quantity,
                new_quantity=new_quantity,
                creator=user,
                auto_id=get_auto_id(StockTransaction),
            )

            action_label = 'Stock IN added' if transaction_type == 'in' else 'Stock OUT deducted'
            return JsonResponse({
                'success': True,
                'message': f'{action_label} successfully ({quantity} {stock.unit or "Pcs"})',
                'transaction_id': str(tx.id),
                'stock_id': str(stock.id),
                'item_name': stock.item_name,
                'previous_quantity': float(previous_quantity),
                'quantity': float(quantity),
                'new_quantity': float(new_quantity),
                'transaction_type': transaction_type,
                'unit': stock.unit or 'Pcs',
            })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_stock_transactions(request):
    """
    GET: List stock transactions / movement ledger.
    Filter params:
    - stock_id: UUID
    - transaction_type: 'in' or 'out'
    - limit: int (default 50)
    """
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from .models import StockTransaction
        company = getattr(getattr(user, 'profile', None), 'company', None)
        qs = StockTransaction.objects.filter(is_deleted=False).select_related('stock', 'creator', 'branch')
        if company and not user.is_superuser:
            qs = qs.filter(company=company)

        stock_id = request.GET.get('stock_id')
        if stock_id:
            qs = qs.filter(stock_id=stock_id)

        tx_type = request.GET.get('transaction_type')
        if tx_type in ['in', 'out']:
            qs = qs.filter(transaction_type=tx_type)

        limit = int(request.GET.get('limit', 50))
        qs = qs.order_by('-date_added')[:limit]

        transactions = []
        for tx in qs:
            creator_name = ''
            if tx.creator:
                creator_name = getattr(tx.creator, 'first_name', '') or tx.creator.username
            transactions.append({
                'id': str(tx.id),
                'stock_id': str(tx.stock_id),
                'stock_name': tx.stock.item_name if tx.stock else '',
                'stock_unit': (tx.stock.unit if tx.stock else '') or 'Pcs',
                'transaction_type': tx.transaction_type,
                'quantity': float(tx.quantity or 0),
                'previous_quantity': float(tx.previous_quantity or 0),
                'new_quantity': float(tx.new_quantity or 0),
                'unit_cost': float(tx.unit_cost or 0),
                'reason': tx.reason,
                'reason_display': tx.get_reason_display(),
                'notes': tx.notes or '',
                'reference_number': tx.reference_number or '',
                'branch_name': tx.branch.name if tx.branch else '',
                'created_by': creator_name,
                'created_at': tx.date_added.isoformat() if tx.date_added else '',
                'date': tx.date_added.strftime('%d-%m-%Y %H:%M') if tx.date_added else '',
            })

        return JsonResponse({
            'success': True,
            'transactions': transactions,
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_report_expense_head_wise(request):
    """Expense head wise report: Summary of expenses grouped by head in date range."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    role = user.profile.role.name if user.profile.role else None
    if role != 'COMPANY_ADMIN':
        return JsonResponse({'success': False, 'message': 'Permission denied: Only Company Admin/Owner can access this report'}, status=403)

    from master.models import ExpenseEntry, ExpenseHead
    from django.db.models import Sum

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    qs = ExpenseEntry.objects.filter(
        is_deleted=False,
        expense_date__gte=from_date,
        expense_date__lte=to_date,
        **scope
    ).select_related('expense__expense_head')

    from django.db.models import Q
    heads = ExpenseHead.objects.filter(Q(company=company) | Q(company__isnull=True), is_deleted=False).order_by('name')
    
    rows = []
    total_all = 0.0

    for h in heads:
        head_qs = qs.filter(expense__expense_head=h)
        total_amount = head_qs.aggregate(s=Sum('amount'))['s'] or 0.0
        total_amount = float(total_amount)
        if total_amount > 0:
            total_all += total_amount
            rows.append({
                'expense_head_id': str(h.id),
                'expense_head_name': h.name,
                'total_amount': str(round(total_amount, 2))
            })

    rows.sort(key=lambda x: float(x['total_amount']), reverse=True)

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_expense': str(round(total_all, 2)),
        'rows': rows
    })


@csrf_exempt
def api_report_profit_loss(request):
    """Profit and Loss report: Income by service type and Expense by expense head, with net profit/loss."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from finance_management.models import InvoiceItem, Invoice
    from master.models import ExpenseEntry, ExpenseHead
    from django.db.models import Sum, F

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    invoice_scope = {f'invoice__{k}': v for k, v in scope.items()}

    # --- 1. INCOME (grouped by service name) ---
    income_qs = InvoiceItem.objects.filter(
        invoice__is_deleted=False,
        invoice__date__gte=from_date,
        invoice__date__lte=to_date,
        **invoice_scope
    )
    
    income_grouped = income_qs.values('service_name').annotate(
        revenue=Sum(F('rate') - F('discount'))
    ).order_by('-revenue')

    income_rows = []
    total_income = 0.0
    for item in income_grouped:
        service_name = item['service_name']
        revenue = float(item['revenue'] or 0.0)
        total_income += revenue
        income_rows.append({
            'service_name': service_name,
            'amount': str(round(revenue, 2)),
        })

    # --- 2. EXPENSE (grouped by expense head) ---
    expense_qs = ExpenseEntry.objects.filter(
        is_deleted=False,
        expense_date__gte=from_date,
        expense_date__lte=to_date,
        **scope
    ).select_related('expense__expense_head')

    from django.db.models import Q
    heads = ExpenseHead.objects.filter(Q(company=company) | Q(company__isnull=True), is_deleted=False).order_by('name')
    expense_rows = []
    total_expense = 0.0

    for h in heads:
        head_qs = expense_qs.filter(expense__expense_head=h)
        total_amount = head_qs.aggregate(s=Sum('amount'))['s'] or 0.0
        total_amount = float(total_amount)
        if total_amount > 0:
            total_expense += total_amount
            expense_rows.append({
                'expense_head_name': h.name,
                'amount': str(round(total_amount, 2))
            })
    
    expense_rows.sort(key=lambda x: float(x['amount']), reverse=True)

    # Calculate net profit or loss
    net_profit = total_income - total_expense

    # Calculate outstanding balance (Receivables)
    invoices = Invoice.objects.filter(
        is_deleted=False,
        date__gte=from_date,
        date__lte=to_date,
        **scope
    )
    total_outstanding = sum(float(inv.total or 0) - float(inv.amount_collected or 0) for inv in invoices)

    # Calculate payables (unpaid purchase expense balance)
    payables_qs = ExpenseEntry.objects.filter(
        is_deleted=False,
        expense_date__gte=from_date,
        expense_date__lte=to_date,
        expense__expense_head__name__iexact='purchase',
        **scope
    )
    total_payables = sum(float(e.amount or 0) - float(e.paid_amount or 0) for e in payables_qs)

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_income': str(round(total_income, 2)),
        'total_expense': str(round(total_expense, 2)),
        'net_profit': str(round(net_profit, 2)),
        'total_outstanding': str(round(total_outstanding, 2)),
        'total_payables': str(round(total_payables, 2)),
        'income_rows': income_rows,
        'expense_rows': expense_rows,
    })


@csrf_exempt
def api_report_expense_head_detail(request):
    """Detailed view of all expense entries under a specific head in date range."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    role = user.profile.role.name if user.profile.role else None
    if role != 'COMPANY_ADMIN':
        return JsonResponse({'success': False, 'message': 'Permission denied: Only Company Admin/Owner can access this report'}, status=403)

    from master.models import ExpenseEntry, ExpenseHead
    from django.shortcuts import get_object_or_404

    expense_head_id = request.GET.get('expense_head_id')
    if not expense_head_id:
        return JsonResponse({'success': False, 'message': 'expense_head_id is required'}, status=400)

    expense_head = get_object_or_404(ExpenseHead, id=expense_head_id, is_deleted=False)

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    entries = ExpenseEntry.objects.filter(
        expense__expense_head=expense_head,
        is_deleted=False,
        expense_date__gte=from_date,
        expense_date__lte=to_date,
        **scope
    ).select_related('expense').order_by('-expense_date', '-auto_id')

    details = []
    for idx, e in enumerate(entries, 1):
        details.append({
            'sl_no': idx,
            'expense_name': e.expense.name,
            'amount': str(e.amount),
            'date': e.expense_date.strftime('%Y-%m-%d'),
            'remarks': e.remarks or ''
        })

    return JsonResponse({
        'success': True,
        'expense_head_name': expense_head.name,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'details': details
    })


@csrf_exempt
def api_report_leave(request):
    """Leave report: List of all staff leaves in the date range."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from client_management.models import StaffLeave
    from django.db.models import Count

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    staff_scope = {}
    for key, val in scope.items():
        new_key = key.replace('branch', 'staff__branch')
        staff_scope[new_key] = val

    leaves = StaffLeave.objects.filter(
        is_deleted=False,
        start_date__gte=from_date,
        start_date__lte=to_date,
        **staff_scope
    ).select_related('staff__branch').order_by('-start_date')

    rows = []
    for idx, l in enumerate(leaves, 1):
        rows.append({
            'sl_no': idx,
            'staff_name': l.staff.name,
            'employee_id': l.staff.employee_id or '',
            'branch_name': l.staff.branch.name if l.staff.branch else '',
            'start_date': l.start_date.strftime('%Y-%m-%d'),
            'end_date': l.end_date.strftime('%Y-%m-%d'),
            'reason': l.reason or '',
            'remarks': l.remarks or '',
            'status': l.status
        })

    total_leaves = len(rows)
    pending_leaves = sum(1 for r in rows if r['status'] == 'PENDING')
    approved_leaves = sum(1 for r in rows if r['status'] == 'APPROVED')

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_leaves': total_leaves,
        'pending_leaves': pending_leaves,
        'approved_leaves': approved_leaves,
        'rows': rows
    })


@csrf_exempt
def api_report_staff_income(request):
    """Staff Income Report: Income generated per staff member from assigned invoices in date range."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from finance_management.models import Invoice
    from client_management.models import Staff

    from datetime import date, datetime
    today = date.today()
    from_date_str = request.GET.get('from_date')
    to_date_str = request.GET.get('to_date')
    def parse_d(d_str, default):
        if not d_str:
            return default
        try:
            return datetime.strptime(d_str, '%d-%m-%Y').date()
        except ValueError:
            try:
                return date.fromisoformat(d_str)
            except ValueError:
                return default

    from_date = parse_d(from_date_str, today)
    to_date = parse_d(to_date_str, today)

    company, scope = _report_scope(user, request.GET.get('branch_id'))

    staff_id = request.GET.get('staff_id')

    invoices = Invoice.objects.filter(
        is_deleted=False,
        date__gte=from_date,
        date__lte=to_date,
        assigned_staffs__isnull=False,
        **scope
    ).prefetch_related('assigned_staffs', 'customer', 'vehicle', 'vehicle__vehicle_type_model', 'branch', 'branch__company', 'items').distinct().order_by('-date', '-auto_id')

    if staff_id:
        invoices = invoices.filter(assigned_staffs__id=staff_id)

    # Fetch active staff members to include
    staff_qs = Staff.objects.filter(is_deleted=False)
    if 'branch' in scope:
        staff_qs = staff_qs.filter(branch=scope['branch'])
    elif 'branch__company' in scope:
        staff_qs = staff_qs.filter(company=scope['branch__company'])

    if staff_id:
        staff_qs = staff_qs.filter(id=staff_id)

    staff_map = {}
    for st in staff_qs:
        desig = st.get_designation_display() if hasattr(st, 'get_designation_display') else (st.designation or '')
        staff_map[str(st.id)] = {
            'id': str(st.id),
            'name': st.name,
            'employee_id': st.employee_id or '',
            'designation': desig,
            'branch_name': st.branch.name if st.branch else '',
            'invoice_count': 0,
            'total_income': 0.0,
            'split_income': 0.0,
            'invoices': [],
        }

    total_invoices_set = set()

    for inv in invoices:
        assigned = list(inv.assigned_staffs.all())
        if not assigned:
            continue

        total_invoices_set.add(inv.id)
        staff_count = len(assigned)
        inv_total = float(inv.total or 0.0)
        split_share = inv_total / staff_count if staff_count > 0 else 0.0

        items_list = list(inv.items.all())
        services_data = [
            {
                'id': str(item.id),
                'name': item.service_name,
                'rate': float(item.rate or 0),
                'qty': float(item.qty or 1),
                'discount': float(item.discount or 0),
                'net_taxable_amount': str(item.net_taxable_amount or item.rate or 0),
            }
            for item in items_list if not item.is_operational
        ]
        trading_data = [
            {
                'id': str(item.id),
                'item_name': item.service_name,
                'rate': float(item.rate or 0),
                'qty': float(item.qty or 1),
                'discount': float(item.discount or 0),
                'net_taxable': float(item.net_taxable_amount or item.rate or 0),
                'is_operational': item.is_operational,
            }
            for item in items_list if item.is_operational
        ]

        branch_logo_url = ''
        if inv.branch and hasattr(inv.branch, 'logo') and inv.branch.logo:
            try:
                branch_logo_url = request.build_absolute_uri(inv.branch.logo.url)
            except Exception:
                pass

        company_logo_url = branch_logo_url
        if not company_logo_url and inv.branch and hasattr(inv.branch, 'company') and inv.branch.company and hasattr(inv.branch.company, 'logo_color') and inv.branch.company.logo_color:
            try:
                company_logo_url = request.build_absolute_uri(inv.branch.company.logo_color.url)
            except Exception:
                pass

        company_seal_url = ''
        if inv.branch and getattr(inv.branch, 'seal', None):
            try:
                company_seal_url = request.build_absolute_uri(inv.branch.seal.url)
            except Exception:
                pass
        if not company_seal_url and inv.branch and hasattr(inv.branch, 'company') and inv.branch.company and hasattr(inv.branch.company, 'company_seal') and inv.branch.company.company_seal:
            try:
                company_seal_url = request.build_absolute_uri(inv.branch.company.company_seal.url)
            except Exception:
                pass

        inv_dict = {
            'id': str(inv.id),
            'invoice_number': inv.invoice_number,
            'date': str(inv.date),
            'subtotal': str(round(float(inv.subtotal or 0.0), 2)),
            'discount': str(round(float(inv.discount or 0.0), 2)),
            'tax_amount': str(round(float(inv.tax_amount or 0.0), 2)),
            'total': str(round(inv_total, 2)),
            'amount_collected': str(round(float(inv.amount_collected or 0.0), 2)),
            'invoice_type': inv.invoice_type or 'cashinvoice',
            'customer_name': inv.customer.name if inv.customer else 'N/A',
            'customer_phone': inv.customer.phone if inv.customer else '',
            'customer_address': inv.customer.address if inv.customer and inv.customer.address else '',
            'customer_tax_number': inv.customer.tax_number if inv.customer and inv.customer.tax_number else '',
            'customer_tin_number': inv.customer.tin_number if inv.customer and inv.customer.tin_number else '',
            'vehicle_number': inv.vehicle.vehicle_number if inv.vehicle else 'N/A',
            'vehicle_type': inv.vehicle.vehicle_type_model.name if inv.vehicle and hasattr(inv.vehicle, 'vehicle_type_model') and inv.vehicle.vehicle_type_model else '',
            'branch': inv.branch.name if inv.branch else '',
            'branch_logo': branch_logo_url,
            'supervisor_signature_url': request.build_absolute_uri(inv.supervisor_signature.url) if getattr(inv, 'supervisor_signature', None) else '',
            'customer_signature_url': request.build_absolute_uri(inv.customer_signature.url) if getattr(inv, 'customer_signature', None) else '',
            'company_logo': company_logo_url,
            'company_seal': company_seal_url,
            'services': services_data,
            'trading_items': trading_data,
            'taxes': [],
            'assigned_staff_count': staff_count,
            'share_amount': str(round(split_share, 2)),
        }

        for st in assigned:
            st_id = str(st.id)
            if st_id not in staff_map:
                desig = st.get_designation_display() if hasattr(st, 'get_designation_display') else (st.designation or '')
                staff_map[st_id] = {
                    'id': st_id,
                    'name': st.name,
                    'employee_id': st.employee_id or '',
                    'designation': desig,
                    'branch_name': st.branch.name if st.branch else '',
                    'invoice_count': 0,
                    'total_income': 0.0,
                    'split_income': 0.0,
                    'invoices': [],
                }

            sdata = staff_map[st_id]
            sdata['invoice_count'] += 1
            sdata['total_income'] += inv_total
            sdata['split_income'] += split_share
            sdata['invoices'].append(inv_dict)


    staff_rows = sorted(list(staff_map.values()), key=lambda x: x['total_income'], reverse=True)

    grand_total_income = sum(float(inv.total or 0.0) for inv in invoices)
    grand_split_income = 0.0
    for r in staff_rows:
        grand_split_income += r['split_income']
        r['total_income_str'] = str(round(r['total_income'], 2))
        r['split_income_str'] = str(round(r['split_income'], 2))

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'summary': {
            'total_staffs': len(staff_rows),
            'total_invoices': len(total_invoices_set),
            'grand_total_income': str(round(grand_total_income, 2)),
            'grand_split_income': str(round(grand_split_income, 2)),
        },
        'staffs': staff_rows,
    })



@csrf_exempt
def _get_company_extra_remarks(company):
    """Return deduplicated list of saved extra remarks for a company (plus historical extra item remarks)."""
    from .models import ExtraRemark
    from finance_management.models import InvoiceItem

    seen = {}
    if company:
        saved_qs = ExtraRemark.objects.filter(company=company, is_deleted=False).order_by('-date_added')
        for r in saved_qs:
            txt = (r.remark or '').strip()
            if txt and txt.lower() not in seen:
                seen[txt.lower()] = txt

        hist_remarks = (
            InvoiceItem.objects.filter(
                invoice__branch__company=company,
                extra__isnull=False,
                is_deleted=False,
            )
            .exclude(remarks__isnull=True)
            .exclude(remarks='')
            .values_list('remarks', flat=True)
            .distinct()
        )
        for hr in hist_remarks:
            txt = (hr or '').strip()
            if txt and txt.lower() not in seen:
                seen[txt.lower()] = txt

    return sorted(seen.values(), key=lambda x: x.lower())


def _save_extra_remark(company, remark_text, user=None):
    """Persist a new unique extra remark for the company."""
    from .models import ExtraRemark
    clean_text = (remark_text or '').strip()
    if not clean_text or not company:
        return None
    existing = ExtraRemark.objects.filter(
        company=company,
        remark__iexact=clean_text,
        is_deleted=False,
    ).first()
    if existing:
        return existing
    return ExtraRemark.objects.create(
        company=company,
        remark=clean_text[:255],
        creator=user,
        auto_id=get_auto_id(ExtraRemark),
    )


def _get_api_or_session_user(request):
    user = get_user_from_token(request)
    if not user and getattr(request, 'user', None) and request.user.is_authenticated:
        user = request.user
    return user


def _resolve_user_company(user, branch_id=None):
    company = getattr(user.profile, 'company', None) if hasattr(user, 'profile') and user.profile else None
    if not company and getattr(user, 'managed_branch', None):
        company = user.managed_branch.company
    if not company and branch_id:
        branch_obj = Branch.objects.select_related('company').filter(id=branch_id, is_deleted=False).first()
        if branch_obj:
            company = branch_obj.company
    return company


@csrf_exempt
def api_get_extras_list(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)

    user = _get_api_or_session_user(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from .models import Extra
        from service_management.models import ServiceType
        from django.db.models import Q
        company = _resolve_user_company(user)
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)

        extras = Extra.objects.filter(
            Q(company=company) | Q(company__isnull=True),
            is_deleted=False
        ).select_related('service_type').order_by('name')

        extras_list = [{
            'id': str(e.id),
            'name': e.name,
            'service_type_id': str(e.service_type.id) if e.service_type else None,
            'service_type_name': e.service_type.name if e.service_type else None,
            'service_type_slug': e.service_type.slug if e.service_type else None,
        } for e in extras]

        service_types = [{
            'id': str(c.id),
            'name': c.name,
            'slug': c.slug,
        } for c in ServiceType.objects.filter(is_deleted=False).order_by('name')]

        extra_remarks = _get_company_extra_remarks(company)

        return JsonResponse({
            'success': True,
            'extras': extras_list,
            'extra_remarks': extra_remarks,
            'service_types': service_types,
        })

    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_save_extra_remark(request):
    """Save a new extra remark for the user's company (works for both Bearer token and Django session)."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)

    user = _get_api_or_session_user(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body or '{}')
        remark_text = (data.get('remark') or '').strip()
        if not remark_text:
            return JsonResponse({'success': False, 'message': 'Remark text is required'}, status=400)

        company = _resolve_user_company(user)
        if not company:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)

        obj = _save_extra_remark(company, remark_text, user=user)
        return JsonResponse({
            'success': True,
            'remark': obj.remark if obj else remark_text,
            'extra_remarks': _get_company_extra_remarks(company),
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_get_service_categories(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)
    user = _get_api_or_session_user(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from service_management.models import ServiceType
        categories = ServiceType.objects.filter(is_deleted=False).order_by('name')
        cat_list = [{'id': str(c.id), 'name': c.name, 'slug': c.slug} for c in categories]
        return JsonResponse({'success': True, 'categories': cat_list})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_create_extra(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)

    user = _get_api_or_session_user(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from .models import Extra
        from service_management.models import ServiceType
        from core.functions import get_auto_id

        data = json.loads(request.body or '{}')
        name = (data.get('name') or '').strip()
        service_type_id = data.get('service_type_id') or data.get('service_category_id')
        branch_id = data.get('branch_id')
        company = _resolve_user_company(user, branch_id=branch_id)
        if not company and not user.is_superuser:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)

        if not name:
            return JsonResponse({'success': False, 'message': 'name is required'}, status=400)

        if Extra.objects.filter(company=company, name__iexact=name, is_deleted=False).exists():
            return JsonResponse({'success': False, 'message': 'Extra item already exists'}, status=400)

        service_type = None
        if service_type_id:
            service_type = get_object_or_404(ServiceType, id=service_type_id, is_deleted=False)

        extra = Extra.objects.create(
            company=company,
            service_type=service_type,
            name=name,
            auto_id=get_auto_id(Extra),
            creator=user
        )
        return JsonResponse({
            'success': True,
            'message': 'Extra item created successfully',
            'extra': {
                'id': str(extra.id),
                'name': extra.name,
                'service_type_id': str(extra.service_type.id) if extra.service_type else None,
                'service_type_name': extra.service_type.name if extra.service_type else None,
            }
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_new_job_today_queue(request):
    """Return today's newly added vehicles & today's invoiced vehicles, Pending first and Invoiced last."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)

    user = _get_api_or_session_user(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from finance_management.models import Invoice
        branch_id = (request.GET.get('branch_id') or '').strip()
        role_name = getattr(getattr(getattr(user, 'profile', None), 'role', None), 'name', None)
        managed_branch = getattr(user, 'managed_branch', None)
        company = _resolve_user_company(user, branch_id=branch_id)

        if not company and role_name != 'SUPER_ADMIN' and not user.is_superuser:
            return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)

        today = timezone.now().date()
        effective_branch_id = str(managed_branch.id) if (role_name == 'BRANCH_ADMIN' and managed_branch) else branch_id

        vehicles_qs = CustomerVehicle.objects.filter(
            is_deleted=False,
            customer__is_deleted=False,
            date_added__date=today,
        ).select_related(
            'customer', 'customer__customer_type', 'customer__branch',
            'vehicle_type_model', 'vehicle_type_model__vehicle_type',
            'make', 'brand_model', 'color', 'emission_standard',
        )
        invoices_qs = Invoice.objects.filter(
            is_deleted=False,
            date=today,
            vehicle__isnull=False,
        ).select_related(
            'branch', 'customer', 'customer__customer_type', 'customer__branch',
            'vehicle', 'vehicle__customer', 'vehicle__customer__customer_type', 'vehicle__customer__branch',
            'vehicle__vehicle_type_model', 'vehicle__vehicle_type_model__vehicle_type',
            'vehicle__make', 'vehicle__brand_model', 'vehicle__color', 'vehicle__emission_standard',
        ).order_by('-date_added', '-auto_id')

        if effective_branch_id:
            vehicles_qs = vehicles_qs.filter(customer__branch_id=effective_branch_id)
            invoices_qs = invoices_qs.filter(branch_id=effective_branch_id)
        elif company:
            vehicles_qs = vehicles_qs.filter(customer__company=company)
            invoices_qs = invoices_qs.filter(branch__company=company)

        queue_entries_qs = TodayQueueEntry.objects.filter(
            is_deleted=False,
            queue_date=today,
            vehicle__is_deleted=False,
            customer__is_deleted=False,
        ).select_related(
            'branch', 'customer', 'customer__customer_type', 'customer__branch',
            'vehicle', 'vehicle__customer', 'vehicle__customer__customer_type', 'vehicle__customer__branch',
            'vehicle__vehicle_type_model', 'vehicle__vehicle_type_model__vehicle_type',
            'vehicle__make', 'vehicle__brand_model', 'vehicle__color', 'vehicle__emission_standard',
        ).order_by('-date_added')

        if effective_branch_id:
            queue_entries_qs = queue_entries_qs.filter(branch_id=effective_branch_id)
        elif company:
            queue_entries_qs = queue_entries_qs.filter(Q(company=company) | Q(customer__company=company))

        def serialize_customer_vehicle(v, cust):
            v_type_name = (
                v.vehicle_type_model.vehicle_type.name
                if v.vehicle_type_model and v.vehicle_type_model.vehicle_type else ''
            )
            v_model_name = v.vehicle_type_model.name if v.vehicle_type_model else 'Unknown'
            v_payload = {
                'id': str(v.id),
                'no': v.vehicle_number,
                'number': v.vehicle_number,
                'vehicle_type_model_id': str(v.vehicle_type_model_id) if v.vehicle_type_model_id else '',
                'vehicle_type_id': str(v.vehicle_type_model.vehicle_type_id) if (v.vehicle_type_model_id and v.vehicle_type_model.vehicle_type_id) else '',
                'make_id': str(v.make_id or ''),
                'brand_model_id': str(v.brand_model_id or ''),
                'color_id': str(v.color_id or ''),
                'type': v_model_name,
                'vehicle_type': v_type_name,
                'wheel_type': v.wheel_type or 'normal_wheel',
                'fuel_type': v.fuel_type or '',
                'make': v.make.name if v.make else '',
                'model': (v.brand_model.name if v.brand_model else '') or v_model_name,
                'color': v.color.name if v.color else '',
                'current_odometer_km': getattr(v, 'current_odometer_km', None) or 0,
                'date_added': v.date_added.isoformat() if v.date_added else '',
            }
            c_payload = {
                'id': str(cust.id),
                'name': cust.name,
                'type': cust.customer_type.name if cust.customer_type else 'Regular',
                'customer_type_id': str(cust.customer_type.id) if cust.customer_type else '',
                'phone': cust.phone or '',
                'whatsapp': cust.whatsapp_number or '',
                'email': cust.email or '',
                'address': cust.address or '',
                'state': getattr(cust, 'state', None) or '',
                'tax_number': cust.tax_number or '',
                'tin_number': cust.tin_number or '',
                'branch_id': str(cust.branch.id) if cust.branch else '',
                'branch': cust.branch.name if cust.branch else '',
                'vehicles': [v_payload],
            }
            return c_payload, v_payload

        queue_map = {}

        # First record all vehicles invoiced today (ordered newest invoice first)
        for inv in invoices_qs:
            v = inv.vehicle
            cust = inv.customer or (v.customer if v else None)
            if not v or not cust or v.is_deleted or cust.is_deleted:
                continue
            vid = str(v.id)
            if vid not in queue_map:
                c_payload, v_payload = serialize_customer_vehicle(v, cust)
                sort_ts = inv.date_added.timestamp() if inv.date_added else 0.0
                queue_map[vid] = {
                    'vehicle_id': vid,
                    'customer': c_payload,
                    'vehicle': v_payload,
                    'is_invoiced_today': True,
                    'can_remove': False,
                    'is_manual_queue': False,
                    'invoice_id': str(inv.id),
                    'invoice_number': inv.invoice_number,
                    'invoice_total': f"{float(inv.total or 0):.2f}",
                    'invoice_count': 1,
                    'time_display': inv.date_added.strftime('%I:%M %p') if inv.date_added else '',
                    'branch_name': inv.branch.name if inv.branch else (cust.branch.name if cust.branch else ''),
                    '_sort_ts': sort_ts,
                }
            else:
                queue_map[vid]['invoice_count'] += 1

        # Next add vehicles created today that are not yet invoiced today
        for v in vehicles_qs:
            vid = str(v.id)
            if vid in queue_map:
                continue
            cust = v.customer
            c_payload, v_payload = serialize_customer_vehicle(v, cust)
            sort_ts = v.date_added.timestamp() if v.date_added else 0.0
            queue_map[vid] = {
                'vehicle_id': vid,
                'customer': c_payload,
                'vehicle': v_payload,
                'is_invoiced_today': False,
                'can_remove': False,
                'is_manual_queue': False,
                'invoice_id': None,
                'invoice_number': None,
                'invoice_total': None,
                'invoice_count': 0,
                'time_display': v.date_added.strftime('%I:%M %p') if v.date_added else '',
                'branch_name': cust.branch.name if cust.branch else '',
                '_sort_ts': sort_ts,
            }

        # Next add manually queued existing vehicles for today
        for entry in queue_entries_qs:
            v = entry.vehicle
            vid = str(v.id)
            if vid in queue_map:
                continue
            cust = entry.customer or v.customer
            c_payload, v_payload = serialize_customer_vehicle(v, cust)
            sort_ts = entry.date_added.timestamp() if entry.date_added else 0.0
            queue_map[vid] = {
                'vehicle_id': vid,
                'customer': c_payload,
                'vehicle': v_payload,
                'is_invoiced_today': False,
                'can_remove': True,
                'is_manual_queue': True,
                'queue_entry_id': str(entry.id),
                'invoice_id': None,
                'invoice_number': None,
                'invoice_total': None,
                'invoice_count': 0,
                'time_display': entry.date_added.strftime('%I:%M %p') if entry.date_added else '',
                'branch_name': entry.branch.name if entry.branch else (cust.branch.name if cust.branch else ''),
                '_sort_ts': sort_ts,
            }

        items = list(queue_map.values())
        # Pending (not invoiced) FIRST, Invoiced LAST; newest first within each group
        items.sort(key=lambda x: (1 if x['is_invoiced_today'] else 0, -x['_sort_ts']))
        for item in items:
            item.pop('_sort_ts', None)

        pending_count = sum(1 for i in items if not i['is_invoiced_today'])
        invoiced_count = sum(1 for i in items if i['is_invoiced_today'])

        return JsonResponse({
            'success': True,
            'date': str(today),
            'pending_count': pending_count,
            'invoiced_count': invoiced_count,
            'total_count': len(items),
            'items': items,
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_new_job_today_queue_add(request):
    """Add an existing CustomerVehicle into today's New Job queue."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)

    user = _get_api_or_session_user(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from finance_management.models import Invoice
        data = json.loads(request.body or '{}')
        vehicle_id = (data.get('vehicle_id') or '').strip()
        branch_id = (data.get('branch_id') or '').strip()
        if not vehicle_id:
            return JsonResponse({'success': False, 'message': 'vehicle_id is required'}, status=400)

        role_name = getattr(getattr(getattr(user, 'profile', None), 'role', None), 'name', None)
        managed_branch = getattr(user, 'managed_branch', None)
        company = _resolve_user_company(user, branch_id=branch_id)

        vehicle = CustomerVehicle.objects.select_related(
            'customer', 'customer__branch', 'customer__company'
        ).filter(id=vehicle_id, is_deleted=False, customer__is_deleted=False).first()
        if not vehicle:
            return JsonResponse({'success': False, 'message': 'Vehicle not found'}, status=404)

        if company and vehicle.customer.company_id != company.id and role_name != 'SUPER_ADMIN' and not user.is_superuser:
            return JsonResponse({'success': False, 'message': 'Vehicle does not belong to your company'}, status=403)

        effective_branch_id = str(managed_branch.id) if (role_name == 'BRANCH_ADMIN' and managed_branch) else branch_id
        target_branch = None
        if effective_branch_id:
            target_branch = Branch.objects.filter(id=effective_branch_id, is_deleted=False).first()
        if not target_branch:
            target_branch = vehicle.customer.branch

        today = timezone.now().date()
        invoiced_qs = Invoice.objects.filter(is_deleted=False, date=today, vehicle=vehicle)
        if target_branch:
            invoiced_qs = invoiced_qs.filter(branch=target_branch)
        elif company:
            invoiced_qs = invoiced_qs.filter(branch__company=company)
        latest_inv = invoiced_qs.order_by('-date_added', '-auto_id').first()

        existing = TodayQueueEntry.objects.filter(
            branch=target_branch,
            vehicle=vehicle,
            queue_date=today,
        ).first()

        already_in_queue = False
        if existing:
            if existing.is_deleted:
                existing.is_deleted = False
                existing.date_added = timezone.now()
                existing.customer = vehicle.customer
                existing.company = company or vehicle.customer.company
                existing.save(update_fields=['is_deleted', 'date_added', 'customer', 'company'])
            else:
                already_in_queue = True
        else:
            TodayQueueEntry.objects.create(
                auto_id=get_auto_id(TodayQueueEntry),
                creator=user,
                company=company or vehicle.customer.company,
                branch=target_branch,
                customer=vehicle.customer,
                vehicle=vehicle,
                queue_date=today,
            )

        return JsonResponse({
            'success': True,
            'vehicle_id': str(vehicle.id),
            'vehicle_number': vehicle.vehicle_number,
            'is_invoiced_today': bool(latest_inv),
            'invoice_number': latest_inv.invoice_number if latest_inv else None,
            'already_in_queue': already_in_queue,
            'message': (
                f"{vehicle.vehicle_number} already invoiced today ({latest_inv.invoice_number})."
                if latest_inv else
                (f"{vehicle.vehicle_number} is already in Today's Queue." if already_in_queue else f"{vehicle.vehicle_number} added to Today's Queue.")
            ),
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_new_job_today_queue_remove(request):
    """Remove a manually added vehicle from today's New Job queue."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)

    user = _get_api_or_session_user(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body or '{}')
        vehicle_id = (data.get('vehicle_id') or '').strip()
        queue_entry_id = (data.get('queue_entry_id') or '').strip()
        branch_id = (data.get('branch_id') or '').strip()
        if not vehicle_id and not queue_entry_id:
            return JsonResponse({'success': False, 'message': 'vehicle_id or queue_entry_id is required'}, status=400)

        role_name = getattr(getattr(getattr(user, 'profile', None), 'role', None), 'name', None)
        managed_branch = getattr(user, 'managed_branch', None)
        company = _resolve_user_company(user, branch_id=branch_id)
        effective_branch_id = str(managed_branch.id) if (role_name == 'BRANCH_ADMIN' and managed_branch) else branch_id

        today = timezone.now().date()
        qs = TodayQueueEntry.objects.filter(is_deleted=False, queue_date=today)
        if queue_entry_id:
            qs = qs.filter(id=queue_entry_id)
        else:
            qs = qs.filter(vehicle_id=vehicle_id)
        if effective_branch_id:
            qs = qs.filter(branch_id=effective_branch_id)
        elif company:
            qs = qs.filter(Q(company=company) | Q(customer__company=company))

        updated = qs.update(is_deleted=True)
        return JsonResponse({'success': True, 'removed': updated > 0})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_edit_extra(request, id=None):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    company = getattr(user.profile, 'company', None) if hasattr(user, 'profile') else None
    if not company and not user.is_superuser:
        return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
        
    try:
        from .models import Extra
        from service_management.models import ServiceType
        
        data = json.loads(request.body or '{}')
        extra_id = id or data.get('id') or data.get('extra_id')
        if not extra_id:
            return JsonResponse({'success': False, 'message': 'extra id is required'}, status=400)
            
        extra = get_object_or_404(Extra, id=extra_id, is_deleted=False)
        if extra.company and extra.company != company and not user.is_superuser:
            return JsonResponse({'success': False, 'message': 'Permission denied'}, status=403)

        name = data.get('name', '').strip()
        if name:
            if Extra.objects.filter(company=company, name__iexact=name, is_deleted=False).exclude(id=extra.id).exists():
                return JsonResponse({'success': False, 'message': 'An extra item with this name already exists'}, status=400)
            extra.name = name

        service_type_id = data.get('service_type_id') or data.get('service_category_id')
        if service_type_id is not None:
            if service_type_id:
                extra.service_type = get_object_or_404(ServiceType, id=service_type_id, is_deleted=False)
            else:
                extra.service_type = None

        extra.updater = user
        extra.save()

        return JsonResponse({
            'success': True,
            'message': 'Extra item updated successfully',
            'extra': {
                'id': str(extra.id),
                'name': extra.name,
                'service_type_id': str(extra.service_type.id) if extra.service_type else None,
                'service_type_name': extra.service_type.name if extra.service_type else None,
            }
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_delete_extra(request, id=None):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
        
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
        
    company = getattr(user.profile, 'company', None) if hasattr(user, 'profile') else None
    if not company and not user.is_superuser:
        return JsonResponse({'success': False, 'message': 'No company associated with user'}, status=400)
        
    try:
        from .models import Extra
        
        data = json.loads(request.body or '{}') if request.body else {}
        extra_id = id or data.get('id') or data.get('extra_id')
        if not extra_id:
            return JsonResponse({'success': False, 'message': 'extra id is required'}, status=400)
            
        extra = get_object_or_404(Extra, id=extra_id, is_deleted=False)
        if extra.company and extra.company != company and not user.is_superuser:
            return JsonResponse({'success': False, 'message': 'Permission denied'}, status=403)

        extra.is_deleted = True
        extra.updater = user
        extra.save()

        return JsonResponse({
            'success': True,
            'message': 'Extra item deleted successfully'
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)



@csrf_exempt
def api_report_daywise_consolidated(request):
    """
    Daywise consolidated reports:
    - income: Daywise invoice count, total total, total collected.
    - profit: Daywise total income, total expense, net profit.
    - collection: Daywise payment collection by mode.
    - outstanding: Daywise outstanding invoice count and balance.
    """
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from django.db.models import Sum, Count, F, Q, ExpressionWrapper, DecimalField
    from django.db import models
    from finance_management.models import Invoice, Receipt
    from master.models import ExpenseEntry
    from datetime import timedelta

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    report_type = request.GET.get('type', 'income')

    # Construct the base date list to ensure we cover all days in the range (even empty ones)
    date_list = []
    curr = from_date
    while curr <= to_date:
        date_list.append(curr)
        curr += timedelta(days=1)

    # Let's map branch scopes for Receipt
    receipt_scope = {}
    if 'branch' in scope:
        receipt_scope['invoice__branch'] = scope['branch']
    elif 'branch__company' in scope:
        receipt_scope['invoice__branch__company'] = scope['branch__company']

    rows = []

    if report_type == 'income':
        inv_qs = Invoice.objects.filter(
            is_deleted=False,
            date__gte=from_date,
            date__lte=to_date,
            **scope
        ).values('date').annotate(
            count=Count('id'),
            total_income=models.Sum('total'),
            total_collected=models.Sum('amount_collected')
        )
        inv_map = {item['date']: item for item in inv_qs}

        total_income_sum = 0.0
        total_collected_sum = 0.0
        total_jobs_sum = 0

        for d in date_list:
            item = inv_map.get(d)
            count = item['count'] if item else 0
            income = float(item['total_income'] or 0.0) if item else 0.0
            collected = float(item['total_collected'] or 0.0) if item else 0.0

            total_income_sum += income
            total_collected_sum += collected
            total_jobs_sum += count

            rows.append({
                'date': d.strftime('%d-%m-%Y'),
                'count': count,
                'income': str(round(income, 2)),
                'collected': str(round(collected, 2)),
            })

        rows.reverse()

        return JsonResponse({
            'success': True,
            'from_date': str(from_date),
            'to_date': str(to_date),
            'total_income': str(round(total_income_sum, 2)),
            'total_collected': str(round(total_collected_sum, 2)),
            'total_jobs': total_jobs_sum,
            'rows': rows,
        })

    elif report_type == 'profit':
        # Income from Invoices
        inv_qs = Invoice.objects.filter(
            is_deleted=False,
            date__gte=from_date,
            date__lte=to_date,
            **scope
        ).values('date').annotate(
            income=models.Sum('total')
        )
        inv_map = {item['date']: float(item['income'] or 0.0) for item in inv_qs}

        # Expense from ExpenseEntry
        exp_qs = ExpenseEntry.objects.filter(
            is_deleted=False,
            expense_date__gte=from_date,
            expense_date__lte=to_date,
            **scope
        ).values('expense_date').annotate(
            expense=models.Sum('amount')
        )
        exp_map = {item['expense_date']: float(item['expense'] or 0.0) for item in exp_qs}

        total_income_sum = 0.0
        total_expense_sum = 0.0
        total_profit_sum = 0.0

        for d in date_list:
            income = inv_map.get(d, 0.0)
            expense = exp_map.get(d, 0.0)
            profit = income - expense

            total_income_sum += income
            total_expense_sum += expense
            total_profit_sum += profit

            rows.append({
                'date': d.strftime('%d-%m-%Y'),
                'income': str(round(income, 2)),
                'expense': str(round(expense, 2)),
                'profit': str(round(profit, 2)),
            })

        rows.reverse()

        return JsonResponse({
            'success': True,
            'from_date': str(from_date),
            'to_date': str(to_date),
            'total_income': str(round(total_income_sum, 2)),
            'total_expense': str(round(total_expense_sum, 2)),
            'total_profit': str(round(total_profit_sum, 2)),
            'rows': rows,
        })

    elif report_type == 'collection':
        rec_qs = Receipt.objects.filter(
            created_at__date__gte=from_date,
            created_at__date__lte=to_date,
            **receipt_scope
        ).values('created_at__date').annotate(
            cash=models.Sum('amount', filter=Q(payment_mode='cash')),
            cheque=models.Sum('amount', filter=Q(payment_mode='cheque')),
            online=models.Sum('amount', filter=Q(payment_mode='online')),
            total=models.Sum('amount')
        )
        rec_map = {item['created_at__date']: item for item in rec_qs}

        total_cash = 0.0
        total_cheque = 0.0
        total_online = 0.0
        total_all = 0.0

        for d in date_list:
            item = rec_map.get(d)
            cash = float(item['cash'] or 0.0) if item else 0.0
            cheque = float(item['cheque'] or 0.0) if item else 0.0
            online = float(item['online'] or 0.0) if item else 0.0
            total = float(item['total'] or 0.0) if item else 0.0

            total_cash += cash
            total_cheque += cheque
            total_online += online
            total_all += total

            rows.append({
                'date': d.strftime('%d-%m-%Y'),
                'cash': str(round(cash, 2)),
                'cheque': str(round(cheque, 2)),
                'online': str(round(online, 2)),
                'total': str(round(total, 2)),
            })

        rows.reverse()

        return JsonResponse({
            'success': True,
            'from_date': str(from_date),
            'to_date': str(to_date),
            'total_cash': str(round(total_cash, 2)),
            'total_cheque': str(round(total_cheque, 2)),
            'total_online': str(round(total_online, 2)),
            'total_collected': str(round(total_all, 2)),
            'rows': rows,
        })

    elif report_type == 'outstanding':
        inv_qs = Invoice.objects.filter(
            is_deleted=False,
            date__gte=from_date,
            date__lte=to_date,
            **scope
        ).annotate(
            balance=ExpressionWrapper(F('total') - F('amount_collected'), output_field=DecimalField())
        ).filter(balance__gt=0).values('date').annotate(
            count=Count('id'),
            outstanding=models.Sum('balance')
        )
        inv_map = {item['date']: item for item in inv_qs}

        total_outstanding_sum = 0.0
        total_count_sum = 0

        for d in date_list:
            item = inv_map.get(d)
            count = item['count'] if item else 0
            outstanding = float(item['outstanding'] or 0.0) if item else 0.0

            total_outstanding_sum += outstanding
            total_count_sum += count

            rows.append({
                'date': d.strftime('%d-%m-%Y'),
                'count': count,
                'outstanding': str(round(outstanding, 2)),
            })

        rows.reverse()

        return JsonResponse({
            'success': True,
            'from_date': str(from_date),
            'to_date': str(to_date),
            'total_outstanding': str(round(total_outstanding_sum, 2)),
            'total_invoices': total_count_sum,
            'rows': rows,
        })

    else:
        return JsonResponse({'success': False, 'message': 'Invalid report type'}, status=400)


@csrf_exempt
def api_report_payment_type(request):
    """Payment Type report: returns total amounts collected grouped by payment mode, and all receipts."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from finance_management.models import Receipt
    from django.db.models import Sum

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    receipt_scope = {}
    if 'branch' in scope:
        receipt_scope['invoice__branch'] = scope['branch']
    elif 'branch__company' in scope:
        receipt_scope['invoice__branch__company'] = scope['branch__company']

    rec_qs = Receipt.objects.filter(
        created_at__date__gte=from_date,
        created_at__date__lte=to_date,
        **receipt_scope
    )

    # Group by payment mode
    grouped = rec_qs.values('payment_mode').annotate(total_amount=Sum('amount')).order_by('-total_amount')
    
    PAYMENT_LABELS = dict(Receipt.PAYMENT_CHOICES)
    
    summary = []
    total_collected = 0
    for item in grouped:
        mode = item['payment_mode']
        amt = item['total_amount'] or 0
        total_collected += amt
        summary.append({
            'payment_mode': mode,
            'payment_mode_display': PAYMENT_LABELS.get(mode, mode.title()),
            'total_amount': str(amt),
        })

    existing_modes = {item['payment_mode'] for item in grouped}
    for mode, label in Receipt.PAYMENT_CHOICES:
        if mode not in existing_modes:
            summary.append({
                'payment_mode': mode,
                'payment_mode_display': label,
                'total_amount': '0.00',
            })

    # Individual rows for detail table
    rec_qs = rec_qs.select_related('invoice', 'invoice__customer', 'invoice__vehicle', 'invoice__branch').order_by('-created_at')
    rows = []
    for rec in rec_qs:
        rows.append({
            'receipt_number': rec.receipt_number,
            'date': rec.created_at.date().strftime('%d-%m-%Y'),
            'invoice_number': rec.invoice.invoice_number,
            'customer': rec.invoice.customer.name,
            'phone': rec.invoice.customer.phone,
            'vehicle': rec.invoice.vehicle.vehicle_number if rec.invoice.vehicle else '',
            'branch': rec.invoice.branch.name if rec.invoice.branch else '',
            'amount': str(rec.amount),
            'payment_mode': PAYMENT_LABELS.get(rec.payment_mode, rec.payment_mode.title()),
            'remarks': rec.remarks or '',
        })

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_collected': str(total_collected),
        'summary': summary,
        'rows': rows,
    })


@csrf_exempt
def api_delete_customer(request):
    """Deletes a customer (sets is_deleted=True). Allowed only for COMPANY_ADMIN role."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    role = user.profile.role.name if user.profile.role else None
    if role != 'COMPANY_ADMIN':
        return JsonResponse({'success': False, 'message': 'Permission denied. Only Company Admin can delete customers.'}, status=403)

    try:
        data = json.loads(request.body)
        customer_id = data.get('customer_id')
        if not customer_id:
            return JsonResponse({'success': False, 'message': 'customer_id is required'}, status=400)

        company = user.profile.company
        customer = Customer.objects.get(id=customer_id, company=company, is_deleted=False)

        customer.is_deleted = True
        customer.save()

        # Also soft delete their vehicles
        customer.vehicles.filter(is_deleted=False).update(is_deleted=True)

        return JsonResponse({'success': True, 'message': 'Customer deleted successfully'})

    except Customer.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Customer not found'}, status=404)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


# =============================================================================
# Multi-Category Masters & Stock APIs
# =============================================================================

@csrf_exempt
def api_oil_products(request):
    """GET: List active oil products for the company or global master with branch stock."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        company = getattr(getattr(user, 'profile', None), 'company', None)
        from master.models import OilProduct, OilStock
        from client_management.models import Branch
        from django.db.models import Q
        
        branch = getattr(user, 'managed_branch', None)
        if not branch and hasattr(user, 'profile') and user.profile and getattr(user.profile, 'branch', None):
            branch = user.profile.branch
        if not branch and hasattr(user, 'profile') and user.profile and getattr(user.profile, 'company', None):
            branch = Branch.objects.filter(company=user.profile.company, is_deleted=False).first()
        if not branch:
            branch = Branch.objects.filter(is_deleted=False).first()

        stock_map = {}
        if branch:
            stocks = OilStock.objects.filter(branch=branch, is_deleted=False)
            for s in stocks:
                stock_map[s.oil_product_id] = float(s.quantity_litres)

        if company:
            products = OilProduct.objects.filter(
                Q(company=company) | Q(company__isnull=True),
                is_active=True, is_deleted=False
            ).select_related('oil_brand', 'oil_grade')
        else:
            products = OilProduct.objects.filter(
                is_active=True, is_deleted=False
            ).select_related('oil_brand', 'oil_grade')

        data = []
        for p in products:
            fuel_types = []
            if getattr(p, 'for_petrol', True):
                fuel_types.append('Petrol')
            if getattr(p, 'for_diesel', True):
                fuel_types.append('Diesel')
            data.append({
                'id': str(p.id),
                'category': getattr(p, 'category', 'Engine Oil') or 'Engine Oil',
                'brand': p.oil_brand.name if p.oil_brand else (p.brand or ''),
                'grade': p.oil_grade.name if p.oil_grade else (p.grade or ''),
                'name': p.name or '',
                'display_name': p.display_name,
                'price_per_litre': float(p.price_per_litre) if p.price_per_litre else 0.0,
                'recommended_qty_litres': float(p.recommended_qty_litres) if p.recommended_qty_litres else 1.0,
                'stock_qty': stock_map.get(p.id, 0.0),
                'oil_run_km': p.oil_run_km or 5000,
                'for_petrol': getattr(p, 'for_petrol', True),
                'for_diesel': getattr(p, 'for_diesel', True),
                'oil_run_days': getattr(p, 'oil_run_days', 180) or 180,
                'fuel_types': fuel_types,
                'fuel_types_display': ', '.join(fuel_types) if fuel_types else 'All',
            })
        return JsonResponse({'success': True, 'oil_products': data})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_oil_filters(request):
    """GET: List active oil filters for the company or global master.
       POST: Record stock-in for an oil filter.
    """
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    
    if request.method == 'GET':
        try:
            company = getattr(getattr(user, 'profile', None), 'company', None)
            from master.models import OilFilter
            from django.db.models import Q

            if company:
                filters = OilFilter.objects.filter(
                    Q(company=company) | Q(company__isnull=True),
                    is_active=True, is_deleted=False
                ).select_related('oil_filter_brand')
            else:
                filters = OilFilter.objects.filter(
                    is_active=True, is_deleted=False
                ).select_related('oil_filter_brand')

            data = [
                {
                    'id': str(f.id),
                    'brand_id': str(f.oil_filter_brand.id) if f.oil_filter_brand else '',
                    'brand_name': f.oil_filter_brand.name if f.oil_filter_brand else '',
                    'name': f.name or '',
                    'display_name': f.display_name,
                    'price': float(f.price) if f.price else 0.0,
                    'running_km': f.running_km or 5000,
                    'stock_qty': f.stock_qty or 0,
                }
                for f in filters
            ]
            return JsonResponse({'success': True, 'oil_filters': data})
        except Exception as e:
            return JsonResponse({'success': False, 'message': str(e)}, status=500)

    elif request.method == 'POST':
        try:
            data = json.loads(request.body)
            filter_id = data.get('oil_filter_id') or data.get('id')
            qty = int(data.get('quantity', 0))
            if not filter_id or qty <= 0:
                return JsonResponse({'success': False, 'message': 'Filter ID and valid quantity required'}, status=400)
            from master.models import OilFilter
            flt = OilFilter.objects.get(id=filter_id)
            flt.stock_qty = (flt.stock_qty or 0) + qty
            flt.save()
            return JsonResponse({'success': True, 'message': f'Added {qty} units to {flt.display_name} stock'})
        except Exception as e:
            return JsonResponse({'success': False, 'message': str(e)}, status=500)
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_get_oil_price(request):
    """GET: Return price_per_litre and recommended_qty for a given oil product + vehicle make.
    Query params: oil_product_id, vehicle_make_id (optional), vehicle_type_id (optional)
    """
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from master.models import OilProduct, OilProductPrice
        oil_product_id = request.GET.get('oil_product_id')
        vehicle_make_id = request.GET.get('vehicle_make_id')
        vehicle_type_id = request.GET.get('vehicle_type_id')

        if not oil_product_id:
            return JsonResponse({'success': False, 'message': 'oil_product_id required'}, status=400)

        p = OilProduct.objects.filter(id=oil_product_id, is_active=True, is_deleted=False).first()
        if p and p.price_per_litre and p.price_per_litre > 0:
            return JsonResponse({
                'success': True,
                'price_per_litre': float(p.price_per_litre),
                'recommended_qty_litres': float(p.recommended_qty_litres) if p.recommended_qty_litres else None,
            })

        # Fallback to OilProductPrice table if exists
        company = getattr(getattr(user, 'profile', None), 'company', None)
        base_qs = OilProductPrice.objects.filter(
            oil_product_id=oil_product_id,
            is_active=True,
            is_deleted=False,
        )
        if company:
            base_qs = base_qs.filter(company=company)

        pricing = None
        if vehicle_make_id:
            pricing = base_qs.filter(vehicle_make_id=vehicle_make_id).first()
        if pricing is None and vehicle_type_id:
            pricing = base_qs.filter(vehicle_type_id=vehicle_type_id, vehicle_make__isnull=True).first()
        if pricing is None:
            pricing = base_qs.filter(vehicle_type__isnull=True, vehicle_make__isnull=True).first()
        if pricing is None:
            pricing = base_qs.first()

        if pricing:
            return JsonResponse({
                'success': True,
                'price_per_litre': float(pricing.price_per_litre),
                'recommended_qty_litres': float(pricing.recommended_qty_litres) if pricing.recommended_qty_litres else None,
            })
        else:
            return JsonResponse({'success': True, 'price_per_litre': None, 'recommended_qty_litres': None})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_tyre_brands(request):
    """GET: List active tyre brands for the company (for app dropdown)."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        company = user.profile.company
        from master.models import TyreBrand
        brands = TyreBrand.objects.filter(
            company=company, is_active=True, is_deleted=False
        ).order_by('brand')
        data = [{'id': str(b.id), 'brand': b.brand} for b in brands]
        return JsonResponse({'success': True, 'tyre_brands': data})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_tyres(request):
    """GET: List active tyres for the company or global master.
       POST: Record stock update for a tyre.
    """
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    company = getattr(getattr(user, 'profile', None), 'company', None)
    try:
        from master.models import Tyre
        from django.db.models import Q
        if request.method == 'GET':
            if company:
                tyres = Tyre.objects.filter(Q(company=company) | Q(company__isnull=True), is_active=True, is_deleted=False)
            else:
                tyres = Tyre.objects.filter(is_active=True, is_deleted=False)
            tyres = tyres.select_related('tyre_brand').order_by('tyre_brand__brand', 'name', 'size')
            data = [{
                'id': str(t.id),
                'tyre_brand_id': str(t.tyre_brand.id) if t.tyre_brand else '',
                'tyre_brand_name': t.tyre_brand.brand if t.tyre_brand else '',
                'name': t.name,
                'size': t.size,
                'price': float(t.price),
                'stock_qty': t.stock_qty,
                'running_km': t.running_km,
                'pattern_type': t.pattern_type or '',
                'display_name': t.display_name,
            } for t in tyres]
            return JsonResponse({'success': True, 'tyres': data})
        elif request.method == 'POST':
            body = json.loads(request.body.decode('utf-8'))
            tyre_id = body.get('tyre_id')
            qty_add = int(body.get('stock_qty_add', 0))
            tyre = get_object_or_404(Tyre, id=tyre_id)
            tyre.stock_qty += qty_add
            tyre.save()
            return JsonResponse({'success': True, 'message': f'Stock updated for {tyre.display_name}', 'new_stock_qty': tyre.stock_qty})
        else:
            return JsonResponse({'success': False, 'message': 'Method not allowed'}, status=405)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_oil_stock(request):
    """GET: Current oil stock levels for the branch.
       POST: Record a stock-in transaction.
    """
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    # Resolve branch
    from client_management.models import Branch
    from django.db.models import Q
    company = getattr(getattr(user, 'profile', None), 'company', None)

    req_branch_id = request.GET.get('branch_id')
    if not req_branch_id and request.method == 'POST':
        try:
            parsed_data = json.loads(request.body)
            req_branch_id = parsed_data.get('branch_id')
        except Exception:
            pass

    branch = None
    if req_branch_id:
        try:
            branch = Branch.objects.get(id=req_branch_id, is_deleted=False)
        except Exception:
            pass

    if not branch:
        branch = getattr(user, 'managed_branch', None)
    if not branch and hasattr(user, 'profile') and user.profile and getattr(user.profile, 'branch', None):
        branch = user.profile.branch
    if not branch and company:
        branch = Branch.objects.filter(company=company, is_deleted=False).first()

    if request.method == 'GET':
        try:
            from master.models import OilProduct, OilStock
            if branch:
                # Seed stock records for all active products if missing
                all_products = OilProduct.objects.filter(
                    Q(company=branch.company) | Q(company__isnull=True),
                    is_active=True, is_deleted=False
                )
                for op in all_products:
                    OilStock.objects.get_or_create(
                        branch=branch, oil_product=op,
                        defaults={'auto_id': get_auto_id(OilStock), 'quantity_litres': 0.0, 'creator': user}
                    )
                stocks = OilStock.objects.filter(
                    branch=branch, is_deleted=False, oil_product__isnull=False, oil_product__is_deleted=False
                ).select_related('oil_product', 'oil_product__oil_brand', 'oil_product__oil_grade')
            else:
                stocks = OilStock.objects.none()

            data = []
            for s in stocks:
                if not s.oil_product:
                    continue
                brand_name = s.oil_product.oil_brand.name if s.oil_product.oil_brand else (s.oil_product.brand or '')
                grade_name = s.oil_product.oil_grade.name if s.oil_product.oil_grade else (s.oil_product.grade or '')
                data.append({
                    'id': str(s.id),
                    'oil_product_id': str(s.oil_product.id),
                    'oil_product': s.oil_product.display_name,
                    'brand': brand_name,
                    'grade': grade_name,
                    'quantity_litres': float(s.quantity_litres),
                    'low_stock_alert_litres': float(s.low_stock_alert_litres),
                    'is_low': s.is_low,
                    'volume_litres': float(s.oil_product.recommended_qty_litres) if s.oil_product.recommended_qty_litres else 1.0,
                })

            return JsonResponse({'success': True, 'oil_stock': data})
        except Exception as e:
            return JsonResponse({'success': False, 'message': str(e)}, status=500)

    elif request.method == 'POST':
        try:
            data = json.loads(request.body)
            if not branch:
                return JsonResponse({'success': False, 'message': 'No branch available'}, status=400)

            from master.models import OilProduct, OilStock, OilStockTransaction
            from decimal import Decimal
            oil_product_id = data.get('oil_product_id')
            quantity = Decimal(str(data.get('quantity_litres', 0)))
            if not oil_product_id or quantity <= 0:
                return JsonResponse({'success': False, 'message': 'oil_product_id and quantity_litres required'}, status=400)

            oil_product = OilProduct.objects.filter(
                Q(company=branch.company) | Q(company__isnull=True),
                id=oil_product_id, is_active=True, is_deleted=False
            ).first()
            if not oil_product:
                return JsonResponse({'success': False, 'message': 'Oil product not found'}, status=404)

            stock, _ = OilStock.objects.get_or_create(
                branch=branch, oil_product=oil_product,
                defaults={'auto_id': get_auto_id(OilStock), 'creator': user}
            )
            stock.quantity_litres += quantity
            stock.save()

            OilStockTransaction.objects.create(
                branch=branch,
                oil_product=oil_product,
                transaction_type=OilStockTransaction.TYPE_IN,
                quantity_litres=quantity,
                notes=data.get('notes', ''),
                auto_id=get_auto_id(OilStockTransaction),
                creator=user,
            )
            return JsonResponse({
                'success': True,
                'message': f'{quantity}L added to stock',
                'new_balance': float(stock.quantity_litres),
            })
        except Exception as e:
            return JsonResponse({'success': False, 'message': str(e)}, status=500)

    return JsonResponse({'success': False, 'message': 'Method not allowed'}, status=405)


@csrf_exempt
def api_vehicle_service_history(request, vehicle_id):
    """GET: Full service history for a vehicle, grouped by category."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        vehicle = CustomerVehicle.objects.get(id=vehicle_id, is_deleted=False)
        from finance_management.models import Invoice, InvoiceServiceDetail
        invoices = Invoice.objects.filter(
            vehicle=vehicle, is_deleted=False
        ).order_by('-date', '-date_added', '-auto_id').prefetch_related('items', 'items__service_detail', 'assigned_staffs')

        from_date_str = request.GET.get('from_date')
        to_date_str = request.GET.get('to_date')
        if from_date_str:
            invoices = invoices.filter(date__gte=from_date_str)
        if to_date_str:
            invoices = invoices.filter(date__lte=to_date_str)

        from booking_management.models import ReminderPlan
        from datetime import timedelta

        history = []
        for inv in invoices:
            # Fetch all reminder plans for this invoice
            plans = ReminderPlan.objects.filter(invoice=inv, is_deleted=False).order_by('scheduled_date')
            inv_reminders = [
                {
                    'reminder_no': p.reminder_no,
                    'scheduled_date': str(p.scheduled_date) if p.scheduled_date else None,
                    'template_name': p.template_name or '',
                    'is_sent': p.is_sent,
                }
                for p in plans
            ]

            assigned_staff_names = [s.name for s in inv.assigned_staffs.all() if hasattr(s, 'name')]

            services_summary = []
            stock_items_summary = []
            extras_summary = []
            all_items_summary = []

            for it in inv.items.filter(is_deleted=False).select_related('service', 'stock_item', 'extra'):
                line_total = float(it.net_taxable_amount) if it.net_taxable_amount is not None else (float(it.rate or 0) * float(it.qty or 1) - float(it.discount or 0))
                item_info = {
                    'name': it.service_name,
                    'qty': float(it.qty or 1),
                    'rate': float(it.rate or 0),
                    'discount': float(it.discount or 0),
                    'total': line_total,
                    'remarks': it.remarks or '',
                    'is_operational': bool(getattr(it, 'is_operational', False)),
                }

                if getattr(it, 'stock_item', None):
                    item_info['stock_item_name'] = it.stock_item.item_name if it.stock_item else it.service_name
                    item_info['item_type'] = 'stock_item'
                    stock_items_summary.append(item_info)
                elif getattr(it, 'extra', None):
                    item_info['extra_name'] = it.extra.name if it.extra else it.service_name
                    item_info['item_type'] = 'extra'
                    extras_summary.append(item_info)
                else:
                    item_info['item_type'] = 'service'
                    services_summary.append(item_info)

                all_items_summary.append(item_info)

            for item in inv.items.all():
                entry = {
                    'invoice_id': str(inv.id),
                    'invoice_number': inv.invoice_number,
                    'date': str(inv.date),
                    'created_at': inv.date_added.strftime('%d-%m-%Y %H:%M') if inv.date_added else '',
                    'service_name': item.service_name,
                    'category': 'washing',
                    'rate': float(item.rate),
                    'qty': float(item.qty or 1),
                    'item_discount': float(item.discount or 0),
                    'net_taxable_amount': float(item.net_taxable_amount or 0),
                    'remarks': item.remarks or '',
                    'branch_name': inv.branch.name if inv.branch else '',
                    'customer_name': inv.customer.name if inv.customer else '',
                    'customer_phone': inv.customer.phone if inv.customer else '',
                    'assigned_staffs': assigned_staff_names,
                    'invoice_subtotal': float(inv.subtotal or 0),
                    'invoice_discount': float(inv.discount or 0),
                    'invoice_tax': float(inv.tax_amount or 0),
                    'invoice_total': float(inv.total or 0),
                    'amount_collected': float(inv.amount_collected or 0),
                    'invoice_type': inv.invoice_type,
                    'invoice_remarks': inv.remarks or '',
                    'services': services_summary,
                    'stock_items': stock_items_summary,
                    'extras': extras_summary,
                    'all_items': all_items_summary,
                    'reminders': inv_reminders,
                }
                sd = None
                try:
                    sd = item.service_detail
                except Exception:
                    sd = None

                if sd:
                    entry['category'] = sd.service_category
                    if sd.service_category == 'oil_change':
                        entry['oil_product'] = sd.oil_product.display_name if sd.oil_product else ''
                        entry['oil_litres'] = float(sd.oil_litres_used) if sd.oil_litres_used else 0
                        entry['oil_filter_changed'] = sd.oil_filter_changed
                        entry['oil_filter_name'] = sd.oil_filter.name if sd.oil_filter else ''
                        entry['oil_filter_price'] = float(sd.oil_filter_price or 0)
                        entry['odometer'] = sd.odometer_at_service
                        entry['next_oil_change_km'] = sd.next_oil_change_km
                        entry['next_oil_change_date'] = str(sd.next_oil_change_date) if sd.next_oil_change_date else None
                    elif sd.service_category == 'tyre_change':
                        entry['tyre_brand'] = sd.tyre_brand.brand if sd.tyre_brand else ''
                        entry['tyre_size'] = sd.tyre_size
                        entry['tyres_count'] = sd.tyres_changed_count
                        entry['odometer'] = sd.odometer_at_service
                        entry['next_tyre_change_km'] = sd.next_tyre_change_km
                        entry['next_tyre_change_date'] = str(sd.next_tyre_change_date) if sd.next_tyre_change_date else None
                    elif sd.service_category == 'wheel_alignment':
                        entry['alignment_done'] = sd.alignment_done
                        entry['balancing_done'] = sd.balancing_done
                        entry['alignment_notes'] = sd.alignment_notes or ''
                        entry['odometer'] = sd.odometer_at_service
                        entry['next_alignment_km'] = sd.next_alignment_km
                    elif sd.service_category in ['smoke_test', 'pollution_test']:
                        if sd.next_smoke_test_date:
                            entry['next_smoke_test_date'] = str(sd.next_smoke_test_date)
                            entry['reminder_1_date'] = str(sd.next_smoke_test_date - timedelta(days=15))
                            entry['reminder_2_date'] = str(sd.next_smoke_test_date - timedelta(days=3))

                # Check for smoke test in service_name if category not explicitly set
                s_name_lower = (item.service_name or '').lower()
                if (not sd or sd.service_category not in ['smoke_test', 'pollution_test']) and ('smoke' in s_name_lower or 'pollution' in s_name_lower):
                    entry['category'] = 'smoke_test'
                    next_date = vehicle.next_smoke_test_date
                    if next_date:
                        entry['next_smoke_test_date'] = str(next_date)
                        entry['reminder_1_date'] = str(next_date - timedelta(days=15))
                        entry['reminder_2_date'] = str(next_date - timedelta(days=3))

                history.append(entry)

        vehicle_model_name = ''
        if hasattr(vehicle, 'vehicle_type_model') and vehicle.vehicle_type_model:
            vehicle_model_name = getattr(vehicle.vehicle_type_model, 'name', '')
        elif hasattr(vehicle, 'brand_model') and vehicle.brand_model:
            vehicle_model_name = getattr(vehicle.brand_model, 'name', '')

        next_service = {
            'vehicle_number': vehicle.vehicle_number,
            'vehicle_model': vehicle_model_name,
            'current_odometer_km': vehicle.current_odometer_km,
            'next_oil_change_km': vehicle.next_oil_change_km,
            'next_tyre_change_km': vehicle.next_tyre_change_km,
            'next_alignment_km': getattr(vehicle, 'next_alignment_km', None),
            'last_oil_change_date': str(vehicle.last_oil_change_date) if vehicle.last_oil_change_date else None,
            'last_tyre_change_date': str(vehicle.last_tyre_change_date) if vehicle.last_tyre_change_date else None,
            'last_alignment_date': str(vehicle.last_alignment_date) if getattr(vehicle, 'last_alignment_date', None) else None,
            'last_smoke_test_date': str(vehicle.last_smoke_test_date) if getattr(vehicle, 'last_smoke_test_date', None) else None,
            'next_smoke_test_date': str(vehicle.next_smoke_test_date) if getattr(vehicle, 'next_smoke_test_date', None) else None,
        }

        vehicle_details = {
            'id': str(vehicle.id),
            'vehicle_number': vehicle.vehicle_number,
            'make': vehicle.make.name if (hasattr(vehicle, 'make') and vehicle.make) else '',
            'model': vehicle_model_name,
            'variant_trim': getattr(vehicle, 'variant_trim', '') or '',
            'model_year': getattr(vehicle, 'model_year', '') or '',
            'type': vehicle.vehicle_type_model.vehicle_type.name if (vehicle.vehicle_type_model and vehicle.vehicle_type_model.vehicle_type) else '',
            'segment': vehicle.segment or '',
            'color': vehicle.color.name if (hasattr(vehicle, 'color') and vehicle.color) else '',
            'fuel_type': vehicle.get_fuel_type_display() if hasattr(vehicle, 'get_fuel_type_display') else (vehicle.fuel_type or ''),
            'transmission': vehicle.transmission_type or '',
            'odometer': vehicle.current_odometer_km or 0,
            'chassis_number': vehicle.chassis_number or '',
            'engine_number': vehicle.engine_number or '',
            'customer_name': vehicle.customer.name if vehicle.customer else '',
            'customer_phone': vehicle.customer.phone if vehicle.customer else '',
            'customer_whatsapp': getattr(vehicle.customer, 'whatsapp_number', '') or '',
            'visits_count': invoices.count(),
        }

        return JsonResponse({'success': True, 'history': history, 'next_service': next_service, 'vehicle': vehicle_details})
    except CustomerVehicle.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Vehicle not found'}, status=404)
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_branch_categories(request):
    """GET: List service categories and which are enabled for the current branch."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        branch = user.managed_branch if hasattr(user, 'managed_branch') else None
        if not branch:
            return JsonResponse({'success': False, 'message': 'No branch assigned'}, status=400)
        from service_management.models import ServiceType
        all_types = ServiceType.objects.filter(is_deleted=False).order_by('name')
        enabled_slugs = set(
            BranchServiceCategory.objects.filter(
                branch=branch, is_enabled=True, is_deleted=False
            ).values_list('service_type__slug', flat=True)
        )
        data = [
            {
                'id': str(st.id),
                'name': st.name,
                'slug': st.slug or '',
                'is_enabled': (st.slug in enabled_slugs) if st.slug else False,
            }
            for st in all_types
        ]
        return JsonResponse({'success': True, 'categories': data})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_report_oil_change(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    
    from finance_management.models import InvoiceServiceDetail
    from django.db.models import Sum

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    invoice_filter = {
        'invoice__is_deleted': False,
        'invoice__date__gte': from_date,
        'invoice__date__lte': to_date,
    }
    if 'branch' in scope:
        invoice_filter['invoice__branch'] = scope['branch']
    elif 'customer__company' in scope:
        invoice_filter['invoice__customer__company'] = scope['customer__company']

    qs = InvoiceServiceDetail.objects.filter(
        service_category='oil_change',
        is_deleted=False,
        **invoice_filter
    ).select_related('invoice', 'invoice__customer', 'invoice__vehicle', 'invoice__branch', 'oil_product').order_by('-invoice__date')

    rows = []
    total_litres = 0.0
    for sd in qs:
        litres = float(sd.oil_litres_used) if sd.oil_litres_used else 0.0
        total_litres += litres
        rows.append({
            'date': sd.invoice.date.strftime('%d-%m-%Y') if sd.invoice else '',
            'invoice_number': sd.invoice.invoice_number if sd.invoice else '',
            'customer': sd.invoice.customer.name if sd.invoice else '',
            'vehicle': sd.invoice.vehicle.vehicle_number if (sd.invoice and sd.invoice.vehicle) else '',
            'branch': sd.invoice.branch.name if (sd.invoice and sd.invoice.branch) else '',
            'oil_product': sd.oil_product.display_name if sd.oil_product else '',
            'oil_litres': litres,
            'oil_filter_changed': 'Yes' if sd.oil_filter_changed else 'No',
            'odometer': sd.odometer_at_service or 0,
            'next_oil_change_km': sd.next_oil_change_km or 0,
        })

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_jobs': qs.count(),
        'total_litres': total_litres,
        'rows': rows,
    })


@csrf_exempt
def api_report_tyre_change(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from finance_management.models import InvoiceServiceDetail

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    invoice_filter = {
        'invoice__is_deleted': False,
        'invoice__date__gte': from_date,
        'invoice__date__lte': to_date,
    }
    if 'branch' in scope:
        invoice_filter['invoice__branch'] = scope['branch']
    elif 'customer__company' in scope:
        invoice_filter['invoice__customer__company'] = scope['customer__company']

    qs = InvoiceServiceDetail.objects.filter(
        service_category='tyre_change',
        is_deleted=False,
        **invoice_filter
    ).select_related('invoice', 'invoice__customer', 'invoice__vehicle', 'invoice__branch', 'tyre_brand').order_by('-invoice__date')

    rows = []
    total_tyres = 0
    for sd in qs:
        count = sd.tyres_changed_count or 0
        total_tyres += count
        rows.append({
            'date': sd.invoice.date.strftime('%d-%m-%Y') if sd.invoice else '',
            'invoice_number': sd.invoice.invoice_number if sd.invoice else '',
            'customer': sd.invoice.customer.name if sd.invoice else '',
            'vehicle': sd.invoice.vehicle.vehicle_number if (sd.invoice and sd.invoice.vehicle) else '',
            'branch': sd.invoice.branch.name if (sd.invoice and sd.invoice.branch) else '',
            'tyre_brand': sd.tyre_brand.brand if sd.tyre_brand else '',
            'tyre_size': sd.tyre_size or '',
            'tyres_count': count,
            'odometer': sd.odometer_at_service or 0,
            'next_tyre_change_km': sd.next_tyre_change_km or 0,
        })

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_jobs': qs.count(),
        'total_tyres': total_tyres,
        'rows': rows,
    })


@csrf_exempt
def api_report_wheel_alignment(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from finance_management.models import InvoiceServiceDetail

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    invoice_filter = {
        'invoice__is_deleted': False,
        'invoice__date__gte': from_date,
        'invoice__date__lte': to_date,
    }
    if 'branch' in scope:
        invoice_filter['invoice__branch'] = scope['branch']
    elif 'customer__company' in scope:
        invoice_filter['invoice__customer__company'] = scope['customer__company']

    qs = InvoiceServiceDetail.objects.filter(
        service_category='wheel_alignment',
        is_deleted=False,
        **invoice_filter
    ).select_related('invoice', 'invoice__customer', 'invoice__vehicle', 'invoice__branch').order_by('-invoice__date')

    rows = []
    for sd in qs:
        rows.append({
            'date': sd.invoice.date.strftime('%d-%m-%Y') if sd.invoice else '',
            'invoice_number': sd.invoice.invoice_number if sd.invoice else '',
            'customer': sd.invoice.customer.name if sd.invoice else '',
            'vehicle': sd.invoice.vehicle.vehicle_number if (sd.invoice and sd.invoice.vehicle) else '',
            'branch': sd.invoice.branch.name if (sd.invoice and sd.invoice.branch) else '',
            'alignment_done': 'Yes' if sd.alignment_done else 'No',
            'balancing_done': 'Yes' if sd.balancing_done else 'No',
            'odometer': sd.odometer_at_service or 0,
            'notes': sd.alignment_notes or '',
        })

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_jobs': qs.count(),
        'rows': rows,
    })


@csrf_exempt
def api_report_oil_stock_ledger(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from master.models import OilStockTransaction

    from_date, to_date = _parse_dates(request)
    company, scope = _report_scope(user, request.GET.get('branch_id'))

    ledger_filter = {
        'is_deleted': False,
        'created_at__date__gte': from_date,
        'created_at__date__lte': to_date,
    }
    if 'branch' in scope:
        ledger_filter['branch'] = scope['branch']
    elif 'customer__company' in scope:
        ledger_filter['branch__company'] = scope['customer__company']

    qs = OilStockTransaction.objects.filter(
        **ledger_filter
    ).select_related('branch', 'oil_product', 'creator').order_by('-created_at')

    rows = []
    total_stock_in = 0.0
    total_stock_out = 0.0

    for tx in qs:
        qty = float(tx.quantity_litres)
        tx_type = 'IN' if tx.transaction_type == OilStockTransaction.TYPE_IN else 'OUT'
        if tx.transaction_type == OilStockTransaction.TYPE_IN:
            total_stock_in += qty
        else:
            total_stock_out += qty

        rows.append({
            'date': tx.created_at.strftime('%d-%m-%Y'),
            'branch': tx.branch.name if tx.branch else '',
            'oil_product': tx.oil_product.display_name if tx.oil_product else '',
            'transaction_type': tx_type,
            'quantity_litres': qty,
            'creator': tx.creator.username if tx.creator else '',
            'notes': tx.notes or '',
        })

    return JsonResponse({
        'success': True,
        'from_date': str(from_date),
        'to_date': str(to_date),
        'total_transactions': qs.count(),
        'total_stock_in': total_stock_in,
        'total_stock_out': total_stock_out,
        'rows': rows,
    })


def _get_obj_by_uuid(model_cls, obj_id):
    if not obj_id or str(obj_id).strip() == '' or str(obj_id).strip().lower() in ('none', 'null', 'n/a'):
        return None
    try:
        import uuid
        valid_uuid = uuid.UUID(str(obj_id).strip())
        return model_cls.objects.filter(id=valid_uuid).first()
    except Exception:
        return None

def _log_quotation_wa(msg):
    try:
        with open('/tmp/whatsapp_quotation.log', 'a') as f:
            f.write(msg + '\n')
    except Exception:
        pass


def send_quotation_whatsapp_background(quotation_id, base_url):
    try:
        from client_management.models import WhatsAppSetting
        from booking_management.api_views import send_whatsapp_simple, send_whatsapp_template, clean_whatsapp_number
        from finance_management.views import generate_quotation_pdf_file
        
        if not base_url or '127.0.0.1' in base_url or 'localhost' in base_url:
            base_url = 'http://68.183.94.11:78'
        
        quotation = None
        # 1. Look for JobQuotation first (from mobile/job pipeline)
        try:
            from booking_management.models import JobQuotation
            quotation = JobQuotation.objects.filter(id=quotation_id, is_deleted=False).select_related(
                'customer', 'vehicle', 'branch'
            ).first()
        except Exception:
            pass

        # 2. Look for regular Quotation
        if not quotation:
            try:
                from client_management.models import Quotation
                quotation = Quotation.objects.filter(id=quotation_id, is_deleted=False).select_related(
                    'customer', 'vehicle', 'branch'
                ).first()
            except Exception:
                pass

        if not quotation:
            _log_quotation_wa(f"Quotation {quotation_id} not found in JobQuotation or Quotation")
            return

        customer = quotation.customer
        if not customer:
            return
            
        phone_to_send = customer.whatsapp_number or customer.phone
        if not phone_to_send:
            _log_quotation_wa(f"Quotation {quotation_id}: Customer {customer.name} has no phone")
            return
            
        cleaned_num = clean_whatsapp_number(phone_to_send)
        if not cleaned_num:
            return
            
        pdf_url = ""
        try:
            pdf_url = generate_quotation_pdf_file(quotation, base_url, overwrite=False)
        except Exception as pe:
            _log_quotation_wa(f"PDF gen error: {pe}")

        company = (quotation.branch.company if quotation.branch else None) or (customer.company if customer else None)
        setting = None
        if company:
            setting = WhatsAppSetting.objects.filter(company=company, is_deleted=False).first()

        if not setting or not setting.username or not setting.password:
            _log_quotation_wa(f"Quotation {quotation_id}: Missing/incomplete WhatsAppSetting for company {company}")
            return

        currency = '₹'
        if company and getattr(company, 'country', None) and getattr(company.country, 'currency_symbol', None):
            currency = company.country.currency_symbol

        total_val = float(getattr(quotation, 'grand_total', None) or getattr(quotation, 'total', 0) or 0)
        veh_str = quotation.vehicle.vehicle_number if getattr(quotation, 'vehicle', None) else "N/A"
        comp_name = company.company_name if company else "Auto Care"
        branch_name = quotation.branch.name if quotation.branch else ""

        message_text = (
            f"📋 *QUOTATION ESTIMATE #{quotation.quotation_number}*\n\n"
            f"Dear *{customer.name}*,\n"
            f"Thank you for contacting *{comp_name}*{f' ({branch_name})' if branch_name else ''}!\n\n"
            f"🚗 Vehicle: *{veh_str}*\n"
            f"💰 Estimated Total: *{currency} {total_val:.2f}*\n\n"
            f"Please find your vehicle service quotation estimate. Awaiting your order confirmation.\n"
        )
        if pdf_url:
            message_text += f"\n📥 *View / Download Quotation PDF:*\n{pdf_url}\n"
        message_text += "\nHave a great day! ✨"

        _log_quotation_wa(f"SEND QUOT WA: id={quotation_id}, num={cleaned_num}, setting={setting}, pdf_url={pdf_url}")

        res = None
        if setting.is_official_api:
            tmpl_name = 'quotation'
            params = [customer.name]
            res = send_whatsapp_template(cleaned_num, tmpl_name, params, doc_url=pdf_url, setting=setting)
            _log_quotation_wa(f"SEND QUOT WA RESULT: {res}")
            # If official template failed or not found, fall back to simple text + pdf message
            res_str = str(res or '').lower()
            if not res or ('trackid' not in res_str and 'alert_' not in res_str):
                _log_quotation_wa("Official template did not return trackid, falling back to simple message")
                res = send_whatsapp_simple(cleaned_num, message_text, setting=setting, media_url=pdf_url)
                _log_quotation_wa(f"SEND QUOT WA SIMPLE FALLBACK RESULT: {res}")
        else:
            res = send_whatsapp_simple(cleaned_num, message_text, setting=setting, media_url=pdf_url)
            _log_quotation_wa(f"SEND QUOT WA SIMPLE RESULT: {res}")
    except Exception as e:
        import traceback
        _log_quotation_wa(f"Error sending quotation whatsapp: {e}\n{traceback.format_exc()}")


@csrf_exempt
def api_create_quotation(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from client_management.models import Customer, Branch, CustomerVehicle, Quotation, QuotationItem, QuotationExtra, Stock
        from service_management.models import Service

        data = json.loads(request.body)
        customer_id = data.get('customer_id')
        vehicle_id = data.get('vehicle_id')
        lead_id = data.get('lead_id')
        revised_from_id = data.get('revision_of_id')
        items = data.get('items', [])
        extras = data.get('extras', [])

        if not customer_id or not vehicle_id:
            return JsonResponse({'success': False, 'message': 'customer_id and vehicle_id are required'}, status=400)

        customer = _get_obj_by_uuid(Customer, customer_id)
        if not customer:
            return JsonResponse({'success': False, 'message': 'Customer not found'}, status=404)

        vehicle = _get_obj_by_uuid(CustomerVehicle, vehicle_id)
        if not vehicle:
            return JsonResponse({'success': False, 'message': 'Vehicle not found'}, status=404)
        if str(vehicle.customer_id) != str(customer.id):
            return JsonResponse({'success': False, 'message': 'Vehicle does not belong to the selected customer'}, status=400)

        branch = getattr(user, 'managed_branch', None) or customer.branch
        revised_from = None
        if revised_from_id:
            revised_from = _get_obj_by_uuid(Quotation, revised_from_id)
            if (not revised_from or revised_from.is_deleted or
                    str(revised_from.customer_id) != str(customer.id) or
                    str(revised_from.vehicle_id) != str(vehicle.id)):
                return JsonResponse({'success': False, 'message': 'Original quotation does not match this customer and vehicle'}, status=400)
            lead_id = lead_id or revised_from.lead_id
        lead = None
        if lead_id:
            from client_management.models import Lead
            lead = _get_obj_by_uuid(Lead, lead_id)
            if not lead or lead.is_deleted or lead.company_id != customer.company_id:
                return JsonResponse({'success': False, 'message': 'Lead not found for this customer company'}, status=404)
            branch = lead.branch or branch

        count = Quotation.objects.count() + 1
        quotation_number = f"QT-{count:04d}"

        quotation = Quotation.objects.create(
            quotation_number=quotation_number,
            customer=customer,
            vehicle=vehicle,
            branch=branch,
            lead=lead,
            revised_from=revised_from,
            additional_services=data.get('additional_services', ''),
            additional_days_needed=int(data.get('additional_days_needed', 0) or 0),
            subtotal=Decimal(str(data.get('subtotal', 0))),
            tax_percentage=Decimal(str(data.get('tax_percentage', 0))),
            tax_amount=Decimal(str(data.get('tax_amount', 0))),
            discount=Decimal(str(data.get('discount', 0))),
            discount_type=str(data.get('discount_type', 'amount')),
            discount_percentage=Decimal(str(data.get('discount_percentage', 0))),
            grand_total=Decimal(str(data.get('grand_total', 0))),
            is_grand_total=bool(data.get('is_grand_total', True)),
            auto_id=get_auto_id(Quotation),
            creator=user
        )

        for it in items:
            srv_id = it.get('service_id')
            stk_id = it.get('stock_item_id')
            srv = _get_obj_by_uuid(Service, srv_id) if srv_id else None
            stk = _get_obj_by_uuid(Stock, stk_id) if stk_id else None

            QuotationItem.objects.create(
                quotation=quotation,
                service=srv,
                service_name=it.get('service_name', srv.name if srv else ''),
                stock_item=stk,
                stock_item_name=it.get('stock_item_name', stk.item_name if stk else ''),
                warranty_years=Decimal(str(it.get('warranty_years', 0))),
                rate=Decimal(str(it.get('rate', 0))),
                free_topup=str(it.get('free_topup', '') or ''),
                quantity=Decimal(str(it.get('quantity', it.get('qty', it.get('stock_qty', 1))) or 1)),
                auto_id=get_auto_id(QuotationItem),
                creator=user
            )

        for ex in extras:
            price = Decimal(str(ex.get('price', 0) or 0))
            quantity = Decimal(str(ex.get('quantity', ex.get('qty', 1)) or 1))
            disc_type = str(ex.get('discount_type', 'amount') or 'amount')
            disc_pct = Decimal(str(ex.get('discount_percentage', 0) or 0))
            disc_val = Decimal(str(ex.get('discount', 0) or 0))

            line_sub = price * quantity
            if disc_type == 'percentage':
                calc_discount = (line_sub * disc_pct) / Decimal('100')
            else:
                calc_discount = disc_val
            tot = ex.get('total')
            if tot is not None:
                line_total = Decimal(str(tot))
            else:
                line_total = max(Decimal('0'), line_sub - calc_discount)

            QuotationExtra.objects.create(
                quotation=quotation,
                name=ex.get('name', ''),
                price=price,
                quantity=quantity,
                discount=calc_discount,
                discount_type=disc_type,
                discount_percentage=disc_pct,
                total=line_total,
                remarks=ex.get('remarks', ex.get('description', '')),
                auto_id=get_auto_id(QuotationExtra),
                creator=user
            )

        if lead:
            from client_management.models import LeadFollowUp
            lead.status = Lead.STATUS_QUOTED
            lead.save(update_fields=['status', 'date_updated'])
            LeadFollowUp.objects.create(
                lead=lead,
                remarks=f'Quotation {quotation.quotation_number} created',
                status=Lead.STATUS_QUOTED,
                auto_id=get_auto_id(LeadFollowUp),
                creator=user,
            )

        # Trigger WhatsApp sending for quotation in background thread
        import threading
        base_url = 'http://68.183.94.11:78'
        threading.Thread(
            target=send_quotation_whatsapp_background,
            args=(quotation.id, base_url),
            daemon=True
        ).start()

        return JsonResponse({
            'success': True,
            'quotation_id': str(quotation.id),
            'quotation_number': quotation.quotation_number,
            'message': 'Quotation created successfully'
        })
    except Exception as e:
        import traceback
        return JsonResponse({'success': False, 'message': str(e), 'trace': traceback.format_exc()}, status=500)


@csrf_exempt
def api_get_quotation_list(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from .models import Quotation
        quotations = Quotation.objects.filter(is_deleted=False).select_related('customer', 'vehicle', 'branch', 'lead').order_by('-date_added')

        prof = getattr(user, 'profile', None)
        role = getattr(prof, 'role', None) if prof else None
        role_name = getattr(role, 'name', None) if role else None
        company = getattr(prof, 'company', None) if prof else None

        if role_name == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
            quotations = quotations.filter(branch=user.managed_branch)
        elif company:
            quotations = quotations.filter(branch__company=company)

        from_date_str = request.GET.get('from_date')
        to_date_str = request.GET.get('to_date')
        if from_date_str:
            quotations = quotations.filter(date_added__date__gte=from_date_str)
        if to_date_str:
            quotations = quotations.filter(date_added__date__lte=to_date_str)

        result = []
        for q in quotations:
            customer_name = q.customer.name if q.customer else ''
            customer_phone = q.customer.phone if q.customer else ''
            vehicle_number = q.vehicle.vehicle_number if q.vehicle else ''
            branch_name = q.branch.name if q.branch else ''
            grand_total = float(q.grand_total) if q.grand_total is not None else 0.0
            created_at = q.date_added.strftime('%Y-%m-%d %H:%M') if q.date_added else ''
            date_str = q.date_added.strftime('%Y-%m-%d') if q.date_added else ''

            converted_job = getattr(q, 'job_card', None)
            result.append({
                'id': str(q.id),
                'quotation_number': q.quotation_number or '',
                'customer_name': customer_name,
                'customer_phone': customer_phone,
                'vehicle_number': vehicle_number,
                'branch_name': branch_name,
                'grand_total': grand_total,
                'lead_id': str(q.lead_id) if q.lead_id else '',
                'lead_status': q.lead.status if q.lead_id else '',
                'is_accepted': q.is_accepted,
                'revision_of_id': str(q.revised_from_id) if q.revised_from_id else '',
                'revision_count': q.revisions.filter(is_deleted=False).count(),
                'job_card_id': str(converted_job.id) if converted_job else '',
                'created_at': created_at,
                'date': date_str,
            })

        return JsonResponse({'success': True, 'quotations': result})
    except Exception as e:
        import traceback
        return JsonResponse({'success': False, 'message': str(e), 'trace': traceback.format_exc()}, status=500)


@csrf_exempt
def api_get_quotation_detail(request, quotation_id=None):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        q_id = quotation_id or request.GET.get('id')
        from .models import Quotation
        quotation = _get_obj_by_uuid(Quotation, q_id)
        if not quotation or quotation.is_deleted:
            return JsonResponse({'success': False, 'message': 'Quotation not found'}, status=404)
        branch = quotation.branch
        company = (branch.company if branch else None) or (quotation.customer.company if quotation.customer else None) or getattr(getattr(user, 'profile', None), 'company', None)

        company_logo = ''
        company_seal = ''
        branch_logo = ''
        if company:
            logo_field = getattr(company, 'logo_color', None) or getattr(company, 'logo_bw', None)
            if logo_field:
                try:
                    company_logo = request.build_absolute_uri(logo_field.url)
                except Exception:
                    company_logo = ''
            if getattr(company, 'company_seal', None):
                try:
                    company_seal = request.build_absolute_uri(company.company_seal.url)
                except Exception:
                    company_seal = ''
        if branch and getattr(branch, 'logo', None):
            try:
                branch_logo = request.build_absolute_uri(branch.logo.url)
            except Exception:
                branch_logo = ''

        items = [{
            'id': str(it.id),
            'service_id': str(it.service.id) if it.service else None,
            'service_name': it.service_name or (it.service.name if it.service else ''),
            'stock_item_id': str(it.stock_item.id) if it.stock_item else None,
            'stock_item_name': it.stock_item_name or (it.stock_item.item_name if it.stock_item else ''),
            'warranty_years': float(it.warranty_years) if it.warranty_years is not None else 0.0,
            'rate': float(it.rate) if it.rate is not None else 0.0,
            'free_topup': it.free_topup or '',
            'quantity': float(getattr(it, 'quantity', 1) or 1),
            'stock_qty': float(getattr(it, 'quantity', 1) or 1),
        } for it in quotation.items.filter(is_deleted=False).order_by('auto_id')]

        extras = [{
            'id': str(ex.id),
            'name': ex.name or '',
            'price': float(ex.price) if ex.price is not None else 0.0,
            'quantity': float(getattr(ex, 'quantity', 1) or 1),
            'qty': float(getattr(ex, 'quantity', 1) or 1),
            'discount': float(getattr(ex, 'discount', 0) or 0),
            'discount_type': getattr(ex, 'discount_type', 'amount') or 'amount',
            'discount_percentage': float(getattr(ex, 'discount_percentage', 0) or 0),
            'total': float(getattr(ex, 'total', 0) or 0) if getattr(ex, 'total', None) is not None else max(0.0, (float(ex.price or 0) * float(getattr(ex, 'quantity', 1) or 1) - float(getattr(ex, 'discount', 0) or 0))),
            'remarks': getattr(ex, 'remarks', '') or '',
        } for ex in quotation.extras.filter(is_deleted=False).order_by('auto_id')]

        vehicle_model_name = ''
        if quotation.vehicle:
            if hasattr(quotation.vehicle, 'vehicle_type_model') and quotation.vehicle.vehicle_type_model:
                vehicle_model_name = getattr(quotation.vehicle.vehicle_type_model, 'name', '')
            elif hasattr(quotation.vehicle, 'brand_model') and quotation.vehicle.brand_model:
                vehicle_model_name = getattr(quotation.vehicle.brand_model, 'name', '')

        customer_name = quotation.customer.name if quotation.customer else ''
        customer_phone = quotation.customer.phone if quotation.customer else ''
        customer_type_name = ''
        if quotation.customer and hasattr(quotation.customer, 'customer_type') and quotation.customer.customer_type:
            customer_type_name = getattr(quotation.customer.customer_type, 'name', '')

        return JsonResponse({
            'success': True,
            'quotation': {
                'id': str(quotation.id),
                'quotation_number': quotation.quotation_number or '',
                'lead_id': str(quotation.lead_id) if quotation.lead_id else '',
                'is_accepted': quotation.is_accepted,
                'revision_of_id': str(quotation.revised_from_id) if quotation.revised_from_id else '',
                'revision_count': quotation.revisions.filter(is_deleted=False).count(),
                'accepted_at': quotation.accepted_at.strftime('%Y-%m-%d %H:%M') if quotation.accepted_at else '',
                'job_card_id': str(quotation.job_card.id) if hasattr(quotation, 'job_card') else '',
                'customer_id': str(quotation.customer.id) if quotation.customer else '',
                'customer_name': customer_name,
                'customer_phone': customer_phone,
                'customer_type': customer_type_name,
                'vehicle_id': str(quotation.vehicle.id) if quotation.vehicle else None,
                'vehicle_number': quotation.vehicle.vehicle_number if quotation.vehicle else '',
                'vehicle_type': quotation.vehicle.vehicle_type.name if quotation.vehicle and quotation.vehicle.vehicle_type else '',
                'vehicle_model': vehicle_model_name,
                'branch_name': quotation.branch.name if quotation.branch else '',
                'additional_services': quotation.additional_services or '',
                'additional_days_needed': quotation.additional_days_needed or 0,
                'subtotal': float(quotation.subtotal) if quotation.subtotal is not None else 0.0,
                'tax_percentage': float(quotation.tax_percentage) if quotation.tax_percentage is not None else 0.0,
                'tax_amount': float(quotation.tax_amount) if quotation.tax_amount is not None else 0.0,
                'discount': float(quotation.discount) if quotation.discount is not None else 0.0,
                'discount_type': getattr(quotation, 'discount_type', 'amount') or 'amount',
                'discount_percentage': float(getattr(quotation, 'discount_percentage', 0)) if getattr(quotation, 'discount_percentage', None) is not None else 0.0,
                'grand_total': float(quotation.grand_total) if quotation.grand_total is not None else 0.0,
                'is_grand_total': getattr(quotation, 'is_grand_total', True),
                'date': quotation.date_added.strftime('%d-%m-%Y %H:%M') if quotation.date_added else '',
                'company_logo': company_logo,
                'company_seal': company_seal,
                'branch_logo': branch_logo,
                'items': items,
                'extras': extras,
            }
        })
    except Exception as e:
        import traceback
        return JsonResponse({'success': False, 'message': str(e), 'trace': traceback.format_exc()}, status=500)


@csrf_exempt
def api_update_quotation(request, quotation_id=None):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
        q_id = quotation_id or data.get('id')
        from .models import Quotation, QuotationItem, QuotationExtra, Stock
        from service_management.models import Service

        quotation = _get_obj_by_uuid(Quotation, q_id)
        if not quotation or quotation.is_deleted:
            return JsonResponse({'success': False, 'message': 'Quotation not found'}, status=404)
        if quotation.is_accepted:
            return JsonResponse({'success': False, 'message': 'Accepted quotations cannot be edited. Create a revised quotation instead.'}, status=409)

        items = data.get('items', [])
        extras = data.get('extras', [])
        quotation.additional_services = data.get('additional_services', quotation.additional_services)
        quotation.additional_days_needed = int(data.get('additional_days_needed', quotation.additional_days_needed) or 0)
        quotation.subtotal = Decimal(str(data.get('subtotal', quotation.subtotal)))
        quotation.tax_percentage = Decimal(str(data.get('tax_percentage', quotation.tax_percentage)))
        quotation.tax_amount = Decimal(str(data.get('tax_amount', quotation.tax_amount)))
        quotation.discount = Decimal(str(data.get('discount', quotation.discount)))
        if 'discount_type' in data:
            quotation.discount_type = str(data.get('discount_type', quotation.discount_type))
        if 'discount_percentage' in data:
            quotation.discount_percentage = Decimal(str(data.get('discount_percentage', quotation.discount_percentage)))
        quotation.grand_total = Decimal(str(data.get('grand_total', quotation.grand_total)))
        if 'is_grand_total' in data:
            quotation.is_grand_total = bool(data.get('is_grand_total'))
        quotation.save()

        quotation.items.all().delete()
        quotation.extras.all().delete()

        for it in items:
            srv_id = it.get('service_id')
            stk_id = it.get('stock_item_id')
            srv = _get_obj_by_uuid(Service, srv_id)
            stk = _get_obj_by_uuid(Stock, stk_id)

            QuotationItem.objects.create(
                quotation=quotation,
                service=srv,
                service_name=it.get('service_name', srv.name if srv else ''),
                stock_item=stk,
                stock_item_name=it.get('stock_item_name', stk.item_name if stk else ''),
                warranty_years=Decimal(str(it.get('warranty_years', 0))),
                rate=Decimal(str(it.get('rate', 0))),
                free_topup=str(it.get('free_topup', '') or ''),
                quantity=Decimal(str(it.get('quantity', it.get('qty', it.get('stock_qty', 1))) or 1)),
                auto_id=get_auto_id(QuotationItem),
                creator=user
            )

        for ex in extras:
            price = Decimal(str(ex.get('price', 0) or 0))
            quantity = Decimal(str(ex.get('quantity', ex.get('qty', 1)) or 1))
            disc_type = str(ex.get('discount_type', 'amount') or 'amount')
            disc_pct = Decimal(str(ex.get('discount_percentage', 0) or 0))
            disc_val = Decimal(str(ex.get('discount', 0) or 0))

            line_sub = price * quantity
            if disc_type == 'percentage':
                calc_discount = (line_sub * disc_pct) / Decimal('100')
            else:
                calc_discount = disc_val
            tot = ex.get('total')
            if tot is not None:
                line_total = Decimal(str(tot))
            else:
                line_total = max(Decimal('0'), line_sub - calc_discount)

            QuotationExtra.objects.create(
                quotation=quotation,
                name=ex.get('name', ''),
                price=price,
                quantity=quantity,
                discount=calc_discount,
                discount_type=disc_type,
                discount_percentage=disc_pct,
                total=line_total,
                remarks=ex.get('remarks', ex.get('description', '')),
                auto_id=get_auto_id(QuotationExtra),
                creator=user
            )

        return JsonResponse({
            'success': True,
            'quotation_id': str(quotation.id),
            'quotation_number': quotation.quotation_number,
            'message': 'Quotation updated successfully'
        })
    except Exception as e:
        import traceback
        return JsonResponse({'success': False, 'message': str(e), 'trace': traceback.format_exc()}, status=500)


@csrf_exempt
def api_accept_quotation(request, quotation_id):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from .models import Quotation, Lead, LeadFollowUp
        quotation = Quotation.objects.select_related('customer', 'branch', 'lead').filter(
            id=quotation_id, is_deleted=False
        ).first()
        if not quotation:
            return JsonResponse({'success': False, 'message': 'Quotation not found'}, status=404)

        company, branch = _resolve_lead_user(user)
        quote_company = (quotation.branch.company if quotation.branch else None) or quotation.customer.company
        quote_company_id = getattr(quote_company, 'id', None)
        if company and quote_company_id:
            if str(company.id) != str(quote_company_id):
                return JsonResponse({'success': False, 'message': 'Forbidden'}, status=403)
        else:
            return JsonResponse({'success': False, 'message': 'Company not found'}, status=403)
        if quotation.branch_id and getattr(user, 'managed_branch_id', None) and str(quotation.branch_id) != str(user.managed_branch_id):
            return JsonResponse({'success': False, 'message': 'Forbidden'}, status=403)

        with transaction.atomic():
            if not quotation.is_accepted:
                quotation.is_accepted = True
                quotation.accepted_at = timezone.now()
                quotation.accepted_by = user
                quotation.save(update_fields=['is_accepted', 'accepted_at', 'accepted_by', 'date_updated'])
                if quotation.lead_id:
                    lead = quotation.lead
                    lead.status = Lead.STATUS_SUCCESS
                    lead.success_chance = Decimal('100')
                    lead.save(update_fields=['status', 'success_chance', 'date_updated'])
                    LeadFollowUp.objects.create(
                        lead=lead,
                        remarks=f'Quotation {quotation.quotation_number} accepted',
                        status=Lead.STATUS_SUCCESS,
                        success_chance=Decimal('100'),
                        auto_id=get_auto_id(LeadFollowUp),
                        creator=user,
                    )
        return JsonResponse({'success': True, 'is_accepted': True, 'message': 'Quotation accepted'})
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=500)


@csrf_exempt
def api_delete_quotation(request, quotation_id=None):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from .models import Quotation, QuotationItem, QuotationExtra
        if not quotation_id:
            try:
                body = json.loads(request.body)
                quotation_id = body.get('id') or body.get('quotation_id')
            except Exception:
                quotation_id = request.POST.get('id') or request.POST.get('quotation_id')

        quotation = Quotation.objects.filter(id=quotation_id, is_deleted=False).first()
        if not quotation:
            return JsonResponse({'success': False, 'message': 'Quotation not found'}, status=404)

        company, branch = _resolve_lead_user(user)
        quote_company = (quotation.branch.company if quotation.branch else None) or quotation.customer.company
        quote_company_id = getattr(quote_company, 'id', None)
        if company and quote_company_id and str(company.id) != str(quote_company_id):
            return JsonResponse({'success': False, 'message': 'Forbidden'}, status=403)

        with transaction.atomic():
            quotation.items.filter(is_deleted=False).update(is_deleted=True, updater=user)
            quotation.extras.filter(is_deleted=False).update(is_deleted=True, updater=user)
            quotation.is_deleted = True
            quotation.updater = user
            quotation.save(update_fields=['is_deleted', 'updater', 'date_updated'])

        return JsonResponse({'success': True, 'quotation_id': str(quotation.id), 'message': 'Quotation deleted successfully'})
    except Exception as exc:
        import traceback
        traceback.print_exc()
        return JsonResponse({'success': False, 'message': str(exc)}, status=500)


@csrf_exempt
def api_insurance_companies(request):
    """GET: List active insurance companies for app dropdown."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from master.models import InsuranceCompany
        from django.db.models import Q
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if company:
            comps = InsuranceCompany.objects.filter(Q(company=company) | Q(company__isnull=True), is_active=True, is_deleted=False)
        else:
            comps = InsuranceCompany.objects.filter(is_active=True, is_deleted=False)
        data = [{'id': str(c.id), 'name': c.name} for c in comps.order_by('name')]
        return JsonResponse({'success': True, 'insurance_companies': data})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_oil_brands(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from master.models import OilBrand
        brands = OilBrand.objects.filter(is_active=True, is_deleted=False).order_by('name')
        data = [{'id': str(b.id), 'name': b.name} for b in brands]
        return JsonResponse({'success': True, 'brands': data})
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=500)


@csrf_exempt
def api_oil_brands_create(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from core.functions import get_auto_id
        from master.models import OilBrand
        try:
            body = json.loads(request.body)
            name = (body.get('name') or '').strip()
        except Exception:
            name = (request.POST.get('name') or '').strip()
        if not name:
            return JsonResponse({'success': False, 'message': 'Oil brand name is required'}, status=400)
        brand = OilBrand.objects.filter(name__iexact=name, is_deleted=False).first()
        if not brand:
            brand = OilBrand.objects.create(
                name=name, is_active=True, auto_id=get_auto_id(OilBrand), creator=user
            )
        return JsonResponse({'success': True, 'brand': {'id': str(brand.id), 'name': brand.name}})
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=500)


@csrf_exempt
def api_oil_grades(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from master.models import OilGrade
        grades = OilGrade.objects.filter(is_active=True, is_deleted=False).order_by('name')
        data = [{'id': str(g.id), 'name': g.name} for g in grades]
        return JsonResponse({'success': True, 'grades': data})
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=500)


@csrf_exempt
def api_oil_grades_create(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from core.functions import get_auto_id
        from master.models import OilGrade
        try:
            body = json.loads(request.body)
            name = (body.get('name') or '').strip()
        except Exception:
            name = (request.POST.get('name') or '').strip()
        if not name:
            return JsonResponse({'success': False, 'message': 'Oil grade is required'}, status=400)
        grade = OilGrade.objects.filter(name__iexact=name, is_deleted=False).first()
        if not grade:
            grade = OilGrade.objects.create(
                name=name, is_active=True, auto_id=get_auto_id(OilGrade), creator=user
            )
        return JsonResponse({'success': True, 'grade': {'id': str(grade.id), 'name': grade.name}})
    except Exception as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=500)


@csrf_exempt
def api_battery_makes(request):
    """GET: List active battery makes for app dropdown."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from master.models import BatteryMake
        from django.db.models import Q
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if company:
            makes = BatteryMake.objects.filter(Q(company=company) | Q(company__isnull=True), is_active=True, is_deleted=False)
        else:
            makes = BatteryMake.objects.filter(is_active=True, is_deleted=False)
        data = [{'id': str(m.id), 'name': m.name} for m in makes.order_by('name')]
        return JsonResponse({'success': True, 'battery_makes': data})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_battery_amperes(request):
    """GET: List active battery amperes for app dropdown."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from master.models import BatteryAmpere
        from django.db.models import Q
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if company:
            amperes = BatteryAmpere.objects.filter(Q(company=company) | Q(company__isnull=True), is_active=True, is_deleted=False)
        else:
            amperes = BatteryAmpere.objects.filter(is_active=True, is_deleted=False)
        data = [{'id': str(a.id), 'name': a.name} for a in amperes.order_by('name')]
        return JsonResponse({'success': True, 'battery_amperes': data})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_battery_segments(request):
    """GET: List active battery segments for app dropdown."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from master.models import BatterySegment
        from django.db.models import Q
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if company:
            segments = BatterySegment.objects.filter(Q(company=company) | Q(company__isnull=True), is_active=True, is_deleted=False)
        else:
            segments = BatterySegment.objects.filter(is_active=True, is_deleted=False)
        data = [{'id': str(s.id), 'name': s.name} for s in segments.order_by('name')]
        return JsonResponse({'success': True, 'battery_segments': data})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_batteries(request):
    """GET: List active batteries for app selection."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from master.models import Battery
        from django.db.models import Q
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if company:
            batteries = Battery.objects.filter(Q(company=company) | Q(company__isnull=True), is_active=True, is_deleted=False)
        else:
            batteries = Battery.objects.filter(is_active=True, is_deleted=False)
        batteries = batteries.select_related('make', 'ampere', 'segment').order_by('make__name', 'ampere__name')
        data = [{
            'id': str(b.id),
            'make_id': str(b.make.id) if b.make else '',
            'make_name': b.make.name if b.make else '',
            'ampere_id': str(b.ampere.id) if b.ampere else '',
            'ampere_name': b.ampere.name if b.ampere else '',
            'segment_id': str(b.segment.id) if b.segment else '',
            'segment_name': b.segment.name if b.segment else '',
            'warranty_years': float(b.warranty_years),
            'price': float(b.price),
            'stock_qty': b.stock_qty,
            'display_name': b.display_name,
        } for b in batteries]
        return JsonResponse({'success': True, 'batteries': data})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


# =============================================================================
# SENIOR ERP PURCHASE & SUPPLIER PAYABLES APIS
# =============================================================================

@csrf_exempt
def api_create_purchase_invoice(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from master.models import Supplier, PurchaseInvoice, PurchaseInvoiceItem
        from master.services import process_purchase_invoice_save
        from .models import Stock, Branch
        from decimal import Decimal

        data = json.loads(request.body)
        supplier_id = data.get('supplier_id')
        purchase_inv_number = (data.get('purchase_inv_number') or '').strip()
        invoice_date = data.get('invoice_date')
        purchase_type = data.get('purchase_type', 'CASH')
        payment_mode = data.get('payment_mode', 'CASH')
        amount_paid = Decimal(str(data.get('amount_paid', 0) or 0))
        items_data = data.get('items', [])

        if not supplier_id or not invoice_date or not items_data:
            return JsonResponse({'success': False, 'message': 'supplier_id, invoice_date, and items are required'}, status=400)

        company = getattr(getattr(user, 'profile', None), 'company', None)
        if not company:
            branch_temp = getattr(user, 'managed_branch', None)
            if branch_temp:
                company = branch_temp.company

        if not company:
            return JsonResponse({'success': False, 'message': 'User profile is not linked to any company'}, status=400)

        branch = getattr(user, 'managed_branch', None)
        if not branch and company:
            branch = Branch.objects.filter(company=company, is_deleted=False).first()

        if not branch:
            return JsonResponse({'success': False, 'message': 'No active branch found for company'}, status=400)

        supplier = Supplier.objects.filter(id=supplier_id).first()
        if not supplier:
            return JsonResponse({'success': False, 'message': 'Selected supplier not found'}, status=400)

        subtotal = Decimal('0.00')
        tax_total = Decimal('0.00')
        grand_total = Decimal('0.00')

        parsed_items = []
        for row in items_data:
            stk_id = row.get('stock_id')
            stk = Stock.objects.filter(id=stk_id).first() if stk_id else None
            rate = Decimal(str(row.get('rate', 0)))
            qty = Decimal(str(row.get('qty', 1)))
            tax_pct = Decimal(str(row.get('tax_percent', 0)))
            conv = Decimal(str(row.get('conversion_count', 1)))

            line_sub = rate * qty
            line_tax = line_sub * (tax_pct / Decimal('100'))
            line_total = line_sub + line_tax

            subtotal += line_sub
            tax_total += line_tax
            grand_total += line_total

            parsed_items.append({
                'stock_item': stk,
                'hsn_code': row.get('hsn_code', getattr(stk, 'hsn_code', '') if stk else ''),
                'rate': rate,
                'quantity': qty,
                'main_unit': row.get('main_unit', getattr(stk, 'main_unit', '') if stk else ''),
                'base_unit': row.get('base_unit', getattr(stk, 'base_unit', '') if stk else ''),
                'conversion_count': conv,
                'tax_percent': tax_pct,
                'tax_amount': line_tax,
                'total_including_tax': line_total,
            })

        balance_to_pay = grand_total - amount_paid
        if balance_to_pay < Decimal('0.00'):
            balance_to_pay = Decimal('0.00')

        invoice = PurchaseInvoice.objects.create(
            auto_id=get_auto_id(PurchaseInvoice),
            creator=user,
            company=company,
            branch=branch,
            supplier=supplier,
            purchase_inv_number=purchase_inv_number,
            invoice_date=invoice_date,
            purchase_type=purchase_type,
            subtotal=subtotal,
            tax_total=tax_total,
            grand_total=grand_total,
            amount_paid=amount_paid,
            balance_to_pay=balance_to_pay,
            payment_mode=payment_mode,
            bank_name=data.get('bank_name', ''),
            cheque_number=data.get('cheque_number', ''),
            cheque_date=data.get('cheque_date') or None,
            remarks=data.get('remarks', '')
        )

        for p_item in parsed_items:
            PurchaseInvoiceItem.objects.create(
                auto_id=get_auto_id(PurchaseInvoiceItem),
                creator=user,
                purchase_invoice=invoice,
                **p_item
            )

        # Trigger Senior's 4-Way Auto System Sync!
        process_purchase_invoice_save(invoice, creator_user=user)

        return JsonResponse({
            'success': True,
            'message': f'Purchase Invoice #{purchase_inv_number} created and synced successfully',
            'purchase_invoice_id': str(invoice.id)
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_get_suppliers_payables(request):
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from master.models import Supplier
        from master.services import update_supplier_payables

        company = getattr(getattr(user, 'profile', None), 'company', None)
        suppliers = Supplier.objects.filter(company=company, is_deleted=False).order_by('name')

        data = []
        for s in suppliers:
            update_supplier_payables(s)
            data.append({
                'id': str(s.id),
                'name': s.name,
                'phone_no': s.phone_no,
                'gst_no': s.gst_no or '',
                'payables': float(s.payables),
                'credit_days': s.credit_days or 30,
            })

        return JsonResponse({'success': True, 'suppliers': data})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_create_supplier_payment(request):
    """POST: Record a payment to a supplier from the App side."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST method is allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from master.models import Supplier, SupplierPayment, PurchaseInvoice
        from master.services import update_supplier_payables
        from .models import Branch
        from decimal import Decimal

        data = json.loads(request.body)
        supplier_id = data.get('supplier_id')
        amount_paid_raw = data.get('amount_paid')
        payment_date = data.get('payment_date')
        payment_mode = data.get('payment_mode', 'CASH')

        if not supplier_id or not amount_paid_raw or not payment_date:
            return JsonResponse({'success': False, 'message': 'supplier_id, amount_paid, and payment_date are required'}, status=400)

        company = getattr(getattr(user, 'profile', None), 'company', None)
        branch = getattr(user, 'managed_branch', None)
        if not branch and company:
            branch = Branch.objects.filter(company=company, is_deleted=False).first()

        supplier = Supplier.objects.get(id=supplier_id, is_deleted=False)
        amt = Decimal(str(amount_paid_raw))

        SupplierPayment.objects.create(
            auto_id=get_auto_id(SupplierPayment),
            creator=user,
            supplier=supplier,
            company=company,
            branch=branch,
            amount_paid=amt,
            payment_date=payment_date,
            payment_mode=payment_mode,
            bank_name=data.get('bank_name', '') if payment_mode == 'CHEQUE' else '',
            cheque_number=data.get('cheque_number', '') if payment_mode == 'CHEQUE' else '',
            cheque_date=data.get('cheque_date') or None if payment_mode == 'CHEQUE' else None,
            remarks=data.get('remarks', '')
        )

        # Deduct payment from pending invoices
        pending_invoices = PurchaseInvoice.objects.filter(supplier=supplier, balance_to_pay__gt=0, is_deleted=False).order_by('invoice_date')
        remaining_payment = amt
        for inv in pending_invoices:
            if remaining_payment <= 0:
                break
            if inv.balance_to_pay <= remaining_payment:
                remaining_payment -= inv.balance_to_pay
                inv.amount_paid += inv.balance_to_pay
                inv.balance_to_pay = Decimal('0.00')
            else:
                inv.balance_to_pay -= remaining_payment
                inv.amount_paid += remaining_payment
                remaining_payment = Decimal('0.00')
            inv.save()

        update_supplier_payables(supplier)

        return JsonResponse({
            'success': True,
            'message': f'Payment of ₹{amt} recorded for Supplier {supplier.name}',
            'updated_payables': float(supplier.payables)
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_get_purchase_invoices(request):
    """GET: List purchase invoices for the app."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET method is allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from master.models import PurchaseInvoice
        company = getattr(getattr(user, 'profile', None), 'company', None)
        invoices = PurchaseInvoice.objects.filter(company=company, is_deleted=False).select_related('supplier', 'branch').order_by('-invoice_date', '-date_added')

        data = [{
            'id': str(inv.id),
            'purchase_inv_number': inv.purchase_inv_number,
            'invoice_date': str(inv.invoice_date),
            'supplier_id': str(inv.supplier.id) if inv.supplier else '',
            'supplier_name': inv.supplier.name if inv.supplier else '',
            'purchase_type': inv.purchase_type,
            'purchase_type_display': inv.get_purchase_type_display(),
            'grand_total': float(inv.grand_total),
            'amount_paid': float(inv.amount_paid),
            'balance_to_pay': float(inv.balance_to_pay),
            'payment_mode': inv.payment_mode,
            'items_count': inv.items.filter(is_deleted=False).count(),
        } for inv in invoices]

        return JsonResponse({'success': True, 'purchase_invoices': data})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


# ─────────────────────────────────────────────────────────────────────────────
# Tally Integration APIs
# ─────────────────────────────────────────────────────────────────────────────

def _resolve_tally_company(request, user=None):
    """
    Resolves company from request for Tally export APIs.
    No authorization token required, but `client_id` is required:
      - Supports query param: client_id (or company_id).
      - Matches by client_code (e.g. CL-001), auto_id (e.g. 1, 2, CL-1), UUID, or company_name.
      - Returns (company, error_response).
    """
    from client_management.models import Client

    client_id_param = request.GET.get('client_id', '').strip() or request.GET.get('company_id', '').strip()

    if not client_id_param:
        # Fallback to authenticated user's company if token provided
        if user and hasattr(user, 'profile') and user.profile.company:
            return user.profile.company, None
        return None, JsonResponse({'status': 'error', 'message': 'client_id is required'}, status=400)

    company = None

    # 1. Match by exact client_code
    company = Client.objects.filter(client_code__iexact=client_id_param, is_deleted=False).first()

    # 2. Match by CL- prefix or numeric auto_id
    if not company:
        numeric_str = client_id_param
        if client_id_param.upper().startswith('CL-'):
            numeric_str = client_id_param[3:]
        elif client_id_param.upper().startswith('CL'):
            numeric_str = client_id_param[2:]
        if numeric_str.isdigit():
            company = Client.objects.filter(auto_id=int(numeric_str), is_deleted=False).first()

    # 3. Match by UUID
    if not company:
        try:
            company = Client.objects.filter(id=client_id_param, is_deleted=False).first()
        except Exception:
            company = None

    # 4. Match by company name
    if not company:
        company = Client.objects.filter(company_name__iexact=client_id_param, is_deleted=False).first()
    if not company:
        company = Client.objects.filter(company_name__icontains=client_id_param, is_deleted=False).first()

    if not company:
        return None, JsonResponse({'status': 'error', 'message': f'Company not found with client_id: {client_id_param}'}, status=404)

    return company, None


@csrf_exempt
def api_tally_invoices(request):
    """
    Tally Invoice Export API
    ─────────────────────────
    Returns sales invoices in a Tally-compatible structured format.

    Query Params:
      - client_id   : (required) UUID or name of the Client/Company to scope data.
      - branch_id   : (optional) UUID of a specific branch.
      - from_date   : (optional) Start date  DD-MM-YYYY or YYYY-MM-DD. Defaults to 1st of current month.
      - to_date     : (optional) End date    DD-MM-YYYY or YYYY-MM-DD. Defaults to today.
      - invoice_type: (optional) 'cashinvoice' | 'creditinvoice'. Returns all if omitted.

    Auth: None (Open API — client_id is required).
    """
    if request.method != 'GET':
        return JsonResponse({'status': 'error', 'message': 'Only GET method is allowed'}, status=405)

    user = get_user_from_token(request)
    company, err = _resolve_tally_company(request, user)
    if err:
        return err

    try:
        from finance_management.models import Invoice, InvoiceItem
        from client_management.models import Client, Branch
        from django.db.models import Sum, Q

        from_date, to_date = _parse_dates(request)
        role = user.profile.role.name if (user and hasattr(user, 'profile') and user.profile.role) else None

        # ── Determine branch scope ────────────────────────────────────────
        branch_id_param = request.GET.get('branch_id', '').strip()
        branch_filter = {}
        if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
            branch_filter['branch'] = user.managed_branch
        elif branch_id_param:
            try:
                b_qs = Branch.objects.filter(id=branch_id_param, is_deleted=False)
                if company:
                    b_qs = b_qs.filter(company=company)
                branch_obj = b_qs.first()
                if branch_obj:
                    branch_filter['branch'] = branch_obj
            except Exception:
                pass
        elif company:
            branch_filter['branch__company'] = company

        # ── Build invoice queryset ────────────────────────────────────────
        qs = Invoice.objects.filter(
            is_deleted=False,
            date__gte=from_date,
            date__lte=to_date,
            **branch_filter
        ).select_related(
            'customer', 'customer__customer_type', 'vehicle', 'branch', 'branch__company', 'scheme'
        ).prefetch_related(
            'items', 'items__service', 'items__stock_item',
            'receipts'
        ).order_by('date', 'auto_id')

        invoice_type_param = request.GET.get('invoice_type', '').strip()
        if invoice_type_param in ('cashinvoice', 'creditinvoice'):
            qs = qs.filter(invoice_type=invoice_type_param)

        payment_mode_param = request.GET.get('payment_mode', '').strip()
        if payment_mode_param:
            qs = qs.filter(receipts__payment_mode=payment_mode_param, receipts__is_deleted=False).distinct()

        search_param = request.GET.get('search', '').strip()
        if search_param:
            qs = qs.filter(
                Q(invoice_number__icontains=search_param) |
                Q(customer__name__icontains=search_param) |
                Q(customer__phone__icontains=search_param) |
                Q(vehicle__vehicle_number__icontains=search_param)
            )

        # ── Build response rows ───────────────────────────────────────────
        invoices_data = []
        for inv in qs:
            taxable = max(0.0, float(inv.subtotal or 0) - float(inv.discount or 0))
            tax_amt = float(inv.tax_amount or 0)
            cgst_amt = round(tax_amt / 2.0, 2)
            sgst_amt = round(tax_amt - cgst_amt, 2)
            igst_amt = 0.0
            balance_amt = max(0.0, round(float(inv.total or 0) - float(inv.amount_collected or 0), 2))
            round_off = round(float(inv.total or 0) - (taxable + tax_amt), 2)

            # Line items
            items = []
            for item in [it for it in inv.items.all() if not it.is_deleted]:
                stock = item.stock_item
                item_qty = float(item.qty or 1)
                item_rate = float(item.rate or 0)
                item_disc = float(item.discount or 0)
                item_taxable = float(item.net_taxable_amount or max(0.0, (item_qty * item_rate) - item_disc))
                if stock:
                    item_cgst = float(stock.cgst_percent or 0)
                    item_sgst = float(stock.sgst_percent or 0)
                    item_igst = float(stock.igst_percent or 0)
                else:
                    item_cgst = 9.0
                    item_sgst = 9.0
                    item_igst = 0.0
                item_tax_rate = round(item_cgst + item_sgst + item_igst, 2)
                item_tax_amt = round(item_taxable * item_tax_rate / 100.0, 2) if item_tax_rate > 0 else 0.0
                item_cgst_amt = round(item_taxable * item_cgst / 100.0, 2) if item_cgst > 0 else 0.0
                item_sgst_amt = round(item_taxable * item_sgst / 100.0, 2) if item_sgst > 0 else 0.0
                item_igst_amt = round(item_taxable * item_igst / 100.0, 2) if item_igst > 0 else 0.0

                hsn_code = ''
                if stock and stock.hsn_code:
                    hsn_code = stock.hsn_code
                elif item.service and hasattr(item.service, 'sac_code') and item.service.sac_code:
                    hsn_code = item.service.sac_code

                items.append({
                    'service_name': item.service_name,
                    'hsn_sac_code': hsn_code,
                    'qty': item_qty,
                    'rate': item_rate,
                    'discount': item_disc,
                    'net_taxable_amount': item_taxable,
                    'is_stock_item': bool(stock),
                    'stock_item_name': stock.item_name if stock else '',
                    'stock_brand': stock.brand if stock and stock.brand else '',
                    'stock_barcode': stock.barcode if stock and stock.barcode else '',
                    'stock_unit': stock.unit if stock and stock.unit else 'Piece',
                    'cgst_percent': item_cgst,
                    'cgst_amount': item_cgst_amt,
                    'sgst_percent': item_sgst,
                    'sgst_amount': item_sgst_amt,
                    'igst_percent': item_igst,
                    'igst_amount': item_igst_amt,
                    'total_tax_percent': item_tax_rate,
                    'total_tax_amount': item_tax_amt,
                    'total_amount': round(item_taxable + item_tax_amt, 2),
                })

            # Receipts / Payments breakdown
            receipts = []
            for r in [rc for rc in inv.receipts.all() if not rc.is_deleted]:
                receipts.append({
                    'receipt_id': str(r.id),
                    'receipt_no': r.receipt_number,
                    'payment_mode': r.payment_mode,
                    'payment_mode_display': r.get_payment_mode_display(),
                    'amount': float(r.amount),
                    'date': r.created_at.strftime('%d-%m-%Y'),
                    'transaction_id': '',
                    'cheque_number': r.cheque_no or '',
                    'bank_name': r.bank_name or '',
                })

            # Ledger mapping for Tally
            party_ledger_name = inv.customer.name if inv.customer else 'Cash Customer'
            voucher_type = 'Sales'

            inv_company = inv.branch.company if (inv.branch and inv.branch.company) else company
            payment_modes = list({r['payment_mode'] for r in receipts})

            invoices_data.append({
                'invoice_id': str(inv.id),
                'invoice_no': inv.invoice_number,
                'date': inv.date.strftime('%d-%m-%Y'),
                'voucher_type': voucher_type,
                'invoice_type': inv.invoice_type,
                'invoice_type_display': inv.get_invoice_type_display(),

                # ── Company / Branch ─────────────────────────────────
                'company_id': str(inv_company.id) if inv_company else '',
                'client_code': inv_company.display_client_id if inv_company else '',
                'company_name': inv_company.company_name if inv_company else '',
                'branch_id': str(inv.branch.id) if inv.branch else '',
                'branch_name': inv.branch.name if inv.branch else '',

                # ── Party Details (Sundry Debtors / Cash) ─────────────
                'party_ledger_name': party_ledger_name,
                'party_type': 'Sundry Debtors' if inv.customer else 'Cash-in-Hand',
                'customer_id': str(inv.customer.id) if inv.customer else '',
                'customer_name': inv.customer.name if inv.customer else 'Cash Customer',
                'customer_phone': inv.customer.phone if (inv.customer and inv.customer.phone) else '',
                'customer_address': inv.customer.address if (inv.customer and inv.customer.address) else '',
                'customer_type': inv.customer.customer_type.name if (inv.customer and inv.customer.customer_type) else '',

                # ── Vehicle Details ──────────────────────────────────
                'vehicle_number': inv.vehicle.vehicle_number if inv.vehicle else '',

                # ── Financial Totals ─────────────────────────────────
                'subtotal': float(inv.subtotal),
                'discount': float(inv.discount),
                'taxable_amount': taxable,
                'cgst_amount': cgst_amt,
                'sgst_amount': sgst_amt,
                'igst_amount': igst_amt,
                'total_tax': tax_amt,
                'round_off': round_off,
                'grand_total': float(inv.total),
                'amount_collected': float(inv.amount_collected),
                'balance_due': balance_amt,

                # ── Payment / Receipt info ───────────────────────────
                'payment_mode': ', '.join(payment_modes) if payment_modes else '',
                'receipts': receipts,

                # ── Remarks ──────────────────────────────────────────
                'remarks': inv.remarks or '',

                # ── Line Items ───────────────────────────────────────
                'items': items,
            })

        totals = qs.aggregate(
            total_subtotal=Sum('subtotal'),
            total_discount=Sum('discount'),
            total_tax=Sum('tax_amount'),
            total_grand=Sum('total'),
            total_collected=Sum('amount_collected'),
        )

        return JsonResponse({
            'status': 'success',
            'client_id': company.display_client_id if company else 'all',
            'client_code': company.display_client_id if company else '',
            'company_id': str(company.id) if company else 'all',
            'company_name': company.company_name if company else 'All Companies',
            'from_date': from_date.strftime('%d-%m-%Y'),
            'to_date': to_date.strftime('%d-%m-%Y'),
            'count': len(invoices_data),
            'totals': {
                'subtotal': float(totals['total_subtotal'] or 0),
                'discount': float(totals['total_discount'] or 0),
                'tax_amount': float(totals['total_tax'] or 0),
                'grand_total': float(totals['total_grand'] or 0),
                'amount_collected': float(totals['total_collected'] or 0),
                'balance_due': round(
                    float(totals['total_grand'] or 0) - float(totals['total_collected'] or 0), 2
                ),
            },
            'invoices': invoices_data,
        })

    except Exception as e:
        import traceback
        return JsonResponse({'status': 'error', 'message': str(e), 'trace': traceback.format_exc()}, status=500)


@csrf_exempt
def api_tally_receipts(request):
    """
    Tally Receipt Export API
    ─────────────────────────
    Returns payment receipts in a Tally-compatible structured format.

    Query Params:
      - client_id   : (required) UUID or name of the Client/Company to scope data.
      - branch_id   : (optional) UUID of a specific branch.
      - from_date   : (optional) Start date  DD-MM-YYYY or YYYY-MM-DD. Defaults to 1st of current month.
      - to_date     : (optional) End date    DD-MM-YYYY or YYYY-MM-DD. Defaults to today.
      - payment_mode: (optional) 'cash' | 'card' | 'digital_payments'. Returns all if omitted.

    Auth: None (Open API — client_id is required).
    """
    if request.method != 'GET':
        return JsonResponse({'status': 'error', 'message': 'Only GET method is allowed'}, status=405)

    user = get_user_from_token(request)
    company, err = _resolve_tally_company(request, user)
    if err:
        return err

    try:
        from finance_management.models import Receipt
        from client_management.models import Client, Branch
        from django.db.models import Sum, Q

        from_date, to_date = _parse_dates(request)
        role = user.profile.role.name if (user and hasattr(user, 'profile') and user.profile.role) else None

        # ── Determine branch scope ────────────────────────────────────────
        branch_id_param = request.GET.get('branch_id', '').strip()
        receipt_scope = {}
        if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
            receipt_scope['invoice__branch'] = user.managed_branch
        elif branch_id_param:
            try:
                b_qs = Branch.objects.filter(id=branch_id_param, is_deleted=False)
                if company:
                    b_qs = b_qs.filter(company=company)
                branch_obj = b_qs.first()
                if branch_obj:
                    receipt_scope['invoice__branch'] = branch_obj
            except (Branch.DoesNotExist, Exception):
                pass
        elif company:
            receipt_scope['invoice__branch__company'] = company

        # ── Build receipt queryset ────────────────────────────────────────
        qs = Receipt.objects.filter(
            created_at__date__gte=from_date,
            created_at__date__lte=to_date,
            **receipt_scope
        ).select_related(
            'invoice', 'invoice__customer', 'invoice__vehicle',
            'invoice__branch', 'invoice__branch__company'
        ).order_by('created_at', 'auto_id')

        payment_mode_param = request.GET.get('payment_mode', '').strip()
        if payment_mode_param:
            qs = qs.filter(payment_mode=payment_mode_param)

        search_param = request.GET.get('search', '').strip()
        if search_param:
            qs = qs.filter(
                Q(receipt_number__icontains=search_param) |
                Q(invoice__invoice_number__icontains=search_param) |
                Q(invoice__customer__name__icontains=search_param) |
                Q(invoice__customer__phone__icontains=search_param) |
                Q(invoice__vehicle__vehicle_number__icontains=search_param) |
                Q(cheque_no__icontains=search_param)
            )

        PAYMENT_LABELS = dict(Receipt.PAYMENT_CHOICES)

        receipts_data = []
        for r in qs:
            inv = r.invoice
            cust = inv.customer if inv else None
            rec_company = inv.branch.company if (inv and inv.branch and inv.branch.company) else company

            # Ledger names for Tally receipt voucher:
            # Debit: Cash-in-Hand or Bank Account
            # Credit: Party Ledger (Sundry Debtors)
            if r.payment_mode == 'cash':
                debit_ledger = 'Cash'
                debit_group = 'Cash-in-Hand'
            elif r.payment_mode == 'card':
                debit_ledger = 'Bank / Card Account'
                debit_group = 'Bank Accounts'
            elif r.payment_mode == 'digital_payments':
                debit_ledger = 'UPI / Digital Account'
                debit_group = 'Bank Accounts'
            else:
                debit_ledger = 'Bank Account'
                debit_group = 'Bank Accounts'

            credit_ledger = cust.name if cust else 'Cash Customer'

            inv_balance = max(0.0, round(float(inv.total or 0) - float(inv.amount_collected or 0), 2)) if inv else 0.0

            receipts_data.append({
                'receipt_id': str(r.id),
                'receipt_no': r.receipt_number,
                'date': r.created_at.strftime('%d-%m-%Y'),
                'voucher_type': 'Receipt',
                'amount': float(r.amount),
                'payment_mode': r.payment_mode,
                'payment_mode_display': PAYMENT_LABELS.get(r.payment_mode, r.payment_mode.title()),

                # ── Company / Branch ─────────────────────────────────
                'company_id': str(rec_company.id) if rec_company else '',
                'client_code': rec_company.display_client_id if rec_company else '',
                'company_name': rec_company.company_name if rec_company else '',
                'branch_id': str(inv.branch.id) if (inv and inv.branch) else '',
                'branch_name': inv.branch.name if (inv and inv.branch) else '',

                # ── Against Invoice Details ──────────────────────────
                'against_invoice_id': str(inv.id) if inv else '',
                'against_invoice_no': inv.invoice_number if inv else '',
                'invoice_date': inv.date.strftime('%d-%m-%Y') if inv else '',
                'invoice_grand_total': float(inv.total) if inv else 0.0,
                'invoice_balance_remaining': inv_balance,

                # ── Tally Ledger Mappings ─────────────────────────────
                'debit_ledger': debit_ledger,
                'debit_group': debit_group,
                'credit_ledger': credit_ledger,
                'credit_group': 'Sundry Debtors' if cust else 'Cash-in-Hand',

                # ── Customer / Party Details ─────────────────────────
                'customer_id': str(cust.id) if cust else '',
                'customer_name': cust.name if cust else 'Cash Customer',
                'customer_phone': cust.phone if (cust and cust.phone) else '',

                # ── Vehicle Details ──────────────────────────────────
                'vehicle_number': inv.vehicle.vehicle_number if (inv and inv.vehicle) else '',

                # ── Cheque / Bank Details (for Tally bank entry) ─────
                'transaction_id': '',
                'cheque_number': r.cheque_no or '',
                'bank_name': r.bank_name or '',
                'notes': r.remarks or '',
            })

        # Summary grouped by payment_mode
        mode_totals = qs.values('payment_mode').annotate(total=Sum('amount'))
        summary = []
        existing_modes = set()
        for item in mode_totals:
            mode = item['payment_mode']
            existing_modes.add(mode)
            summary.append({
                'payment_mode': mode,
                'payment_mode_display': PAYMENT_LABELS.get(mode, mode.title()),
                'total': float(item['total'] or 0),
            })
        for mode, label in Receipt.PAYMENT_CHOICES:
            if mode not in existing_modes:
                summary.append({'payment_mode': mode, 'payment_mode_display': label, 'total': 0.0})

        total_amount = qs.aggregate(t=Sum('amount'))['t'] or 0

        return JsonResponse({
            'status': 'success',
            'client_id': company.display_client_id if company else 'all',
            'client_code': company.display_client_id if company else '',
            'company_id': str(company.id) if company else 'all',
            'company_name': company.company_name if company else 'All Companies',
            'from_date': from_date.strftime('%d-%m-%Y'),
            'to_date': to_date.strftime('%d-%m-%Y'),
            'count': len(receipts_data),
            'total_amount': float(total_amount),
            'summary': summary,
            'receipts': receipts_data,
        })

    except Exception as e:
        import traceback
        return JsonResponse({'status': 'error', 'message': str(e), 'trace': traceback.format_exc()}, status=500)


@csrf_exempt
def api_tally_customers(request):
    """
    Tally Customer Export API
    ──────────────────────────
    Returns customer master records in a Tally-compatible format (Sundry Debtors).

    Query Params:
      - client_id   : (required) UUID or name of Client/Company.
      - branch_id   : (optional) UUID of specific Branch.
      - from_date   : (optional) Start date DD-MM-YYYY or YYYY-MM-DD.
      - to_date     : (optional) End date DD-MM-YYYY or YYYY-MM-DD.
      - search      : (optional) Text search by name, phone, or whatsapp_number.

    Auth: None (Open API — client_id is required).
    """
    if request.method != 'GET':
        return JsonResponse({'status': 'error', 'message': 'Only GET method is allowed'}, status=405)

    user = get_user_from_token(request)
    company, err = _resolve_tally_company(request, user)
    if err:
        return err

    try:
        from client_management.models import Customer, Client, Branch
        from django.db.models import Q

        role = user.profile.role.name if (user and hasattr(user, 'profile') and user.profile.role) else None

        # ── Determine branch scope ────────────────────────────────────────
        branch_id_param = request.GET.get('branch_id', '').strip()
        cust_filter = {}
        if company:
            cust_filter['company'] = company

        if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
            cust_filter['branch'] = user.managed_branch
        elif branch_id_param:
            try:
                b_qs = Branch.objects.filter(id=branch_id_param, is_deleted=False)
                if company:
                    b_qs = b_qs.filter(company=company)
                branch_obj = b_qs.first()
                if branch_obj:
                    cust_filter['branch'] = branch_obj
            except (Branch.DoesNotExist, Exception):
                pass

        # ── Filter customer queryset ──────────────────────────────────────
        qs = Customer.objects.filter(
            is_deleted=False,
            **cust_filter
        ).select_related(
            'company', 'branch', 'customer_type'
        ).prefetch_related(
            'vehicles', 'vehicles__vehicle_type_model', 'vehicles__vehicle_type'
        ).order_by('name')

        from_date_str = request.GET.get('from_date', '').strip()
        to_date_str = request.GET.get('to_date', '').strip()
        if from_date_str or to_date_str:
            from_date, to_date = _parse_dates(request)
            qs = qs.filter(date_added__date__gte=from_date, date_added__date__lte=to_date)

        customer_type_param = request.GET.get('customer_type_id', '').strip()
        if customer_type_param:
            qs = qs.filter(customer_type_id=customer_type_param)

        search_param = request.GET.get('search', '').strip()
        if search_param:
            qs = qs.filter(
                Q(name__icontains=search_param) |
                Q(phone__icontains=search_param) |
                Q(whatsapp_number__icontains=search_param)
            )

        customers_data = []
        for cust in qs:
            vehicles = [
                {
                    'vehicle_id': str(v.id),
                    'vehicle_number': v.vehicle_number,
                    'model': v.vehicle_type_model.name if v.vehicle_type_model else '',
                    'type': v.vehicle_type.name if v.vehicle_type else '',
                }
                for v in [veh for veh in cust.vehicles.all() if not veh.is_deleted]
            ]

            cust_company = cust.company if cust.company else company

            customers_data.append({
                'customer_id': str(cust.id),
                'customer_name': cust.name,
                'phone': cust.phone or '',
                'whatsapp_number': cust.whatsapp_number or cust.phone or '',
                'email': cust.email or '',
                'address': cust.address or '',
                'pincode': cust.pincode or '',
                'customer_type': cust.customer_type.name if cust.customer_type else '',
                'company_id': str(cust_company.id) if cust_company else '',
                'client_code': cust_company.display_client_id if cust_company else '',
                'company_name': cust_company.company_name if cust_company else '',
                'branch_id': str(cust.branch.id) if cust.branch else '',
                'branch_name': cust.branch.name if cust.branch else '',
                'created_at': cust.date_added.strftime('%d-%m-%Y') if cust.date_added else '',
                'vehicles_count': len(vehicles),
                'vehicles': vehicles,
            })

        return JsonResponse({
            'status': 'success',
            'client_id': company.display_client_id if company else 'all',
            'client_code': company.display_client_id if company else '',
            'company_id': str(company.id) if company else 'all',
            'company_name': company.company_name if company else 'All Companies',
            'count': len(customers_data),
            'customers': customers_data,
        })

    except Exception as e:
        import traceback
        return JsonResponse({'status': 'error', 'message': str(e), 'trace': traceback.format_exc()}, status=500)


@csrf_exempt
def api_tally_stockitems(request):
    """
    Tally Stock Items Export API
    ─────────────────────────────
    Returns stock item master dataset in a Tally-compatible format.

    Query Params:
      - client_id   : (required) UUID or name of Client/Company.
      - group_id    : (optional) UUID of StockGroup.
      - search      : (optional) Text search by item_name, brand, barcode, or hsn_code.

    Auth: None (Open API — client_id is required).
    """
    if request.method != 'GET':
        return JsonResponse({'status': 'error', 'message': 'Only GET method is allowed'}, status=405)

    user = get_user_from_token(request)
    company, err = _resolve_tally_company(request, user)
    if err:
        return err

    try:
        from client_management.models import Stock, Client
        from django.db.models import Q

        # ── Build stock items queryset ───────────────────────────────────
        qs = Stock.objects.filter(is_deleted=False)
        if company:
            qs = qs.filter(Q(company=company) | Q(company__isnull=True))

        qs = qs.select_related(
            'company', 'group', 'sub_group', 'expense_head'
        ).order_by('item_name')

        group_id_param = request.GET.get('group_id', '').strip()
        if group_id_param:
            qs = qs.filter(group_id=group_id_param)

        sub_group_id_param = request.GET.get('sub_group_id', '').strip()
        if sub_group_id_param:
            qs = qs.filter(sub_group_id=sub_group_id_param)

        is_trading_param = request.GET.get('is_trading', '').strip().lower()
        if is_trading_param in ('true', '1', 'yes'):
            qs = qs.filter(is_trading=True)
        elif is_trading_param in ('false', '0', 'no'):
            qs = qs.filter(is_trading=False)

        is_operational_param = request.GET.get('is_operational', '').strip().lower()
        if is_operational_param in ('true', '1', 'yes'):
            qs = qs.filter(is_operational=True)
        elif is_operational_param in ('false', '0', 'no'):
            qs = qs.filter(is_operational=False)

        search_param = request.GET.get('search', '').strip()
        if search_param:
            qs = qs.filter(
                Q(item_name__icontains=search_param) |
                Q(brand__icontains=search_param) |
                Q(barcode__icontains=search_param) |
                Q(hsn_code__icontains=search_param)
            )

        stock_items_data = []
        for stock in qs:
            cgst = float(stock.cgst_percent or 0)
            sgst = float(stock.sgst_percent or 0)
            igst = float(stock.igst_percent or 0)
            stock_company = stock.company if stock.company else company

            stock_items_data.append({
                'stock_item_id': str(stock.id),
                'item_name': stock.item_name,
                'stock_group_name': stock.group.name if stock.group else 'Primary',
                'sub_group_name': stock.sub_group.name if stock.sub_group else '',
                'brand': stock.brand or '',
                'hsn_code': stock.hsn_code or '',
                'barcode': stock.barcode or '',
                'unit': stock.unit or 'Piece',
                'unit_display': stock.get_unit_display() if hasattr(stock, 'get_unit_display') else (stock.unit or 'Piece'),
                'is_trading': bool(stock.is_trading),
                'is_operational': bool(stock.is_operational),
                'cgst_percent': cgst,
                'sgst_percent': sgst,
                'igst_percent': igst,
                'tax_rate': round(cgst + sgst + igst, 2),
                'quantity': float(stock.quantity or 0),
                'critical_level': float(stock.critical_level or 0),
                'expense_head_name': stock.expense_head.name if stock.expense_head else '',
                'company_id': str(stock_company.id) if stock_company else '',
                'client_code': stock_company.display_client_id if stock_company else '',
                'company_name': stock_company.company_name if stock_company else '',
            })

        return JsonResponse({
            'status': 'success',
            'client_id': company.display_client_id if company else 'all',
            'client_code': company.display_client_id if company else '',
            'company_id': str(company.id) if company else 'all',
            'company_name': company.company_name if company else 'All Companies',
            'count': len(stock_items_data),
            'stock_items': stock_items_data,
        })

    except Exception as e:
        import traceback
        return JsonResponse({'status': 'error', 'message': str(e), 'trace': traceback.format_exc()}, status=500)


@csrf_exempt
def api_tally_expenses(request):
    """
    Tally Expenses Export API
    ──────────────────────────
    Returns expense entries in a Tally-compatible format (Payment/Expense Vouchers).

    Query Params:
      - client_id       : (required) UUID or name of Client/Company.
      - branch_id       : (optional) UUID of specific Branch.
      - from_date       : (optional) Start date DD-MM-YYYY or YYYY-MM-DD. Defaults to 1st of month.
      - to_date         : (optional) End date DD-MM-YYYY or YYYY-MM-DD. Defaults to today.
      - expense_head_id : (optional) UUID/ID of ExpenseHead.
      - search          : (optional) Text search by expense name, supplier, or remarks.

    Auth: None (Open API — client_id is required).
    """
    if request.method != 'GET':
        return JsonResponse({'status': 'error', 'message': 'Only GET method is allowed'}, status=405)

    user = get_user_from_token(request)
    company, err = _resolve_tally_company(request, user)
    if err:
        return err

    try:
        from master.models import ExpenseEntry
        from client_management.models import Client, Branch
        from django.db.models import Sum, Q

        from_date, to_date = _parse_dates(request)
        role = user.profile.role.name if (user and hasattr(user, 'profile') and user.profile.role) else None

        # ── Determine branch scope ────────────────────────────────────────
        branch_id_param = request.GET.get('branch_id', '').strip()
        exp_scope = {}
        if company:
            exp_scope['company'] = company

        if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch') and user.managed_branch:
            exp_scope['branch'] = user.managed_branch
        elif branch_id_param:
            try:
                b_qs = Branch.objects.filter(id=branch_id_param, is_deleted=False)
                if company:
                    b_qs = b_qs.filter(company=company)
                branch_obj = b_qs.first()
                if branch_obj:
                    exp_scope['branch'] = branch_obj
            except (Branch.DoesNotExist, Exception):
                pass

        # ── Build expense entries queryset ───────────────────────────────
        qs = ExpenseEntry.objects.filter(
            is_deleted=False,
            expense_date__gte=from_date,
            expense_date__lte=to_date,
            **exp_scope
        ).select_related(
            'expense', 'expense__expense_head', 'branch', 'supplier', 'stock_item', 'company'
        ).order_by('expense_date', 'auto_id')

        expense_head_param = request.GET.get('expense_head_id', '').strip()
        if expense_head_param:
            qs = qs.filter(expense__expense_head_id=expense_head_param)

        item_cat_param = request.GET.get('item_category', '').strip()
        if item_cat_param:
            qs = qs.filter(item_category__iexact=item_cat_param)

        search_param = request.GET.get('search', '').strip()
        if search_param:
            qs = qs.filter(
                Q(expense__name__icontains=search_param) |
                Q(supplier__name__icontains=search_param) |
                Q(remarks__icontains=search_param)
            )

        expenses_data = []
        for entry in qs:
            amount = float(entry.amount or 0)
            paid_amount = float(entry.paid_amount or 0)
            balance_payable = round(amount - paid_amount, 2)
            payment_status = 'paid' if balance_payable <= 0 else ('partial' if paid_amount > 0 else 'unpaid')

            exp_head = entry.expense.expense_head if (entry.expense and entry.expense.expense_head) else None
            exp_head_name = exp_head.name if exp_head else (entry.expense.name if entry.expense else 'General Expense')

            # Tally group: Direct Expenses or Indirect Expenses
            if entry.item_category == 'purchase':
                tally_group = 'Purchase Accounts'
            elif exp_head and getattr(exp_head, 'head_type', '') == 'direct':
                tally_group = 'Direct Expenses'
            else:
                tally_group = 'Indirect Expenses'

            exp_company = entry.company if entry.company else company

            expenses_data.append({
                'expense_entry_id': str(entry.id),
                'date': entry.expense_date.strftime('%d-%m-%Y'),
                'voucher_type': 'Payment' if paid_amount > 0 else 'Journal',
                'expense_name': entry.expense.name if entry.expense else '',
                'expense_head_name': exp_head_name,
                'tally_group': tally_group,
                'amount': amount,
                'paid_amount': paid_amount,
                'balance_payable': balance_payable,
                'supplier_name': entry.supplier.name if entry.supplier else '',
                'supplier_gst': entry.supplier.gst_no if (entry.supplier and entry.supplier.gst_no) else '',
                'payment_status': payment_status,
                'item_category': entry.item_category or '',
                'stock_item_name': entry.stock_item.item_name if entry.stock_item else '',
                'remarks': entry.remarks or '',
                'company_id': str(exp_company.id) if exp_company else '',
                'client_code': exp_company.display_client_id if exp_company else '',
                'company_name': exp_company.company_name if exp_company else '',
                'branch_id': str(entry.branch.id) if entry.branch else '',
                'branch_name': entry.branch.name if entry.branch else '',
            })

        totals = qs.aggregate(
            tot_amount=Sum('amount'),
            tot_paid=Sum('paid_amount')
        )
        total_amount = float(totals['tot_amount'] or 0)
        total_paid = float(totals['tot_paid'] or 0)

        return JsonResponse({
            'status': 'success',
            'client_id': company.display_client_id if company else 'all',
            'client_code': company.display_client_id if company else '',
            'company_id': str(company.id) if company else 'all',
            'company_name': company.company_name if company else 'All Companies',
            'from_date': from_date.strftime('%d-%m-%Y'),
            'to_date': to_date.strftime('%d-%m-%Y'),
            'count': len(expenses_data),
            'totals': {
                'total_amount': total_amount,
                'total_paid_amount': total_paid,
                'balance_payable': round(total_amount - total_paid, 2),
            },
            'expenses': expenses_data,
        })

    except Exception as e:
        import traceback
        return JsonResponse({'status': 'error', 'message': str(e), 'trace': traceback.format_exc()}, status=500)



# ─────────────────────────────────────────────────────────────────────────────
# Leads Management API
# ─────────────────────────────────────────────────────────────────────────────

def _parse_optional_date(value):
    if not value:
        return None
    from datetime import date
    try:
        return date.fromisoformat(str(value).strip())
    except (TypeError, ValueError):
        return None


def _lead_to_dict(lead):
    """Serialise a Lead instance to a dict for API responses."""
    return {
        'id': str(lead.id),
        'customer_name': lead.customer_name,
        'phone_number': lead.phone_number,
        'whatsapp_number': lead.whatsapp_number or '',
        'lead_generation_mode': lead.lead_generation_mode or '',
        'reference': lead.reference or '',
        'expected_value': float(lead.expected_value or 0),
        'status': lead.status,
        'success_chance': float(lead.success_chance) if lead.success_chance is not None else None,
        'lost_reason': lead.lost_reason or '',
        'next_follow_up_date': lead.next_follow_up_date.strftime('%Y-%m-%d') if lead.next_follow_up_date else '',
        'service_id': str(lead.service_id) if lead.service_id else '',
        'service_name': lead.service.name if lead.service else (lead.service_name or ''),
        'staff_id': str(lead.staff_id) if lead.staff_id else '',
        'staff_name': lead.staff.name if lead.staff else (lead.staff_name or ''),
        'quotation_count': lead.quotations.filter(is_deleted=False).count(),
        'follow_ups': [{
            'id': str(item.id),
            'remarks': item.remarks,
            'next_follow_up_date': item.next_follow_up_date.strftime('%Y-%m-%d') if item.next_follow_up_date else '',
            'status': item.status,
            'success_chance': float(item.success_chance) if item.success_chance is not None else None,
            'lost_reason': item.lost_reason or '',
            'date_added': item.date_added.strftime('%Y-%m-%d %H:%M') if item.date_added else '',
        } for item in lead.follow_ups.filter(is_deleted=False)],
        # Vehicle structured fields
        'vehicle_number': lead.vehicle_number or '',
        'vehicle_type_id': str(lead.vehicle_type_id) if lead.vehicle_type_id else '',
        'vehicle_type_name': lead.vehicle_type.name if lead.vehicle_type else '',
        'vehicle_type_model_id': str(lead.vehicle_type_model_id) if lead.vehicle_type_model_id else '',
        'vehicle_type_model_name': lead.vehicle_type_model.name if lead.vehicle_type_model else '',
        'vehicle_make_id': str(lead.vehicle_make_id) if lead.vehicle_make_id else '',
        'vehicle_make_name': lead.vehicle_make.name if lead.vehicle_make else '',
        'vehicle_brand_model_id': str(lead.vehicle_brand_model_id) if lead.vehicle_brand_model_id else '',
        'vehicle_brand_model_name': lead.vehicle_brand_model.name if lead.vehicle_brand_model else '',
        'vehicle_color_id': str(lead.vehicle_color_id) if lead.vehicle_color_id else '',
        'vehicle_color_name': lead.vehicle_color.name if lead.vehicle_color else '',
        'wheel_type': lead.wheel_type or 'normal_wheel',
        'vehicle_display': lead.vehicle_display,
        'vehicle_details': lead.vehicle_display,
        # Date
        'renewal_date': lead.renewal_date.strftime('%Y-%m-%d') if lead.renewal_date else None,
        'renewal_date_display': lead.renewal_date.strftime('%d-%m-%Y') if lead.renewal_date else '',
        'date_added': lead.date_added.strftime('%d-%m-%Y') if lead.date_added else '',
    }


def _resolve_lead_user(user):
    """Returns (company, branch) for the given API user."""
    from .models import Staff, Branch
    try:
        staff = Staff.objects.select_related('company', 'branch').filter(user=user, is_deleted=False).first()
        if staff:
            return staff.company, staff.branch
    except Exception:
        pass

    try:
        branch_obj = Branch.objects.filter(branch_admin=user, is_deleted=False).first()
        if branch_obj:
            return branch_obj.company, branch_obj
    except Exception:
        pass

    if hasattr(user, 'profile') and user.profile and user.profile.company:
        company = user.profile.company
        branch = Branch.objects.filter(company=company, is_deleted=False).first()
        return company, branch

    return None, None


@csrf_exempt
def api_leads_list(request):
    """GET: List all leads for the authenticated company/branch."""
    try:
        token_str = (request.headers.get('Authorization') or '').replace('Bearer ', '').strip()
        token_obj = APIToken.objects.select_related('user').get(token=token_str)
        user = token_obj.user

        from .models import Lead
        company, branch = _resolve_lead_user(user)
        if company is None:
            return JsonResponse({'status': 'error', 'message': 'Company not found.'}, status=400)

        search = request.GET.get('search', '').strip()
        qs = Lead.objects.select_related(
            'vehicle_type', 'vehicle_type_model', 'vehicle_make',
            'vehicle_brand_model', 'vehicle_color', 'service', 'staff'
        ).filter(company=company, is_deleted=False)
        role_name = getattr(getattr(getattr(user, 'profile', None), 'role', None), 'name', '')
        if role_name == 'BRANCH_ADMIN' or getattr(getattr(user, 'staff_profile', None), 'branch_id', None):
            if branch:
                qs = qs.filter(branch=branch)

        status = request.GET.get('status', '').strip()
        if status in dict(Lead.STATUS_CHOICES):
            qs = qs.filter(status=status)

        if search:
            qs = qs.filter(
                Q(customer_name__icontains=search) |
                Q(phone_number__icontains=search) |
                Q(vehicle_number__icontains=search) |
                Q(vehicle_make__name__icontains=search) |
                Q(vehicle_brand_model__name__icontains=search)
            )

        return JsonResponse({'status': 'success', 'leads': [_lead_to_dict(l) for l in qs]})

    except APIToken.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized.'}, status=401)
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# ─────────────────────────────────────────────────────────────────────────────
# Vehicle Make Master API (App-side CRUD)
# ─────────────────────────────────────────────────────────────────────────────

@csrf_exempt
def api_vehicle_makes(request):
    """GET: list all vehicle makes. POST: create a new vehicle make. DELETE: soft-delete."""
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from master.models import VehicleMake
    from core.functions import get_auto_id

    if request.method == 'GET':
        try:
            makes = VehicleMake.objects.filter(is_active=True, is_deleted=False).select_related('creator').order_by('name')
            data = [
                {
                    'id': str(m.id),
                    'name': m.name,
                    'is_superadmin': bool(m.creator is None or m.creator.is_superuser),
                    'can_delete': bool(user.is_superuser or not (m.creator is None or m.creator.is_superuser)),
                }
                for m in makes
            ]
            return JsonResponse({'success': True, 'vehicle_makes': data})
        except Exception as e:
            return JsonResponse({'success': False, 'message': str(e)}, status=500)

    elif request.method == 'POST':
        try:
            body = json.loads(request.body)
            name = (body.get('name') or '').strip()
            if not name:
                return JsonResponse({'success': False, 'message': 'Name is required'}, status=400)
            if VehicleMake.objects.filter(name__iexact=name, is_deleted=False).exists():
                return JsonResponse({'success': False, 'message': 'Vehicle make already exists'}, status=400)
            make = VehicleMake(
                name=name,
                auto_id=get_auto_id(VehicleMake),
                creator=user,
                is_active=True,
            )
            make.save()
            return JsonResponse({'success': True, 'message': 'Vehicle make created', 'id': str(make.id), 'name': make.name})
        except Exception as e:
            return JsonResponse({'success': False, 'message': str(e)}, status=500)

    elif request.method == 'DELETE':
        try:
            body = json.loads(request.body)
            make_id = body.get('id')
            make = VehicleMake.objects.get(id=make_id, is_deleted=False)
            if not user.is_superuser and (make.creator is None or make.creator.is_superuser):
                return JsonResponse({'success': False, 'message': 'Superadmin vehicle makes cannot be deleted'}, status=403)
            make.is_deleted = True
            make.is_active = False
            make.save()
            return JsonResponse({'success': True, 'message': 'Vehicle make deleted'})
        except VehicleMake.DoesNotExist:
            return JsonResponse({'success': False, 'message': 'Not found'}, status=404)
        except Exception as e:
            return JsonResponse({'success': False, 'message': str(e)}, status=500)

    return JsonResponse({'success': False, 'message': 'Method not allowed'}, status=405)


# ─────────────────────────────────────────────────────────────────────────────
# Vehicle Brand Model Master API (App-side CRUD)
# ─────────────────────────────────────────────────────────────────────────────

@csrf_exempt
def api_vehicle_brand_models(request):
    """GET: list vehicle brand models (with make & type info).
       POST: create a new brand model.
       DELETE: soft-delete a brand model."""
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    from master.models import VehicleBrandModel, VehicleMake, VehicleTypeModel
    from core.functions import get_auto_id

    if request.method == 'GET':
        try:
            qs = VehicleBrandModel.objects.filter(
                is_active=True, is_deleted=False
            ).select_related('vehicle_type_model', 'make', 'creator').order_by('vehicle_type_model__name', 'name')
            data = [
                {
                    'id': str(b.id),
                    'name': b.name,
                    'make_id': str(b.make.id) if b.make else None,
                    'make_name': b.make.name if b.make else '',
                    'vehicle_type_id': str(b.vehicle_type_model.id),
                    'vehicle_type_name': b.vehicle_type_model.name,
                    'is_superadmin': bool(b.creator is None or b.creator.is_superuser),
                    'can_delete': bool(user.is_superuser or not (b.creator is None or b.creator.is_superuser)),
                }
                for b in qs
            ]
            return JsonResponse({'success': True, 'vehicle_brand_models': data})
        except Exception as e:
            return JsonResponse({'success': False, 'message': str(e)}, status=500)

    elif request.method == 'POST':
        try:
            body = json.loads(request.body)
            name = (body.get('name') or '').strip()
            vehicle_type_id = body.get('vehicle_type_id')
            make_id = body.get('make_id')

            if not name or not vehicle_type_id:
                return JsonResponse({'success': False, 'message': 'Name and vehicle type are required'}, status=400)

            vehicle_type = VehicleTypeModel.objects.get(id=vehicle_type_id, is_deleted=False)
            make = None
            if make_id:
                try:
                    make = VehicleMake.objects.get(id=make_id, is_deleted=False)
                except VehicleMake.DoesNotExist:
                    pass

            if VehicleBrandModel.objects.filter(
                vehicle_type_model=vehicle_type, make=make, name__iexact=name, is_deleted=False
            ).exists():
                return JsonResponse({'success': False, 'message': 'Brand model already exists for this type/make'}, status=400)

            brand = VehicleBrandModel(
                name=name,
                vehicle_type_model=vehicle_type,
                make=make,
                auto_id=get_auto_id(VehicleBrandModel),
                creator=user,
                is_active=True,
            )
            brand.save()
            return JsonResponse({
                'success': True,
                'message': 'Vehicle brand model created',
                'id': str(brand.id),
                'name': brand.name,
                'make_name': make.name if make else '',
                'vehicle_type_name': vehicle_type.name,
            })
        except VehicleTypeModel.DoesNotExist:
            return JsonResponse({'success': False, 'message': 'Vehicle type not found'}, status=404)
        except Exception as e:
            return JsonResponse({'success': False, 'message': str(e)}, status=500)

    elif request.method == 'DELETE':
        try:
            body = json.loads(request.body)
            brand_id = body.get('id')
            brand = VehicleBrandModel.objects.get(id=brand_id, is_deleted=False)
            if not user.is_superuser and (brand.creator is None or brand.creator.is_superuser):
                return JsonResponse({'success': False, 'message': 'Superadmin vehicle brands cannot be deleted'}, status=403)
            brand.is_deleted = True
            brand.is_active = False
            brand.save()
            return JsonResponse({'success': True, 'message': 'Vehicle brand model deleted'})
        except VehicleBrandModel.DoesNotExist:
            return JsonResponse({'success': False, 'message': 'Not found'}, status=404)
        except Exception as e:
            return JsonResponse({'success': False, 'message': str(e)}, status=500)

    return JsonResponse({'success': False, 'message': 'Method not allowed'}, status=405)


@csrf_exempt
def api_vehicle_types_list(request):
    """GET: list vehicle segments available for this company.
    Returns all active, non-deleted segments (excluding those explicitly disabled for this company).
    Matches the web backend VehicleBrandModelForm queryset.
    """
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from master.models import VehicleTypeModel
        company = getattr(getattr(user, 'profile', None), 'company', None)
        if not company and hasattr(user, 'staff_profile') and user.staff_profile:
            company = getattr(user.staff_profile.branch, 'company', None)
        if company:
            qs = VehicleTypeModel.objects.filter(
                is_active=True, is_deleted=False
            ).exclude(
                disabled_companies=company
            ).select_related('vehicle_type').order_by('vehicle_type__name', 'name')
        else:
            qs = VehicleTypeModel.objects.filter(
                is_active=True, is_deleted=False
            ).select_related('vehicle_type').order_by('vehicle_type__name', 'name')
        data = [
            {
                'id': str(t.id),
                'name': t.name,
                'type_name': t.vehicle_type.name if t.vehicle_type else '',
                'full_name': f"{t.vehicle_type.name} - {t.name}" if t.vehicle_type else t.name,
            }
            for t in qs
        ]
        return JsonResponse({'success': True, 'vehicle_types': data})
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_vehicle_makes_by_type(request):
    """GET: VehicleMake entries for a given vehicle_type_id.
    Returns segment-corresponding makes (linked via VehicleBrandModel).
    Also includes all active makes as a fallback so user can always pick a make.
    Query param: vehicle_type_id (optional/recommended)
    """
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)
    try:
        from master.models import VehicleMake, VehicleBrandModel
        vehicle_type_id = request.GET.get('vehicle_type_id', '').strip()
        all_makes_qs = VehicleMake.objects.filter(is_active=True, is_deleted=False).order_by('name')
        all_makes = [{'id': str(m.id), 'name': m.name} for m in all_makes_qs]

        segment_makes = []
        if vehicle_type_id:
            make_ids = VehicleBrandModel.objects.filter(
                vehicle_type_model_id=vehicle_type_id,
                is_active=True, is_deleted=False,
                make__isnull=False,
            ).values_list('make_id', flat=True).distinct()
            segment_makes_qs = VehicleMake.objects.filter(
                id__in=make_ids, is_active=True, is_deleted=False
            ).order_by('name')
            segment_makes = [{'id': str(m.id), 'name': m.name} for m in segment_makes_qs]

        # Use segment-corresponding makes if found, else fall back to all makes
        makes_to_return = segment_makes if segment_makes else all_makes

        return JsonResponse({
            'success': True,
            'vehicle_makes': makes_to_return,
            'segment_makes': segment_makes,
            'all_makes': all_makes,
            'has_segment_makes': bool(segment_makes),
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)

# ─────────────────────────────────────────────────────────────────────────────
# INSURANCE MODULE APIS
# ─────────────────────────────────────────────────────────────────────────────

@csrf_exempt
def api_insurance_customer_search(request):
    """
    Insurance > New Job: Search customers by phone/name.
    Returns customer with category, aadhaar, dob and vehicles.
    GET params: q (required, min 3 chars), branch_id (optional for company admin)
    """
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    q = request.GET.get('q', '').strip()
    if not q or len(q) < 2:
        return JsonResponse({'success': True, 'customers': []})

    company = user.profile.company
    role = user.profile.role.name if user.profile.role else None

    customers = Customer.objects.filter(is_deleted=False, company=company)
    if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
        customers = customers.filter(branch=user.managed_branch)
    elif role == 'COMPANY_ADMIN':
        branch_id = request.GET.get('branch_id', '').strip()
        if branch_id:
            from client_management.models import Branch
            branch = Branch.objects.filter(id=branch_id, company=company, is_deleted=False).first()
            if branch:
                customers = customers.filter(branch=branch)

    import re
    q_digits = re.sub(r'\D', '', q)
    phone_query = Q(phone__icontains=q) | Q(name__icontains=q) | Q(whatsapp_number__icontains=q)
    if q_digits:
        phone_query |= Q(phone__icontains=q_digits) | Q(whatsapp_number__icontains=q_digits)
        if len(q_digits) >= 10:
            last_10 = q_digits[-10:]
            phone_query |= Q(phone__endswith=last_10) | Q(whatsapp_number__endswith=last_10)

    customers = customers.filter(phone_query).select_related('customer_type', 'branch')[:20]

    results = []
    for c in customers:
        vehicles_data = []
        for v in c.vehicles.filter(is_deleted=False):
            vehicles_data.append({
                'id': str(v.id),
                'no': v.vehicle_number,
                'vehicle_number': v.vehicle_number,
                'vehicle_model': v.vehicle_type_model.name if v.vehicle_type_model else '',
                'type': v.vehicle_type_model.name if v.vehicle_type_model else '',
                'vehicle_type': v.vehicle_type_model.vehicle_type.name if (v.vehicle_type_model and v.vehicle_type_model.vehicle_type) else '',
                'wheel_type': v.wheel_type or 'normal_wheel',
                'fuel_type': v.fuel_type or '',
            })
        results.append({
            'id': str(c.id),
            'name': c.name,
            'phone': c.phone,
            'whatsapp_number': c.whatsapp_number or '',
            'type': c.customer_type.name if c.customer_type else 'Regular',
            'customer_type': c.customer_type.name if c.customer_type else 'Regular',
            'branch': c.branch.name if c.branch else '',
            'branch_name': c.branch.name if c.branch else '',
            'customer_category': c.customer_category or 'motor',
            'aadhaar_number': c.aadhaar_number or '',
            'date_of_birth': c.date_of_birth.strftime('%Y-%m-%d') if c.date_of_birth else '',
            'vehicles': vehicles_data,
        })

    return JsonResponse({'success': True, 'customers': results})


@csrf_exempt
def api_insurance_services(request):
    """
    Insurance > New Job: Returns only insurance-category services for a branch.
    GET params: customer_id (required), vehicle_id (optional for motor customers)
    The response mirrors api_get_services but filtered to insurance services only.
    """
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        customer_id = request.GET.get('customer_id', '').strip()
        vehicle_id = request.GET.get('vehicle_id', '').strip()

        if not customer_id:
            return JsonResponse({'success': False, 'message': 'customer_id is required'}, status=400)

        company = user.profile.company
        customer = Customer.objects.get(id=customer_id, company=company, is_deleted=False)

        # Determine branch
        role = user.profile.role.name if user.profile.role else None
        if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
            branch = user.managed_branch
        else:
            branch = customer.branch

        if not branch:
            return JsonResponse({'success': False, 'message': 'No branch found'}, status=400)

        # Get vehicle if provided
        vehicle = None
        vehicle_type_model = None
        if vehicle_id:
            vehicle = CustomerVehicle.objects.filter(id=vehicle_id, customer=customer, is_deleted=False).first()
            if vehicle:
                vehicle_type_model = vehicle.vehicle_type_model

        # Find Insurance ServiceType
        from service_management.models import ServiceType, BranchService, CompanyService
        ins_type = ServiceType.objects.filter(name__icontains='insurance', is_deleted=False).first()
        if not ins_type:
            return JsonResponse({'success': True, 'services': [], 'taxes': []})

        # Check insurance category is enabled for this branch
        ins_enabled = BranchServiceCategory.objects.filter(
            branch=branch, service_type=ins_type, is_enabled=True, is_deleted=False
        ).exists()
        if not ins_enabled:
            return JsonResponse({'success': False, 'message': 'Insurance category not enabled for this branch'}, status=403)

        # Get enabled insurance services
        company_enabled = CompanyService.objects.filter(
            company=branch.company, is_enabled=True
        ).values_list('service_id', flat=True)

        branch_enabled = BranchService.objects.filter(
            branch=branch,
            service_id__in=company_enabled,
            is_enabled=True,
            is_deleted=False
        ).values_list('service_id', flat=True)

        ins_services = Service.objects.filter(
            id__in=branch_enabled,
            service_type=ins_type,
            is_active=True,
            is_deleted=False,
        ).select_related('service_type')

        services_data = []
        for svc in ins_services:
            rate = 0.0
            if vehicle_type_model:
                price_obj = ServiceVehicleTypePrice.objects.filter(
                    branch=branch,
                    service=svc,
                    vehicle_model=vehicle_type_model,
                    is_active=True,
                    is_deleted=False,
                ).first()
                if price_obj:
                    rate = float(price_obj.price)
            services_data.append({
                'id': str(svc.id),
                'name': svc.name,
                'service_type': svc.service_type.name if svc.service_type else 'Auto Insurance',
                'service_type_slug': svc.service_type.slug if svc.service_type else 'auto_insurance',
                'rate': rate,
            })

        # Taxes
        from tax_management.models import CompanyTax
        taxes_data = []
        enabled_taxes = CompanyTax.objects.filter(company=branch.company, is_enabled=True).select_related('tax')
        for ct in enabled_taxes:
            taxes_data.append({
                'id': str(ct.tax.id),
                'name': ct.tax.name,
                'percent': float(ct.tax.percent),
            })

        return JsonResponse({
            'success': True,
            'services': services_data,
            'taxes': taxes_data,
            'is_tax_inclusive': bool(getattr(branch.company, 'is_tax_inclusive', False)) if (branch and branch.company) else False,
            'customer_category': customer.customer_category or 'motor',
        })

    except Customer.DoesNotExist:
        return JsonResponse({'success': False, 'message': 'Customer not found'}, status=404)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_insurance_reminders(request):
    """
    Insurance > Reminders: List reminder plans that are insurance-related only.
    Mirrors api_reminder_list but pre-filtered to insurancereminder template_name
    or service_type containing 'insurance'.
    GET params: date (YYYY-MM-DD or 'all'), search (optional)
    """
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        from booking_management.models import ReminderPlan
        from django.db.models import Q as Q2
        from datetime import datetime as _dt3

        date_str = request.GET.get('date', '').strip()
        show_all = request.GET.get('show_all', '').lower() in ['true', '1', 'yes']
        lte_mode = request.GET.get('lte', '').lower() in ['true', '1', 'yes']

        selected_date = None
        if date_str and date_str.lower() not in ['all', '']:
            if date_str.lower() == 'today':
                selected_date = timezone.now().date()
            else:
                try:
                    selected_date = _dt3.strptime(date_str, "%Y-%m-%d").date()
                except ValueError:
                    pass
        elif not date_str and not show_all:
            selected_date = timezone.now().date()

        # Base: unsent plans only
        plans = ReminderPlan.objects.filter(
            is_sent=False,
            is_deleted=False,
        ).select_related(
            'invoice', 'invoice__customer', 'invoice__vehicle',
            'invoice__vehicle__vehicle_type_model', 'reminder', 'reminder__service', 'branch'
        ).order_by('scheduled_date')

        # Filter only insurance reminders
        plans = plans.filter(
            Q2(template_name='insurancereminder') |
            Q2(reminder__service__service_type__slug__icontains='insurance') |
            Q2(reminder__service__service_type__name__icontains='insurance') |
            Q2(reminder__service__name__icontains='insurance')
        )

        # Date filter
        if selected_date and not show_all:
            if lte_mode:
                plans = plans.filter(scheduled_date__lte=selected_date)
            else:
                plans = plans.filter(scheduled_date=selected_date)

        # Scope to user branch/company
        role = user.profile.role.name if (user.profile and user.profile.role) else None
        if role == 'BRANCH_ADMIN' and hasattr(user, 'managed_branch'):
            plans = plans.filter(branch=user.managed_branch)
        elif role == 'COMPANY_ADMIN' and user.profile.company:
            plans = plans.filter(branch__company=user.profile.company)

        search_query = request.GET.get('search', '').strip()
        if search_query:
            plans = plans.filter(
                Q2(invoice__customer__name__icontains=search_query) |
                Q2(invoice__customer__phone__icontains=search_query) |
                Q2(invoice__vehicle__vehicle_number__icontains=search_query)
            )

        plans_data = []
        for plan in plans:
            customer_name = plan.invoice.customer.name if plan.invoice and plan.invoice.customer else ''
            vehicle_no = ''
            if plan.invoice and plan.invoice.vehicle:
                vehicle_no = plan.invoice.vehicle.vehicle_number

            # Get insurance expiry and company from the invoice item
            expiry_date = None
            insurance_company_name = ''
            if plan.invoice:
                for item in plan.invoice.items.all():
                    if hasattr(item, 'service_detail') and item.service_detail:
                        sd = item.service_detail
                        if sd.service_category in ('auto_insurance', 'insurance') or getattr(sd, 'insurance_expiry_date', None):
                            expiry_date = getattr(sd, 'insurance_expiry_date', None)
                            if getattr(sd, 'insurance_company', None):
                                insurance_company_name = sd.insurance_company.name
                            break

            service_name = ''
            if plan.reminder and plan.reminder.service:
                service_name = plan.reminder.service.name
            elif plan.template_name == 'insurancereminder':
                service_name = 'Insurance'

            plans_data.append({
                'id': str(plan.id),
                'customer_name': customer_name,
                'vehicle_number': vehicle_no,
                'phone': plan.invoice.customer.phone if plan.invoice and plan.invoice.customer else '',
                'whatsapp_number': plan.invoice.customer.whatsapp_number if plan.invoice and plan.invoice.customer else '',
                'service_name': service_name,
                'scheduled_date': plan.scheduled_date.strftime('%Y-%m-%d') if plan.scheduled_date else '',
                'reminder_no': plan.reminder_no,
                'insurance_expiry_date': expiry_date.strftime('%Y-%m-%d') if expiry_date else '',
                'insurance_company_name': insurance_company_name,
                'invoice_number': plan.invoice.invoice_number if plan.invoice else '',
                'invoice_id': str(plan.invoice.id) if plan.invoice else '',
                'template_name': plan.template_name or '',
                'branch_name': plan.branch.name if plan.branch else '',
            })

        from booking_management.api_views import company_has_whatsapp_setting
        user_company = getattr(getattr(user, 'profile', None), 'company', None)
        if not user_company and getattr(user, 'managed_branch', None):
            user_company = user.managed_branch.company

        return JsonResponse({
            'success': True,
            'reminders': plans_data,
            'total': len(plans_data),
            'has_whatsapp_setting': company_has_whatsapp_setting(user_company),
        })

    except Exception as e:
        import traceback
        traceback.print_exc()
        return JsonResponse({'success': False, 'message': str(e)}, status=500)
@csrf_exempt
def api_leads_create(request):
    """POST: Create a new lead."""
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed.'}, status=405)
    try:
        token_str = (request.headers.get('Authorization') or '').replace('Bearer ', '').strip()
        token_obj = APIToken.objects.select_related('user').get(token=token_str)
        user = token_obj.user

        from .models import Lead, Staff
        from service_management.models import Service
        from master.models import VehicleType, VehicleTypeModel, VehicleMake, VehicleBrandModel, VehicleColor
        company, _ = _resolve_lead_user(user)
        if company is None:
            return JsonResponse({'status': 'error', 'message': 'Company not found.'}, status=400)

        data = json.loads(request.body)
        customer_name = (data.get('customer_name') or '').strip()
        phone_number = (data.get('phone_number') or '').strip()

        if not customer_name or not phone_number:
            return JsonResponse({'status': 'error', 'message': 'Customer name and phone number are required.'}, status=400)
        requested_status = data.get('status')
        if requested_status == Lead.STATUS_LOST and not (data.get('lost_reason') or '').strip():
            return JsonResponse({'status': 'error', 'message': 'A lost reason is required.'}, status=400)

        renewal_date = None
        renewal_date_str = (data.get('renewal_date') or '').strip()
        if renewal_date_str:
            from datetime import date
            try:
                renewal_date = date.fromisoformat(renewal_date_str)
            except ValueError:
                pass

        def get_fk(model, id_str):
            if not id_str:
                return None
            try:
                return model.objects.filter(id=str(id_str)).first()
            except Exception:
                return None

        whatsapp_num = (data.get('whatsapp_number') or '').strip() or None
        vehicle_num = (data.get('vehicle_number') or '').strip() or None
        wheel_t = data.get('wheel_type') or 'normal_wheel'

        lead = Lead.objects.create(
            auto_id=get_auto_id(Lead),
            company=company,
            branch=branch,
            creator=user,
            customer_name=customer_name,
            phone_number=phone_number,
            whatsapp_number=whatsapp_num,
            lead_generation_mode=(data.get('lead_generation_mode') or '').strip() or None,
            reference=(data.get('reference') or '').strip() or None,
            expected_value=Decimal(str(data.get('expected_value', 0) or 0)),
            status=data.get('status') if data.get('status') in dict(Lead.STATUS_CHOICES) else Lead.STATUS_FOLLOW_UP,
            success_chance=Decimal(str(data['success_chance'])) if data.get('success_chance') not in (None, '') else None,
            lost_reason=(data.get('lost_reason') or '').strip() or None,
            next_follow_up_date=_parse_optional_date(data.get('next_follow_up_date')),
            service=get_fk(Service, data.get('service_id')),
            staff=get_fk(Staff, data.get('staff_id')),
            service_name=(data.get('service_name') or '').strip() or None,
            staff_name=(data.get('staff_name') or '').strip() or None,
            vehicle_number=vehicle_num,
            vehicle_type=get_fk(VehicleType, data.get('vehicle_type_id')),
            vehicle_type_model=get_fk(VehicleTypeModel, data.get('vehicle_type_model_id')),
            vehicle_make=get_fk(VehicleMake, data.get('vehicle_make_id')),
            vehicle_brand_model=get_fk(VehicleBrandModel, data.get('vehicle_brand_model_id')),
            vehicle_color=get_fk(VehicleColor, data.get('vehicle_color_id')),
            wheel_type=wheel_t,
            renewal_date=renewal_date,
        )

        return JsonResponse({'status': 'success', 'message': 'Lead created successfully.', 'lead': _lead_to_dict(lead)})

    except APIToken.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized.'}, status=401)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@csrf_exempt
def api_leads_edit(request, lead_id=None):
    """POST: Edit an existing lead."""
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed.'}, status=405)
    try:
        token_str = (request.headers.get('Authorization') or '').replace('Bearer ', '').strip()
        APIToken.objects.get(token=token_str)

        from .models import Lead, Staff
        from service_management.models import Service
        from master.models import VehicleType, VehicleTypeModel, VehicleMake, VehicleBrandModel, VehicleColor
        data = json.loads(request.body)
        if lead_id is None:
            lead_id = data.get('lead_id', '')

        company, _ = _resolve_lead_user(APIToken.objects.select_related('user').get(token=token_str).user)
        lead = Lead.objects.filter(id=lead_id, company=company, is_deleted=False).first()
        if not lead:
            return JsonResponse({'status': 'error', 'message': 'Lead not found.'}, status=404)
        if data.get('status') == Lead.STATUS_LOST and not (data.get('lost_reason') or '').strip():
            return JsonResponse({'status': 'error', 'message': 'A lost reason is required.'}, status=400)

        def get_fk(model, id_str):
            if not id_str:
                return None
            try:
                return model.objects.filter(id=str(id_str)).first()
            except Exception:
                return None

        if 'customer_name' in data and data['customer_name'] is not None:
            lead.customer_name = str(data['customer_name']).strip()
        if 'phone_number' in data and data['phone_number'] is not None:
            lead.phone_number = str(data['phone_number']).strip()
        if 'whatsapp_number' in data:
            lead.whatsapp_number = (str(data['whatsapp_number']) if data['whatsapp_number'] else '').strip() or None
        if 'lead_generation_mode' in data:
            lead.lead_generation_mode = (data.get('lead_generation_mode') or '').strip() or None
        if 'reference' in data:
            lead.reference = (data.get('reference') or '').strip() or None
        if 'expected_value' in data:
            lead.expected_value = Decimal(str(data.get('expected_value') or 0))
        if 'status' in data and data['status'] in dict(Lead.STATUS_CHOICES):
            lead.status = data['status']
        if 'success_chance' in data:
            lead.success_chance = Decimal(str(data['success_chance'])) if data['success_chance'] not in (None, '') else None
        if 'lost_reason' in data:
            lead.lost_reason = (data.get('lost_reason') or '').strip() or None
        if 'next_follow_up_date' in data:
            lead.next_follow_up_date = _parse_optional_date(data.get('next_follow_up_date'))
        if 'service_id' in data:
            lead.service = get_fk(Service, data.get('service_id'))
        if 'staff_id' in data:
            lead.staff = get_fk(Staff, data.get('staff_id'))
        if 'service_name' in data:
            lead.service_name = (data.get('service_name') or '').strip() or None
        if 'staff_name' in data:
            lead.staff_name = (data.get('staff_name') or '').strip() or None
        if 'vehicle_number' in data:
            lead.vehicle_number = (str(data['vehicle_number']) if data['vehicle_number'] else '').strip() or None
        if 'vehicle_type_id' in data:
            lead.vehicle_type = get_fk(VehicleType, data['vehicle_type_id'])
        if 'vehicle_type_model_id' in data:
            lead.vehicle_type_model = get_fk(VehicleTypeModel, data['vehicle_type_model_id'])
        if 'vehicle_make_id' in data:
            lead.vehicle_make = get_fk(VehicleMake, data['vehicle_make_id'])
        if 'vehicle_brand_model_id' in data:
            lead.vehicle_brand_model = get_fk(VehicleBrandModel, data['vehicle_brand_model_id'])
        if 'vehicle_color_id' in data:
            lead.vehicle_color = get_fk(VehicleColor, data['vehicle_color_id'])
        if 'wheel_type' in data:
            lead.wheel_type = data['wheel_type'] or 'normal_wheel'
        if 'renewal_date' in data:
            rd_str = data['renewal_date']
            if rd_str:
                from datetime import date
                try:
                    lead.renewal_date = date.fromisoformat(rd_str)
                except ValueError:
                    pass
            else:
                lead.renewal_date = None

        lead.save()
        return JsonResponse({'status': 'success', 'message': 'Lead updated successfully.', 'lead': _lead_to_dict(lead)})

    except APIToken.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized.'}, status=401)
    except Lead.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Lead not found.'}, status=404)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@csrf_exempt
def api_lead_follow_up_create(request, lead_id):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed.'}, status=405)
    try:
        token = (request.headers.get('Authorization') or '').replace('Bearer ', '').strip()
        user = APIToken.objects.select_related('user').get(token=token).user
        from .models import Lead, LeadFollowUp

        company, branch = _resolve_lead_user(user)
        lead = Lead.objects.filter(id=lead_id, company=company, is_deleted=False).first()
        if not lead:
            return JsonResponse({'status': 'error', 'message': 'Lead not found.'}, status=404)

        data = json.loads(request.body or '{}')
        remarks = (data.get('remarks') or '').strip()
        status = data.get('status', lead.status)
        lost_reason = (data.get('lost_reason') or '').strip()
        if not remarks:
            return JsonResponse({'status': 'error', 'message': 'Follow-up remarks are required.'}, status=400)
        if status not in dict(Lead.STATUS_CHOICES):
            return JsonResponse({'status': 'error', 'message': 'Invalid lead status.'}, status=400)
        if status == Lead.STATUS_LOST and not lost_reason:
            return JsonResponse({'status': 'error', 'message': 'A lost reason is required.'}, status=400)

        next_date = _parse_optional_date(data.get('next_follow_up_date'))
        success_chance = data.get('success_chance')
        success_chance = Decimal(str(success_chance)) if success_chance not in (None, '') else None
        with transaction.atomic():
            LeadFollowUp.objects.create(
                lead=lead,
                remarks=remarks,
                next_follow_up_date=next_date,
                status=status,
                success_chance=success_chance,
                lost_reason=lost_reason or None,
                auto_id=get_auto_id(LeadFollowUp),
                creator=user,
            )
            lead.status = status
            lead.next_follow_up_date = next_date
            lead.success_chance = success_chance
            lead.lost_reason = lost_reason or None
            lead.save(update_fields=['status', 'next_follow_up_date', 'success_chance', 'lost_reason', 'date_updated'])

        return JsonResponse({'status': 'success', 'lead': _lead_to_dict(lead)})
    except APIToken.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized.'}, status=401)
    except Exception as exc:
        return JsonResponse({'status': 'error', 'message': str(exc)}, status=500)


@csrf_exempt
def api_leads_delete(request, lead_id=None):
    """POST/DELETE: Delete a lead."""
    try:
        token_str = (request.headers.get('Authorization') or '').replace('Bearer ', '').strip()
        APIToken.objects.get(token=token_str)

        from .models import Lead
        if lead_id is None:
            data = json.loads(request.body)
            lead_id = data.get('lead_id', '')

        lead = Lead.objects.get(id=lead_id)
        lead.delete()
        return JsonResponse({'status': 'success', 'message': 'Lead deleted successfully.'})

    except APIToken.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized.'}, status=401)
    except Lead.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Lead not found.'}, status=404)
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


@csrf_exempt
def api_leads_reminders(request):
    """GET: List leads whose renewal_date is upcoming (within next 30 days by default)."""
    try:
        token_str = (request.headers.get('Authorization') or '').replace('Bearer ', '').strip()
        token_obj = APIToken.objects.select_related('user').get(token=token_str)
        user = token_obj.user

        from .models import Lead
        company, _ = _resolve_lead_user(user)
        if company is None:
            return JsonResponse({'status': 'error', 'message': 'Company not found.'}, status=400)

        from datetime import date, timedelta
        today = date.today()
        days_ahead = int(request.GET.get('days', 30))
        end_date = today + timedelta(days=days_ahead)
        show_all = request.GET.get('show_all', 'false').lower() == 'true'
        search = request.GET.get('search', '').strip()

        qs = Lead.objects.select_related(
            'vehicle_type', 'vehicle_type_model', 'vehicle_make',
            'vehicle_brand_model', 'vehicle_color'
        ).filter(company=company, renewal_date__isnull=False)

        if not show_all:
            qs = qs.filter(renewal_date__lte=end_date)

        if search:
            qs = qs.filter(
                Q(customer_name__icontains=search) |
                Q(phone_number__icontains=search) |
                Q(vehicle_number__icontains=search)
            )

        qs = qs.order_by('renewal_date')

        leads = []
        for lead in qs:
            days_until = (lead.renewal_date - today).days if lead.renewal_date else None
            d = _lead_to_dict(lead)
            d['days_until_renewal'] = days_until
            d['is_overdue'] = days_until is not None and days_until < 0
            d['is_today'] = days_until == 0
            d['whatsapp_number'] = lead.whatsapp_number or lead.phone_number
            leads.append(d)

        return JsonResponse({'status': 'success', 'leads': leads, 'total': len(leads)})

    except APIToken.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized.'}, status=401)
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


def generate_credit_note_number(branch, date=None):
    from django.utils import timezone
    from finance_management.models import CreditNote
    if date is None:
        date = timezone.now().date()

    yy = date.strftime('%y')
    prefix = _resolve_branch_invoice_prefix(branch)
    branch_identity = f"{prefix}{branch.auto_id}"

    base_prefix = f"CN-{branch_identity}-{yy}/"

    last_cn = CreditNote.objects.filter(
        credit_note_number__startswith=base_prefix
    ).order_by('-auto_id').first()

    next_seq = 1
    if last_cn:
        try:
            seq_part = last_cn.credit_note_number[len(base_prefix):]
            next_seq = int(seq_part) + 1
        except (ValueError, TypeError):
            next_seq = CreditNote.objects.filter(
                credit_note_number__startswith=base_prefix
            ).count() + 1

    candidate = f"{base_prefix}{next_seq}"
    while CreditNote.objects.filter(credit_note_number=candidate).exists():
        next_seq += 1
        candidate = f"{base_prefix}{next_seq}"

    return candidate


@csrf_exempt
def api_credit_note_info(request):
    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    invoice_id = request.GET.get('invoice_id')
    if not invoice_id:
        return JsonResponse({'success': False, 'message': 'invoice_id is required'}, status=400)

    from finance_management.models import Invoice, CreditNote
    from decimal import Decimal
    try:
        invoice = Invoice.objects.filter(id=invoice_id, is_deleted=False).first()
        if not invoice:
            return JsonResponse({'success': False, 'message': 'Invoice not found'}, status=404)

        next_number = generate_credit_note_number(invoice.branch)
        credited_so_far = invoice.credit_note_amount or Decimal('0.00')
        max_creditable = max(Decimal('0.00'), invoice.total - credited_so_far)
        current_outstanding = max(Decimal('0.00'), invoice.total - invoice.amount_collected - credited_so_far)

        items_data = []
        for item in invoice.items.all():
            if not item.is_operational:
                items_data.append({
                    'id': str(item.id),
                    'service_name': item.service_name,
                    'qty': float(item.qty),
                    'rate': str(item.rate),
                    'tax_amount': str(item.net_taxable_amount or '0.00'),
                    'total': str(item.qty * item.rate),
                })

        return JsonResponse({
            'success': True,
            'next_credit_note_number': next_number,
            'invoice': {
                'id': str(invoice.id),
                'invoice_number': invoice.invoice_number,
                'customer_name': invoice.customer.name,
                'total': str(invoice.total),
                'amount_collected': str(invoice.amount_collected),
                'credit_note_amount': str(credited_so_far),
                'max_creditable': str(max_creditable),
                'current_outstanding': str(current_outstanding),
                'items': items_data,
            }
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_create_credit_note(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        data = json.loads(request.body)
        invoice_id = data.get('invoice_id')
        if not invoice_id:
            return JsonResponse({'success': False, 'message': 'invoice_id is required'}, status=400)

        from finance_management.models import Invoice, CreditNote, CreditNoteItem, InvoiceItem
        from core.functions import get_auto_id
        from decimal import Decimal
        from django.db.models import Sum

        invoice = Invoice.objects.filter(id=invoice_id, is_deleted=False).first()
        if not invoice:
            return JsonResponse({'success': False, 'message': 'Invoice not found'}, status=404)

        credited_so_far = invoice.credit_note_amount or Decimal('0.00')
        max_creditable = max(Decimal('0.00'), invoice.total - credited_so_far)

        credit_amount = Decimal(str(data.get('credit_amount') or 0))
        if credit_amount <= 0:
            return JsonResponse({'success': False, 'message': 'Credit amount must be greater than zero'}, status=400)

        if credit_amount > max_creditable:
            return JsonResponse({'success': False, 'message': f'Credit amount cannot exceed max creditable {max_creditable}'}, status=400)

        reason = (data.get('reason') or '').strip()
        remarks = (data.get('remarks') or '').strip()

        cn_number = generate_credit_note_number(invoice.branch)

        subtotal = Decimal(str(data.get('subtotal', credit_amount)))
        tax_amount = Decimal(str(data.get('tax_amount', 0)))

        cn = CreditNote.objects.create(
            auto_id=get_auto_id(CreditNote),
            creator=user,
            credit_note_number=cn_number,
            invoice=invoice,
            branch=invoice.branch,
            customer=invoice.customer,
            subtotal=subtotal,
            tax_amount=tax_amount,
            total=credit_amount,
            reason=reason,
            remarks=remarks,
        )

        items_input = data.get('items', [])
        for item_data in items_input:
            inv_item_id = item_data.get('invoice_item_id')
            inv_item = InvoiceItem.objects.filter(id=inv_item_id).first() if inv_item_id else None
            CreditNoteItem.objects.create(
                auto_id=get_auto_id(CreditNoteItem),
                creator=user,
                credit_note=cn,
                invoice_item=inv_item,
                service_name=item_data.get('service_name', 'Credit adjustment'),
                qty=Decimal(str(item_data.get('qty', 1))),
                rate=Decimal(str(item_data.get('rate', credit_amount))),
                tax_amount=Decimal(str(item_data.get('tax_amount', 0))),
                total=Decimal(str(item_data.get('total', credit_amount))),
            )

        # Update invoice credit_note_amount
        all_cn_total = CreditNote.objects.filter(invoice=invoice, is_deleted=False).aggregate(t=Sum('total'))['t'] or Decimal('0.00')
        invoice.credit_note_amount = all_cn_total
        invoice.save(update_fields=['credit_note_amount'])

        new_outstanding = max(Decimal('0.00'), invoice.total - invoice.amount_collected - invoice.credit_note_amount)

        return JsonResponse({
            'success': True,
            'message': f'Credit Note {cn.credit_note_number} created successfully.',
            'credit_note_number': cn.credit_note_number,
            'credit_note_id': str(cn.id),
            'total': str(cn.total),
            'new_outstanding': str(new_outstanding),
        })

    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


# ─────────────────────────────────────────────────────────────────────────────
# Vehicle Insurance Expiry Tracking & WhatsApp Reminders
# ─────────────────────────────────────────────────────────────────────────────

def _parse_optional_insurance_date(raw_val):
    """Parse YYYY-MM-DD / DD-MM-YYYY / DD/MM/YYYY into date or None."""
    if raw_val is None:
        return None
    s = str(raw_val).strip()
    if not s:
        return None
    from datetime import datetime as _dt
    for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y'):
        try:
            return _dt.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _get_company_active_whatsapp_setting(company):
    if not company:
        return None
    from .models import WhatsAppSetting
    return (
        WhatsAppSetting.objects.filter(company=company, is_deleted=False)
        .exclude(username__isnull=True)
        .exclude(username='')
        .exclude(password__isnull=True)
        .exclude(password='')
        .first()
    )


def _build_vehicle_insurance_message(customer_name, vehicle_no, expiry_date_str, branch_name):
    return (
        f"Dear {customer_name}, your vehicle {vehicle_no} insurance is due for renewal.\n"
        f"Expiry date: {expiry_date_str}\n"
        f"Kindly contact us for renewal.\n"
        f"{branch_name} support team"
    )


@csrf_exempt
def api_vehicle_insurances(request):
    """GET: List customer vehicles with insurance_expiry_date, expiry status, and WhatsApp link."""
    if request.method != 'GET':
        return JsonResponse({'success': False, 'message': 'Only GET allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        import urllib.parse
        from .models import CustomerVehicle
        from client_management.permissions import get_user_data_scope
        from booking_management.api_views import clean_whatsapp_number

        scope_type, scoped_company, scoped_branch = get_user_data_scope(user)
        today = timezone.localdate() if hasattr(timezone, 'localdate') else timezone.now().date()

        qs = CustomerVehicle.objects.filter(
            is_deleted=False,
            customer__is_deleted=False,
            insurance_expiry_date__isnull=False,
        ).select_related(
            'customer',
            'customer__branch',
            'customer__company',
            'make',
            'brand_model',
            'vehicle_type_model',
        )

        if scope_type == 'company' and scoped_company:
            qs = qs.filter(customer__company=scoped_company)
        elif scope_type == 'branch' and scoped_branch:
            qs = qs.filter(customer__branch=scoped_branch)
        elif scope_type != 'all':
            qs = qs.none()

        branch_id = (request.GET.get('branch_id') or '').strip()
        if branch_id and scope_type in ('company', 'all'):
            qs = qs.filter(customer__branch_id=branch_id)

        search = (request.GET.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(vehicle_number__icontains=search) |
                Q(customer__name__icontains=search) |
                Q(customer__phone__icontains=search) |
                Q(customer__whatsapp_number__icontains=search)
            )

        filter_mode = (request.GET.get('filter') or 'all').strip().lower()
        expiring_window_days = 30

        qs = qs.order_by('insurance_expiry_date', 'vehicle_number')

        counts = {
            'all': 0,
            'expired': 0,
            'expiring_soon': 0,
            'upcoming': 0,
        }
        items = []

        for v in qs:
            exp = v.insurance_expiry_date
            days_remaining = (exp - today).days
            if days_remaining < 0:
                status_key = 'expired'
            elif days_remaining <= expiring_window_days:
                status_key = 'expiring_soon'
            else:
                status_key = 'upcoming'

            counts['all'] += 1
            counts[status_key] += 1

            if filter_mode in ('expired', 'expiring_soon', 'upcoming') and status_key != filter_mode:
                continue

            cust = v.customer
            raw_phone = (cust.whatsapp_number or cust.phone or '').strip()
            cleaned_phone = clean_whatsapp_number(raw_phone) if raw_phone else ''
            branch_name = (
                cust.branch.name.strip()
                if cust.branch and cust.branch.name
                else (cust.company.company_name.strip() if cust.company and cust.company.company_name else 'Mobiz Auto Care Pro')
            )
            expiry_display = exp.strftime('%d-%m-%Y')
            msg = _build_vehicle_insurance_message(
                cust.name or 'Customer',
                v.vehicle_number,
                expiry_display,
                branch_name,
            )
            whatsapp_url = (
                f"https://api.whatsapp.com/send?phone={cleaned_phone}&text={urllib.parse.quote(msg)}"
                if cleaned_phone else ''
            )

            items.append({
                'id': str(v.id),
                'vehicle_id': str(v.id),
                'vehicle_number': v.vehicle_number,
                'make_name': v.make.name if v.make else '',
                'brand_model_name': v.brand_model.name if v.brand_model else '',
                'vehicle_model_name': v.vehicle_type_model.name if v.vehicle_type_model else '',
                'customer_id': str(cust.id),
                'customer_name': cust.name or '',
                'phone': cust.phone or '',
                'whatsapp_number': cust.whatsapp_number or cust.phone or '',
                'branch_name': cust.branch.name if cust.branch else '',
                'insurance_expiry_date': exp.strftime('%Y-%m-%d'),
                'insurance_expiry_display': expiry_display,
                'days_remaining': days_remaining,
                'status': status_key,
                'whatsapp_url': whatsapp_url,
                'message': msg,
            })

        wa_setting = _get_company_active_whatsapp_setting(scoped_company)
        return JsonResponse({
            'success': True,
            'has_whatsapp_setting': bool(wa_setting),
            'expiring_window_days': expiring_window_days,
            'counts': counts,
            'vehicles': items,
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


@csrf_exempt
def api_send_vehicle_insurance_reminder(request):
    """
    POST: Send vehicle insurance expiry reminder via Wawy API if WhatsAppSetting is configured;
    otherwise return prefilled WhatsApp chat URL fallback.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'message': 'Only POST allowed'}, status=405)

    user = get_user_from_token(request)
    if not user:
        return JsonResponse({'success': False, 'message': 'Unauthorized'}, status=401)

    try:
        import urllib.parse
        from .models import CustomerVehicle
        from client_management.permissions import get_user_data_scope
        from booking_management.api_views import clean_whatsapp_number, send_whatsapp_template

        data = json.loads(request.body or '{}')
        vehicle_id = str(data.get('vehicle_id') or '').strip()
        if not vehicle_id:
            return JsonResponse({'success': False, 'message': 'vehicle_id is required'}, status=400)

        scope_type, scoped_company, scoped_branch = get_user_data_scope(user)
        qs = CustomerVehicle.objects.filter(
            id=vehicle_id,
            is_deleted=False,
            customer__is_deleted=False,
        ).select_related('customer', 'customer__branch', 'customer__company', 'customer__company__country')

        if scope_type == 'company' and scoped_company:
            qs = qs.filter(customer__company=scoped_company)
        elif scope_type == 'branch' and scoped_branch:
            qs = qs.filter(customer__branch=scoped_branch)
        elif scope_type != 'all':
            qs = qs.none()

        v = qs.first()
        if not v:
            return JsonResponse({'success': False, 'message': 'Vehicle not found'}, status=404)
        if not v.insurance_expiry_date:
            return JsonResponse({'success': False, 'message': 'Insurance expiry date is not set for this vehicle'}, status=400)

        cust = v.customer
        raw_phone = (cust.whatsapp_number or cust.phone or '').strip()
        cleaned_phone = clean_whatsapp_number(raw_phone) if raw_phone else ''
        if not cleaned_phone:
            return JsonResponse({'success': False, 'message': 'Customer phone / WhatsApp number is missing'}, status=400)

        branch_name = (
            cust.branch.name.strip()
            if cust.branch and cust.branch.name
            else (cust.company.company_name.strip() if cust.company and cust.company.company_name else 'Mobiz Auto Care Pro')
        )
        expiry_display = v.insurance_expiry_date.strftime('%d-%m-%Y')
        message = _build_vehicle_insurance_message(
            cust.name or 'Customer',
            v.vehicle_number,
            expiry_display,
            branch_name,
        )
        fallback_url = f"https://api.whatsapp.com/send?phone={cleaned_phone}&text={urllib.parse.quote(message)}"

        wa_setting = _get_company_active_whatsapp_setting(cust.company or scoped_company)
        if not wa_setting:
            return JsonResponse({
                'success': False,
                'use_fallback': True,
                'whatsapp_url': fallback_url,
                'message': 'WhatsApp API not configured. Opening prefilled WhatsApp chat.',
            })

        res = send_whatsapp_template(
            to_number=cleaned_phone,
            template_name='insurance_reminder',
            values=[cust.name or 'Customer', v.vehicle_number, expiry_display, branch_name],
            setting=wa_setting,
        )
        res_str = str(res or '')
        ok = not (
            res_str.startswith(('ABORTED:', 'URLError:', 'Exception:'))
            or 'Template or Sender Not Found' in res_str
        )
        if not ok:
            return JsonResponse({
                'success': False,
                'use_fallback': True,
                'whatsapp_url': fallback_url,
                'message': f'WhatsApp API failed ({res_str}). Open prefilled WhatsApp chat instead?',
            })

        return JsonResponse({
            'success': True,
            'sent_via': 'api',
            'message': f'Insurance reminder sent to {cust.name} via WhatsApp API!',
        })
    except Exception as e:
        return JsonResponse({'success': False, 'message': str(e)}, status=500)


