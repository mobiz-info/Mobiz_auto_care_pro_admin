from django.views.generic import TemplateView
from django.shortcuts import render, get_object_or_404, redirect, reverse
from django.contrib import messages
from django.core.paginator import Paginator
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth import authenticate, login
from django.contrib.auth.models import User
from django.http import JsonResponse
from decimal import Decimal
from django.db.models import Q

from .models import ServiceType, Service, BranchService, BranchVehiclePrice, ServiceVehicleTypePrice, CompanyService, SmokeTestPrice, JobCardCategory, JobCardService, JobCardIssue, BranchServiceCategory, InspectionCategory, InspectionItem
from master.models import VehicleType, VehicleTypeModel, EmissionStandard
from client_management.models import Branch
from .forms import ServiceTypeForm, ServiceForm, JobCardCategoryForm, JobCardServiceForm, JobCardIssueForm, InspectionCategoryForm, InspectionItemForm
from core.functions import get_auto_id

JOB_CARD_MASTERS = {
    'categories': {
        'model': JobCardCategory, 'form': JobCardCategoryForm,
        'title': 'Job Card Service Categories', 'singular': 'Category',
        'new_label': 'Add Category', 'primary': lambda item: item.name,
        'secondary': lambda item: '', 'dependencies': lambda item: item.services.filter(is_deleted=False).exists(),
    },
    'services': {
        'model': JobCardService, 'form': JobCardServiceForm,
        'title': 'Job Card Services', 'singular': 'Service',
        'new_label': 'Add Service', 'primary': lambda item: item.name,
        'secondary': lambda item: item.category.name,
        'dependencies': lambda item: item.issues.filter(is_deleted=False).exists(),
    },
    'issues': {
        'model': JobCardIssue, 'form': JobCardIssueForm,
        'title': 'Job Card Issues', 'singular': 'Issue',
        'new_label': 'Add Issue', 'primary': lambda item: item.name,
        'secondary': lambda item: f'{item.category.name} / {item.service.name}',
        'dependencies': lambda item: False,
    },
    'inspection_categories': {
        'model': InspectionCategory, 'form': InspectionCategoryForm,
        'title': 'Inspection Categories', 'singular': 'Inspection Category',
        'new_label': 'Add Category', 'primary': lambda item: item.name,
        'secondary': lambda item: f"Order: {item.sort_order} · {'Active' if item.is_active else 'Inactive'}",
        'dependencies': lambda item: item.items.filter(is_deleted=False).exists(),
    },
    'inspection_items': {
        'model': InspectionItem, 'form': InspectionItemForm,
        'title': 'Inspection Checklist Points', 'singular': 'Checklist Item',
        'new_label': 'Add Checklist Item', 'primary': lambda item: item.name,
        'secondary': lambda item: f"{item.category.name} · Type: {item.get_input_type_display()}" + (f" · Upsell Service: {item.service.name}" if item.service else ""),
        'dependencies': lambda item: False,
    },
}


def _superadmin_required(view):
    return user_passes_test(lambda user: user.is_authenticated and user.is_superuser)(view)


@login_required
@_superadmin_required
def jobcard_master_list(request, master):
    config = JOB_CARD_MASTERS.get(master)
    if not config:
        return redirect('dashboard')
    search = request.GET.get('search', '').strip()
    queryset = config['model'].objects.filter(is_deleted=False)
    if master == 'services':
        queryset = queryset.select_related('category')
    elif master == 'issues':
        queryset = queryset.select_related('category', 'service')
    elif master == 'inspection_items':
        queryset = queryset.select_related('category', 'service')
    if search:
        queryset = queryset.filter(name__icontains=search)
    order_fields = ['sort_order', 'name'] if hasattr(config['model'], 'sort_order') else ['name']
    page_obj = Paginator(queryset.order_by(*order_fields), 15).get_page(request.GET.get('page'))
    rows = [{
        'id': item.id,
        'primary': config['primary'](item),
        'secondary': config['secondary'](item),
        'date_added': item.date_added,
    } for item in page_obj]
    return render(request, 'jobcard_master/list.html', {
        'master': master, 'title': config['title'], 'singular': config['singular'],
        'new_label': config['new_label'], 'rows': rows, 'page_obj': page_obj,
        'search': search,
    })


@login_required
@_superadmin_required
def jobcard_master_form(request, master, id=None):
    config = JOB_CARD_MASTERS.get(master)
    if not config:
        return redirect('dashboard')
    instance = get_object_or_404(config['model'], id=id, is_deleted=False) if id else None
    form = config['form'](request.POST or None, instance=instance)
    if request.method == 'POST' and form.is_valid():
        item = form.save(commit=False)
        if instance:
            item.updater = request.user
        else:
            item.auto_id = get_auto_id(config['model'])
            item.creator = request.user
        item.save()
        messages.success(request, f'Job Card {config["singular"].lower()} saved successfully.')
        return redirect('jobcard_master_list', master=master)
    return render(request, 'jobcard_master/form.html', {
        'master': master, 'title': f'{"Edit" if instance else "Create"} Job Card {config["singular"]}',
        'list_title': config['title'], 'singular': config['singular'], 'form': form,
    })


@login_required
@_superadmin_required
def jobcard_services_by_category(request, category_id):
    services = JobCardService.objects.filter(
        category_id=category_id,
        category__is_deleted=False,
        is_deleted=False,
    ).order_by('name')
    return JsonResponse({
        'services': [{'id': str(service.id), 'name': service.name} for service in services],
    })


@login_required
@_superadmin_required
def jobcard_master_delete(request, master, id):
    config = JOB_CARD_MASTERS.get(master)
    if not config:
        return redirect('dashboard')
    item = get_object_or_404(config['model'], id=id, is_deleted=False)
    if request.method == 'POST':
        if config['dependencies'](item):
            messages.error(request, f'This {config["singular"].lower()} is in use and cannot be deleted.')
        else:
            item.is_deleted = True
            item.updater = request.user
            item.save(update_fields=['is_deleted', 'updater', 'date_updated'])
            messages.success(request, f'Job Card {config["singular"].lower()} deleted.')
    return redirect('jobcard_master_list', master=master)
# ==========================================
# SERVICE MANAGEMENT
# ==========================================

@login_required
def service_type_list(request):
    search = request.GET.get('search', '')
    queryset = ServiceType.objects.filter(is_deleted=False).order_by('-date_added')

    if search:
        queryset = queryset.filter(name__icontains=search)

    paginator = Paginator(queryset, 10)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'service_type/list.html', {
        'page_obj': page_obj,
        'search': search,
        'title': 'Service Categories'
    })

@login_required
def service_type_create(request):
    if request.method == 'POST':
        form = ServiceTypeForm(request.POST)
        if form.is_valid():
            instance = form.save(commit=False)
            instance.auto_id = get_auto_id(ServiceType)
            instance.creator = request.user
            instance.save()
            messages.success(request, 'Service Category created successfully.')
            return redirect('service_type_list')
    else:
        form = ServiceTypeForm()
    
    return render(request, 'service_type/create.html', {
        'form': form,
        'title': 'Create Service Category'
    })

@login_required
def service_type_edit(request, id):
    instance = get_object_or_404(ServiceType, id=id, is_deleted=False)
    if request.method == 'POST':
        form = ServiceTypeForm(request.POST, instance=instance)
        if form.is_valid():
            instance = form.save(commit=False)
            instance.updater = request.user
            instance.save()
            messages.success(request, 'Service Category updated successfully.')
            return redirect('service_type_list')
    else:
        form = ServiceTypeForm(instance=instance)
    
    return render(request, 'service_type/create.html', {
        'form': form,
        'title': 'Edit Service Category'
    })

@login_required
def service_type_delete(request, id):
    instance = get_object_or_404(ServiceType, id=id, is_deleted=False)
    instance.is_deleted = True
    instance.save()
    messages.success(request, 'Service Category deleted successfully.')
    return redirect('service_type_list')


@login_required
def service_list(request):
    search = request.GET.get('search', '')
    category_id = request.GET.get('category', '')
    queryset = Service.objects.filter(is_deleted=False).select_related('service_type').order_by('-date_added')

    categories = ServiceType.objects.filter(is_deleted=False).order_by('name')

    if category_id:
        queryset = queryset.filter(service_type_id=category_id)

    if search:
        queryset = queryset.filter(Q(name__icontains=search) | Q(sac_code__icontains=search))

    paginator = Paginator(queryset, 10)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'service/list.html', {
        'page_obj': page_obj,
        'categories': categories,
        'selected_category_id': category_id,
        'search': search,
        'title': 'Services'
    })

@login_required
def service_create(request):
    if request.method == 'POST':
        form = ServiceForm(request.POST)
        if form.is_valid():
            instance = form.save(commit=False)
            instance.auto_id = get_auto_id(Service)
            instance.creator = request.user
            instance.save()
            messages.success(request, 'Service created successfully.')
            return redirect('service_list')
    else:
        form = ServiceForm()
    
    return render(request, 'service/create.html', {
        'form': form,
        'title': 'Create Service'
    })

@login_required
def service_edit(request, id):
    instance = get_object_or_404(Service, id=id, is_deleted=False)
    if request.method == 'POST':
        form = ServiceForm(request.POST, instance=instance)
        if form.is_valid():
            instance = form.save(commit=False)
            instance.updater = request.user
            instance.save()
            messages.success(request, 'Service updated successfully.')
            return redirect('service_list')
    else:
        form = ServiceForm(instance=instance)
    
    return render(request, 'service/create.html', {
        'form': form,
        'title': 'Edit Service'
    })

@login_required
def service_delete(request, id):
    instance = get_object_or_404(Service, id=id, is_deleted=False)
    instance.is_deleted = True
    instance.save()
    messages.success(request, 'Service deleted successfully.')
    return redirect('service_list')


@login_required
def branch_service_list(request):
    """List view — COMPANY_ADMIN sees all branches of their company; BRANCH_ADMIN sees their branch."""
    role = getattr(getattr(request.user, 'profile', None), 'role', None)
    role_name = role.name if role else None

    search = request.GET.get('search', '')

    if role_name == 'COMPANY_ADMIN':
        company = getattr(request.user.profile, 'company', None)
        if not company:
            messages.error(request, "No company assigned.")
            return redirect('dashboard')
        
        branches = company.branches.filter(is_deleted=False)
        if search:
            branches = branches.filter(name__icontains=search)
            
        data = []
        for b in branches:
            company_enabled_ids = CompanyService.objects.filter(
                company=b.company, is_enabled=True
            ).values_list('service_id', flat=True)
            services = BranchService.objects.filter(
                branch=b,
                service_id__in=company_enabled_ids,
                is_enabled=True,
                is_deleted=False
            ).select_related('service')
            data.append({
                'branch': b,
                'services': services
            })
    else:
        b = getattr(request.user, 'managed_branch', None)
        if not b:
            messages.error(request, "No branch assigned.")
            return redirect('dashboard')
        
        company_enabled_ids = CompanyService.objects.filter(
            company=b.company, is_enabled=True
        ).values_list('service_id', flat=True)
        services = BranchService.objects.filter(
            branch=b,
            service_id__in=company_enabled_ids,
            is_enabled=True,
            is_deleted=False
        ).select_related('service')
        if search and search.lower() not in b.name.lower():
            data = []
        else:
            data = [{'branch': b, 'services': services}]

    return render(request, 'branch/branch_service_list.html', {
        'data': data,
        'search': search,
        'role_name': role_name
    })


@login_required
def company_service_manage(request):
    """COMPANY_ADMIN selects which services are available across their company."""
    company = getattr(getattr(request.user, 'profile', None), 'company', None)
    if not company:
        messages.error(request, "No company assigned.")
        return redirect('dashboard')

    bsc_qs = BranchServiceCategory.objects.filter(branch__company=company, is_deleted=False)
    if bsc_qs.filter(is_enabled=True).exists():
        enabled_category_ids = (
            bsc_qs.filter(is_enabled=True)
            .values_list('service_type_id', flat=True)
            .distinct()
        )
        categories = ServiceType.objects.filter(
            id__in=enabled_category_ids, is_deleted=False
        ).order_by('name')
    elif bsc_qs.exists():
        categories = ServiceType.objects.none()
    else:
        categories = ServiceType.objects.filter(is_deleted=False).order_by('name')

    all_services = (
        Service.objects.filter(service_type__in=categories, is_deleted=False)
        .select_related('service_type')
        .order_by('service_type__name', 'name')
    )
    existing_ids = set(
        CompanyService.objects.filter(company=company, is_enabled=True)
        .values_list('service_id', flat=True)
    )

    if request.method == 'POST':
        selected = request.POST.getlist('services')
        # Disable all, then re-enable selected
        CompanyService.objects.filter(company=company).update(is_enabled=False)
        for service in all_services:
            is_checked = str(service.id) in selected
            obj, created = CompanyService.objects.get_or_create(
                company=company,
                service=service,
                defaults={
                    'auto_id': get_auto_id(CompanyService),
                    'creator': request.user,
                    'is_enabled': is_checked,
                }
            )
            if not created:
                obj.is_enabled = is_checked
                obj.save()

            # Auto-propagate company service enable/disable status to all company branches
            branches = Branch.objects.filter(company=company, is_deleted=False)
            for b in branches:
                bs_obj, bs_created = BranchService.objects.get_or_create(
                    branch=b,
                    service=service,
                    defaults={
                        'auto_id': get_auto_id(BranchService),
                        'creator': request.user,
                        'is_enabled': is_checked,
                    }
                )
                if not bs_created:
                    bs_obj.is_enabled = is_checked
                    bs_obj.save()

                # Automatically enable the service category if the service is enabled
                if is_checked and service.service_type:
                    bsc_obj, bsc_created = BranchServiceCategory.objects.get_or_create(
                        branch=b,
                        service_type=service.service_type,
                        defaults={
                            'auto_id': get_auto_id(BranchServiceCategory),
                            'creator': request.user,
                            'is_enabled': True,
                        }
                    )
                    if not bsc_created and not bsc_obj.is_enabled:
                        bsc_obj.is_enabled = True
                        bsc_obj.save()

        messages.success(request, "Company services updated successfully and synchronized to all branches.")
        return redirect('company_service_manage')

    return render(request, 'branch/company_service_manage.html', {
        'company': company,
        'services': all_services,
        'categories': categories,
        'existing_ids': existing_ids,
        'title': 'Manage Company Services',
    })
    

@login_required
def branch_service_manage(request, branch_id):
    """BRANCH_ADMIN enables services — only from company-allowed services."""
    branch = get_object_or_404(Branch, id=branch_id)

    # Only show services the COMPANY has enabled for this branch's company
    company_enabled_ids = CompanyService.objects.filter(
        company=branch.company, is_enabled=True
    ).values_list('service_id', flat=True)

    services = Service.objects.filter(
        id__in=company_enabled_ids, is_deleted=False
    ).order_by('name')

    existing = BranchService.objects.filter(branch=branch, is_enabled=True)
    existing_service_ids = set(existing.values_list('service_id', flat=True))

    if request.method == 'POST':
        selected_services = request.POST.getlist('services')
        # Only allow selecting from company-enabled services
        BranchService.objects.filter(branch=branch, service_id__in=company_enabled_ids).update(is_enabled=False)

        for service in services:
            is_checked = str(service.id) in selected_services
            obj, created = BranchService.objects.get_or_create(
                branch=branch,
                service=service,
                defaults={
                    'auto_id': get_auto_id(BranchService),
                    'creator': request.user,
                    'is_enabled': is_checked,
                }
            )
            if not created:
                obj.is_enabled = is_checked
                obj.save()

            # Automatically enable the category if this service is enabled
            if is_checked and service.service_type:
                from service_management.models import BranchServiceCategory
                bsc_obj, bsc_created = BranchServiceCategory.objects.get_or_create(
                    branch=branch,
                    service_type=service.service_type,
                    defaults={
                        'auto_id': get_auto_id(BranchServiceCategory),
                        'creator': request.user,
                        'is_enabled': True,
                    }
                )
                if not bsc_created and not bsc_obj.is_enabled:
                    bsc_obj.is_enabled = True
                    bsc_obj.save()

        messages.success(request, "Branch services updated and service categories auto-enabled.")
        return redirect('branch_service_list')

    context = {
        'branch': branch,
        'services': services,
        'existing_service_ids': existing_service_ids,
        'title':'Enable Services'
    }
    return render(request, 'branch/branch_services.html', context)


@login_required
def branch_vehicle_price_list(request):

    # get only logged-in user's branch
    branch = getattr(request.user, 'managed_branch', None)

    if not branch:
        return render(request, 'branch/vehicle_price_list.html', {
            'data': [],
            'branch': None
        })

    data = BranchVehiclePrice.objects.select_related(
        'branch', 'vehicle_type'
    ).filter(branch=branch)

    return render(request, 'branch/vehicle_price_list.html', {
        'data': data,
        'branch': branch
    })
    
    
@login_required
def branch_vehicle_price_create(request, branch_id):
    branch = get_object_or_404(Branch, id=branch_id)
    print("branch",branch)
    vehicle_types = VehicleType.objects.filter(is_active=True)

    existing = BranchVehiclePrice.objects.filter(branch=branch)
    existing_map = {i.vehicle_type_id: i for i in existing}

    if request.method == "POST":
        for vt in vehicle_types:
            price = request.POST.get(f'price_{vt.id}') or 0

            obj, created = BranchVehiclePrice.objects.get_or_create(
                branch=branch,
                vehicle_type=vt,
                defaults={
                    "auto_id": get_auto_id(BranchVehiclePrice),
                    "creator": request.user,
                    "price": price,
                    "is_active": True
                }
            )

            if not created:
                obj.price = price
                obj.is_active = True
                obj.save()

        return redirect('branch_vehicle_price_list')

    return render(request, 'branch/vehicle_price.html', {
        'branch': branch,
        'vehicle_types': vehicle_types,
        'existing_map': existing_map
    })

# @login_required
# def service_vehicle_price_manage(request, branch_id):
#     """
#     Grid UI: rows = enabled ServiceTypes for branch, columns = VehicleTypes.
#     Each cell holds the price for that service x vehicle type.
#     Accessible by both COMPANY_ADMIN and BRANCH_ADMIN.
#     """
#     branch = get_object_or_404(Branch, id=branch_id)
#     role = request.user.profile.role.name if hasattr(request.user, 'profile') and request.user.profile.role else None

#     # Scope guard
#     if role == 'BRANCH_ADMIN':
#         if getattr(request.user, 'managed_branch', None) != branch:
#             messages.error(request, "Access denied.")
#             return redirect('branch_vehicle_price_list')
#     elif role == 'COMPANY_ADMIN':
#         if branch.company != request.user.profile.company:
#             messages.error(request, "Access denied.")
#             return redirect('dashboard')

#     # Enabled ServiceTypes for this branch → then get individual Services under those types
#     enabled_service_type_ids = BranchService.objects.filter(
#         branch=branch, is_enabled=True, is_deleted=False
#     ).values_list('service_id', flat=True)

#     # Individual services belonging to enabled service types
#     services = Service.objects.filter(
#         service_type_id__in=enabled_service_type_ids,
#         is_active=True,
#         is_deleted=False,
#     ).select_related('service_type').order_by('service_type__name', 'name')

#     vehicle_types = VehicleType.objects.filter(is_active=True, is_deleted=False).order_by('name')

#     # Build existing price map: {(service_id, vehicle_type_id): price}
#     existing = ServiceVehicleTypePrice.objects.filter(branch=branch, is_deleted=False)
#     price_map = {(str(p.service_id), str(p.vehicle_type_id)): p.price for p in existing}

#     if request.method == 'POST':
#         for svc in services:
#             for vt in vehicle_types:
#                 field_name = f'price_{svc.id}_{vt.id}'
#                 raw = request.POST.get(field_name, '').strip()
#                 price_val = float(raw) if raw else 0.0

#                 obj, created = ServiceVehicleTypePrice.objects.get_or_create(
#                     branch=branch,
#                     service=svc,
#                     vehicle_type=vt,
#                     defaults={
#                         'auto_id': ServiceVehicleTypePrice.objects.count() + 1,
#                         'creator': request.user,
#                         'price': price_val,
#                         'is_active': True,
#                     }
#                 )
#                 if not created:
#                     obj.price = price_val
#                     obj.is_active = True
#                     obj.save()

#         messages.success(request, "Service pricing saved successfully.")
#         return redirect('service_vehicle_price_manage', branch_id=branch_id)

#     import json
#     # JSON format: {"svc_id__vt_id": "price_value"} for JS to populate inputs
#     price_map_json = json.dumps({
#         f"{sid}__{vid}": str(price)
#         for (sid, vid), price in price_map.items()
#     })

#     return render(request, 'service/service_vehicle_price.html', {
#         'branch': branch,
#         'services': services,
#         'vehicle_types': vehicle_types,
#         'price_map_json': price_map_json,
#         'title': f'Service Pricing - {branch.name}',
#     })
@login_required
def service_vehicle_price_manage(request, branch_id):

    branch = get_object_or_404(Branch, id=branch_id)

    # Role info — used to show branch switcher for COMPANY_ADMIN
    role = getattr(getattr(request.user, 'profile', None), 'role', None)
    role_name = role.name if role else None
    company_branches = []
    if role_name == 'COMPANY_ADMIN':
        company = getattr(request.user.profile, 'company', None)
        if company:
            company_branches = Branch.objects.filter(company=company, is_deleted=False).order_by('name')

    # Only show categories enabled for this branch in BranchServiceCategory
    bsc_qs = BranchServiceCategory.objects.filter(branch=branch, is_deleted=False)
    if bsc_qs.filter(is_enabled=True).exists():
        enabled_category_ids = bsc_qs.filter(is_enabled=True).values_list('service_type_id', flat=True)
        categories = ServiceType.objects.filter(id__in=enabled_category_ids, is_deleted=False).order_by('name')
    else:
        # Fallback if no categories explicitly marked enabled yet: exclude explicitly disabled ones
        disabled_category_ids = bsc_qs.filter(is_enabled=False).values_list('service_type_id', flat=True)
        categories = ServiceType.objects.filter(is_deleted=False).exclude(id__in=disabled_category_ids).order_by('name')

    selected_category_id = request.GET.get('category')
    selected_category = None
    if selected_category_id:
        selected_category = categories.filter(id=selected_category_id).first()

    # Active services belonging to the branch's enabled categories
    if selected_category:
        services_qs = Service.objects.filter(
            service_type=selected_category,
            is_active=True,
            is_deleted=False
        ).select_related('service_type')
    else:
        services_qs = Service.objects.filter(
            service_type__in=categories,
            is_active=True,
            is_deleted=False
        ).select_related('service_type')

    # Exclude any services explicitly disabled for this branch in BranchService
    explicitly_disabled_ids = BranchService.objects.filter(
        branch=branch,
        is_enabled=False,
        is_deleted=False
    ).values_list('service_id', flat=True)
    if explicitly_disabled_ids.exists():
        services_qs = services_qs.exclude(id__in=explicitly_disabled_ids)

    services = services_qs.order_by(
        'service_type__name',
        'name'
    )

    if branch and branch.company:
        created_vt_qs = VehicleType.objects.filter(company=branch.company, is_active=True, is_deleted=False)
        if branch.enabled_vehicle_types.exists():
            enabled_vt_qs = branch.enabled_vehicle_types.filter(is_active=True, is_deleted=False)
        else:
            enabled_vt_qs = VehicleType.objects.filter(company__isnull=True, is_active=True, is_deleted=False)
        vehicle_types = (created_vt_qs | enabled_vt_qs).distinct().order_by('name')
    else:
        vehicle_types = VehicleType.objects.filter(
            company__isnull=True,
            is_active=True,
            is_deleted=False
        ).order_by('name')


    selected_vehicle_type_id = request.GET.get('vehicle_type')

    selected_vehicle_type = None
    vehicle_models = []

    if selected_vehicle_type_id:

        selected_vehicle_type = get_object_or_404(
            VehicleType,
            id=selected_vehicle_type_id
        )

        vehicle_models = VehicleTypeModel.objects.filter(
            vehicle_type=selected_vehicle_type,
            is_active=True,
            is_deleted=False
        )
        if branch.company:
            vehicle_models = vehicle_models.filter(
                Q(company=branch.company) | Q(company__isnull=True)
            ).exclude(disabled_companies=branch.company)
        else:
            vehicle_models = vehicle_models.filter(company__isnull=True)

        if branch.enabled_vehicle_segments.exists():
            vehicle_models = vehicle_models.filter(id__in=branch.enabled_vehicle_segments.values_list('id', flat=True))

        vehicle_models = vehicle_models.order_by('name')

    existing_prices = ServiceVehicleTypePrice.objects.filter(
        branch=branch,
        is_deleted=False
    )

    price_map = {
        f"{obj.service_id}__{obj.vehicle_model_id}": obj.price
        for obj in existing_prices
    }

    if request.method == 'POST':

        for service in services:
            # Auto-ensure CompanyService and BranchService are enabled for priced services
            if branch.company:
                cs_obj, _ = CompanyService.objects.get_or_create(
                    company=branch.company,
                    service=service,
                    defaults={
                        'auto_id': get_auto_id(CompanyService),
                        'creator': request.user,
                        'is_enabled': True,
                    }
                )
                if not cs_obj.is_enabled:
                    cs_obj.is_enabled = True
                    cs_obj.save()

            bs_obj, _ = BranchService.objects.get_or_create(
                branch=branch,
                service=service,
                defaults={
                    'auto_id': get_auto_id(BranchService),
                    'creator': request.user,
                    'is_enabled': True,
                }
            )
            if not bs_obj.is_enabled:
                bs_obj.is_enabled = True
                bs_obj.save()

            for model in vehicle_models:

                field_name = f'price_{service.id}_{model.id}'

                raw = request.POST.get(field_name, '').strip()

                price_value = Decimal(raw) if raw else Decimal('0.00')

                obj, created = ServiceVehicleTypePrice.objects.get_or_create(
                    branch=branch,
                    service=service,
                    vehicle_model=model,
                    defaults={
                        'auto_id': get_auto_id(ServiceVehicleTypePrice),
                        'creator': request.user,
                        'price': price_value,
                        'is_active': True,
                    }
                )

                if not created:
                    obj.price = price_value
                    obj.is_active = True
                    obj.save()

        messages.success(request, "Pricing updated successfully.")
        redirect_url = reverse('service_vehicle_price_manage', kwargs={'branch_id': branch.id})
        params = []
        if selected_category:
            params.append(f"category={selected_category.id}")
        if selected_vehicle_type:
            params.append(f"vehicle_type={selected_vehicle_type.id}")
        if params:
            redirect_url += "?" + "&".join(params)
        return redirect(redirect_url)

    return render(request, 'service/service_vehicle_price.html', {
        'branch': branch,
        'categories': categories,
        'selected_category': selected_category,
        'vehicle_types': vehicle_types,
        'selected_vehicle_type': selected_vehicle_type,
        'vehicle_models': vehicle_models,
        'services': services,
        'price_map': price_map,
        'role_name': role_name,
        'company_branches': company_branches,
    })


@login_required
def service_vehicle_price_redirect(request):
    """For COMPANY_ADMIN: show branch-selection page. For BRANCH_ADMIN: go directly to their branch pricing."""
    role = getattr(getattr(request.user, 'profile', None), 'role', None)
    role_name = role.name if role else None

    if role_name == 'COMPANY_ADMIN':
        company = getattr(request.user.profile, 'company', None)
        if not company:
            messages.error(request, "No company assigned.")
            return redirect('dashboard')
        branches = Branch.objects.filter(company=company, is_deleted=False).order_by('name')
        if not branches.exists():
            messages.error(request, "No branches found for your company.")
            return redirect('dashboard')
        # Render branch-selection page
        return render(request, 'service/select_branch_pricing.html', {
            'branches': branches,
            'title': 'Service Pricing — Select Branch',
        })
    else:
        branch = getattr(request.user, 'managed_branch', None)
        if not branch:
            messages.error(request, "No branch assigned.")
            return redirect('dashboard')
        return redirect('service_vehicle_price_manage', branch_id=branch.id)


@login_required
def smoke_test_price_manage(request, branch_id=None):
    """Manage Smoke Test pricing matrix per Branch (Vehicle Segment x Emission Standard)."""
    user_profile = getattr(request.user, 'profile', None)
    if not user_profile or not user_profile.company:
        messages.error(request, "Permission denied.")
        return redirect('dashboard')

    company = user_profile.company
    role = getattr(user_profile, 'role', None)
    role_name = role.name if role else ''

    branches = Branch.objects.filter(company=company, is_deleted=False).order_by('name')

    if role_name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        branch = request.user.managed_branch
    elif branch_id:
        branch = get_object_or_404(Branch, id=branch_id, company=company, is_deleted=False)
    else:
        branch = branches.first()

    if not branch:
        messages.error(request, "No branch found.")
        return redirect('dashboard')

    # Get Vehicle Segments enabled for branch / company
    segments = VehicleTypeModel.objects.filter(
        is_active=True, is_deleted=False, vehicle_type__is_deleted=False
    ).filter(
        Q(company=company) | Q(company__isnull=True)
    ).exclude(disabled_companies=company).select_related('vehicle_type').order_by('vehicle_type__name', 'name')

    if branch.enabled_vehicle_segments.exists():
        segments = segments.filter(id__in=branch.enabled_vehicle_segments.values_list('id', flat=True))

    # Fuel Type filter
    selected_fuel_type = request.GET.get('fuel_type', '').strip()

    # Get Emission Standards
    emission_standards_qs = EmissionStandard.objects.filter(is_active=True, is_deleted=False)
    if selected_fuel_type:
        emission_standards_qs = emission_standards_qs.filter(Q(fuel_type=selected_fuel_type) | Q(fuel_type='ALL'))

    emission_standards = emission_standards_qs.order_by('fuel_type', 'validity_months', 'name')

    if request.method == 'POST':
        target_fuel = selected_fuel_type if selected_fuel_type else 'ALL'
        for seg in segments:
            for es in emission_standards:
                field_name = f'price_{seg.id}_{es.id}'
                raw_val = request.POST.get(field_name, '').strip()
                if raw_val != '':
                    try:
                        price_val = Decimal(raw_val)
                    except Exception:
                        price_val = Decimal('0.00')

                    stp = SmokeTestPrice.objects.filter(
                        branch=branch,
                        vehicle_model=seg,
                        emission_standard=es,
                        fuel_type=target_fuel
                    ).first()
                    if stp:
                        stp.price = price_val
                        stp.is_active = True
                        stp.is_deleted = False
                        stp.save()
                    else:
                        SmokeTestPrice.objects.create(
                            branch=branch,
                            vehicle_model=seg,
                            emission_standard=es,
                            fuel_type=target_fuel,
                            price=price_val,
                            is_active=True,
                            is_deleted=False,
                            auto_id=get_auto_id(SmokeTestPrice)
                        )
        messages.success(request, f"Smoke test pricing updated successfully for {branch.name}.")
        redirect_url = reverse('smoke_test_price_manage', kwargs={'branch_id': branch.id})
        if selected_fuel_type:
            redirect_url += f"?fuel_type={selected_fuel_type}"
        return redirect(redirect_url)

    # Build existing price map — filter by EXACT fuel_type so prices don't bleed across tabs.
    # If Petrol is selected → show only Petrol-saved prices (not ALL).
    # If Diesel is selected → show only Diesel-saved prices (not ALL).
    # If nothing selected  → show only ALL prices.
    exact_fuel = selected_fuel_type if selected_fuel_type else 'ALL'
    existing_prices = SmokeTestPrice.objects.filter(
        branch=branch, is_deleted=False, fuel_type=exact_fuel
    )

    price_map = {}
    for obj in existing_prices:
        price_map[f"{obj.vehicle_model_id}__{obj.emission_standard_id}"] = float(obj.price)

    context = {
        'title': f"Smoke Test Pricing — {branch.name}",
        'branch': branch,
        'branches': branches,
        'segments': segments,
        'emission_standards': emission_standards,
        'fuel_type_choices': EmissionStandard.FUEL_TYPE_CHOICES,
        'selected_fuel_type': selected_fuel_type,
        'price_map': price_map,
        'role_name': role_name,
    }
    return render(request, 'service/smoke_test_price.html', context)


@login_required
def smoke_test_price_redirect(request):
    """Redirect helper for Smoke Test Pricing."""
    user_profile = getattr(request.user, 'profile', None)
    if user_profile and user_profile.role and user_profile.role.name == 'BRANCH_ADMIN' and hasattr(request.user, 'managed_branch'):
        return redirect('smoke_test_price_manage', branch_id=request.user.managed_branch.id)
    if user_profile and user_profile.company:
        first_branch = Branch.objects.filter(company=user_profile.company, is_deleted=False).first()
        if first_branch:
            return redirect('smoke_test_price_manage', branch_id=first_branch.id)
    messages.error(request, "No branch available.")
    return redirect('dashboard')

