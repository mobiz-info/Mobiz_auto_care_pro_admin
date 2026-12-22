from .models import (
    Booking,
    BookingSettings,
    HolidayCalendar,
    WeeklyOffDay,
    BookingPause
)

def validate_booking(branch, booking_date):
    setting = BookingSettings.objects.filter(
        branch=branch,
        is_deleted=False
    ).first()

    if setting and not setting.is_booking_enabled:
        return False, "Booking disabled for this branch"

    holiday_exists = HolidayCalendar.objects.filter(
        branch=branch,
        holiday_date=booking_date,
        is_deleted=False
    ).exists()

    if holiday_exists:
        return False, "Selected date is a holiday"

    weekday = booking_date.strftime("%A").lower()

    weekly_off = WeeklyOffDay.objects.filter(
        branch=branch,
        day=weekday,
        is_deleted=False
    ).exists()

    if weekly_off:
        return False, "Selected date is weekly off"

    pause_exists = BookingPause.objects.filter(
        branch=branch,
        from_date__lte=booking_date,
        to_date__gte=booking_date,
        is_deleted=False
    ).exists()

    if pause_exists:
        return False, "Booking paused for selected date"

    if setting:
        count = Booking.objects.filter(
            branch=branch,
            booking_date=booking_date,
            is_deleted=False
        ).count()

        if count >= setting.max_booking_per_day:
            return False, "Maximum booking limit reached"

    return True, "Booking available"


def create_reminder_plans_for_invoice(invoice, custom_reminders=None):
    """Create scheduled ReminderPlan entries for an invoice.
    Supports both custom per-customer reminder schedules and default branch rules.
    """
    from booking_management.models import ServiceReminder, ReminderPlan
    from datetime import datetime, timedelta
    from core.functions import get_auto_id
    
    branch = invoice.branch
    if not branch:
        return

    # Handle custom per-customer / per-service reminder schedule if provided
    handled_custom = False
    if custom_reminders and isinstance(custom_reminders, list) and len(custom_reminders) > 0:
        from service_management.models import Service as SvcModel
        from django.db.models import Q

        invoice_items = list(
            invoice.items.select_related('service', 'service__service_type').all()
        )
        default_tmpl = None
        for item in invoice_items:
            s_name_chk = (item.service_name or (item.service.name if item.service else '')).lower()
            cat_slug_chk = item.service.service_type.slug if (item.service and item.service.service_type) else ''
            # Never inherit special auto-reminder templates (smoke test / insurance) as a generic default
            if any(k in s_name_chk or k in cat_slug_chk for k in ('smoke', 'pollution', 'insurance')):
                continue
            if item.service:
                sr = ServiceReminder.objects.filter(branch=branch, service=item.service, is_deleted=False).first()
                if sr and sr.template_name and sr.template_name not in ('smoketest', 'insurancereminder'):
                    default_tmpl = sr.template_name
                    break
                if not default_tmpl and item.service.service_type:
                    sr = ServiceReminder.objects.filter(branch=branch, service__service_type=item.service.service_type, is_deleted=False).first()
                    if sr and sr.template_name and sr.template_name not in ('smoketest', 'insurancereminder'):
                        default_tmpl = sr.template_name
                        break
            if not default_tmpl:
                if 'wheel' in s_name_chk or 'balance' in s_name_chk or 'alignment' in s_name_chk or 'wheel' in cat_slug_chk or 'alignment' in cat_slug_chk:
                    default_tmpl = 'wheelalignment'
                elif 'battery' in s_name_chk or 'battery' in cat_slug_chk:
                    default_tmpl = 'batteryservice'
                elif 'oil' in s_name_chk or 'oil' in cat_slug_chk:
                    default_tmpl = 'oilreminder'

        archived_service_ids = set()
        per_service_counts = {}
        for rem in custom_reminders:
            days = 0
            try:
                days = int(rem.get('days_after') or rem.get('days') or 0)
            except (ValueError, TypeError):
                days = 0
            explicit_date = rem.get('scheduled_date') or rem.get('reminder_date')
            if not explicit_date and days <= 0:
                continue

            sr_obj = None
            svc_obj = None
            rem_svc_id = str(rem.get('service_id') or '').strip()
            rem_svc_name = str(rem.get('service_name') or '').strip()

            if rem_svc_id:
                sr_obj = ServiceReminder.objects.filter(branch=branch, service_id=rem_svc_id, is_deleted=False).first()
                svc_obj = sr_obj.service if sr_obj else SvcModel.objects.filter(id=rem_svc_id).select_related('service_type').first()
            if not svc_obj and rem_svc_name:
                matched_it = next(
                    (
                        it for it in invoice_items
                        if it.service and (
                            (it.service_name or '').strip().lower() == rem_svc_name.lower()
                            or it.service.name.strip().lower() == rem_svc_name.lower()
                        )
                    ),
                    None,
                )
                if matched_it:
                    svc_obj = matched_it.service
            if not sr_obj and svc_obj:
                sr_obj = ServiceReminder.objects.filter(branch=branch, service=svc_obj, is_deleted=False).first()
            if not sr_obj and rem_svc_name:
                sr_obj = ServiceReminder.objects.filter(branch=branch, service__name__iexact=rem_svc_name, is_deleted=False).first()
                if sr_obj and not svc_obj:
                    svc_obj = sr_obj.service

            resolved_service_name = (
                rem_svc_name
                or (svc_obj.name if svc_obj else '')
                or (sr_obj.service.name if (sr_obj and sr_obj.service) else '')
            ).strip()
            s_name = resolved_service_name.lower()
            rem_cat_slug = (svc_obj.service_type.slug if (svc_obj and svc_obj.service_type) else '').lower()
            service_tmpl = sr_obj.template_name if sr_obj and sr_obj.template_name else None
            if not service_tmpl:
                if 'wheel' in s_name or 'balance' in s_name or 'alignment' in s_name or 'wheel' in rem_cat_slug or 'alignment' in rem_cat_slug:
                    service_tmpl = 'wheelalignment'
                elif 'smoke' in s_name or 'pollution' in s_name or 'smoke' in rem_cat_slug:
                    service_tmpl = 'smoketest'
                elif 'battery' in s_name or 'battery' in rem_cat_slug:
                    service_tmpl = 'batteryservice'
                elif 'oil' in s_name or 'oil' in rem_cat_slug:
                    service_tmpl = 'oilreminder'
                elif 'insurance' in s_name or 'insurance' in rem_cat_slug:
                    service_tmpl = 'insurancereminder'

            has_service_context = bool(svc_obj or resolved_service_name)
            tmpl = (
                rem.get('template_name')
                or service_tmpl
                or ('servicesreminder' if has_service_context else default_tmpl)
                or 'servicesreminder'
            ).strip()
            scheduled_date = None
            if explicit_date:
                try:
                    scheduled_date = datetime.strptime(
                        str(explicit_date), '%Y-%m-%d'
                    ).date()
                except (TypeError, ValueError):
                    scheduled_date = None
            if scheduled_date is None:
                scheduled_date = invoice.date + timedelta(days=days)

            if invoice.vehicle and svc_obj and str(svc_obj.id) not in archived_service_ids:
                archived_service_ids.add(str(svc_obj.id))
                ReminderPlan.objects.filter(
                    Q(service=svc_obj) | Q(reminder__service=svc_obj),
                    invoice__vehicle=invoice.vehicle,
                    is_sent=False,
                    is_deleted=False,
                ).exclude(invoice=invoice).update(is_deleted=True)

            count_key = (str(svc_obj.id) if svc_obj else (s_name or 'general'), tmpl)
            per_service_counts[count_key] = per_service_counts.get(count_key, 0) + 1

            ReminderPlan.objects.create(
                branch=branch,
                invoice=invoice,
                reminder=sr_obj,
                service=svc_obj,
                service_name=resolved_service_name or None,
                template_name=tmpl,
                reminder_no=per_service_counts[count_key],
                scheduled_date=scheduled_date,
                auto_id=get_auto_id(ReminderPlan)
            )
        handled_custom = True

    # ── Smoke Test: create ReminderPlans from next_smoke_test_date ──────────────
    # These are independent of custom_reminders and ServiceReminder rules.
    # For each invoice item that is a smoke/pollution test, schedule reminder plans
    # at (next_smoke_test_date - r1_days) and (next_smoke_test_date - r2_days).
    for item in invoice.items.all():
        s_name = (item.service_name or (item.service.name if item.service else '')).lower()
        cat_slug = item.service.service_type.slug if (item.service and item.service.service_type) else ''
        is_smoke_item = 'smoke' in s_name or 'pollution' in s_name or 'smoke' in cat_slug

        if not is_smoke_item:
            continue

        # Resolve next_smoke_test_date from service_detail → vehicle
        next_smoke_date = None
        sd = getattr(item, 'service_detail', None)
        if sd and getattr(sd, 'next_smoke_test_date', None):
            next_smoke_date = sd.next_smoke_test_date
        elif invoice.vehicle and getattr(invoice.vehicle, 'next_smoke_test_date', None):
            next_smoke_date = invoice.vehicle.next_smoke_test_date

        if not next_smoke_date:
            continue

        # Resolve reminder windows from EmissionStandard → defaults (15, 3)
        r1_days, r2_days = 15, 3
        if (invoice.vehicle and
                getattr(invoice.vehicle, 'vehicle_type_model', None) and
                getattr(invoice.vehicle.vehicle_type_model, 'emission_standard', None)):
            es = invoice.vehicle.vehicle_type_model.emission_standard
            r1_days = getattr(es, 'reminder_1_days', 15)
            r2_days = getattr(es, 'reminder_2_days', 3)

        # Archive any older unsent smoke test reminder plans for this vehicle
        if invoice.vehicle:
            ReminderPlan.objects.filter(
                invoice__vehicle=invoice.vehicle,
                template_name='smoketest',
                is_sent=False,
                is_deleted=False
            ).exclude(invoice=invoice).update(is_deleted=True)

        reminder_stages = [
            (1, next_smoke_date - timedelta(days=r1_days)),
            (2, next_smoke_date - timedelta(days=r2_days)),
        ]
        for idx, scheduled_date in reminder_stages:
            # Skip if already exists
            if ReminderPlan.objects.filter(
                invoice=invoice,
                template_name='smoketest',
                reminder_no=idx,
                is_deleted=False
            ).exists():
                continue
            ReminderPlan.objects.create(
                branch=branch,
                invoice=invoice,
                reminder=None,
                service=item.service,
                service_name=(item.service_name or (item.service.name if item.service else '') or None),
                template_name='smoketest',
                reminder_no=idx,
                scheduled_date=scheduled_date,
                auto_id=get_auto_id(ReminderPlan)
            )

    # If custom reminders were already processed (or there were only smoke-test items), we're done
    if handled_custom:
        return
    has_only_smoke = all(
        ('smoke' in (item.service_name or (item.service.name if item.service else '')).lower() or
         'pollution' in (item.service_name or (item.service.name if item.service else '')).lower())
        for item in invoice.items.all()
        if item.service or item.service_name
    ) and invoice.items.filter(service__isnull=False).exists()
    if has_only_smoke and not custom_reminders:
        return

    # NOTE: Custom reminders are fully handled in the first block above (lines 73-132)
    # which correctly reads explicit scheduled_date from the payload and returns early.
    # A duplicate block was removed here to prevent incorrect date computation.

    # Fallback to default branch ServiceReminder rules
    for item in invoice.items.filter(service__isnull=False):
        # Skip smoke test items (already handled above)
        s_name_chk = item.service.name.lower() if item.service else ''
        if 'smoke' in s_name_chk or 'pollution' in s_name_chk:
            continue

        # Auto-archive older unsent ReminderPlans for the SAME vehicle and SAME service
        if invoice.vehicle:
            ReminderPlan.objects.filter(
                invoice__vehicle=invoice.vehicle,
                reminder__service=item.service,
                is_sent=False,
                is_deleted=False
            ).exclude(invoice=invoice).update(is_deleted=True)

        reminder_rules = ServiceReminder.objects.filter(
            branch=branch,
            service=item.service,
            is_deleted=False
        ).order_by('days_after')
        
        if not reminder_rules.exists() and item.service and item.service.service_type:
            reminder_rules = ServiceReminder.objects.filter(
                branch=branch,
                service__service_type=item.service.service_type,
                is_deleted=False
            ).order_by('days_after')
        
        cat_slug_chk = item.service.service_type.slug.lower() if (item.service and item.service.service_type) else ''
        if not reminder_rules.exists() and ('insurance' in s_name_chk or 'insurance' in cat_slug_chk):
            insurance_expiry = getattr(
                getattr(item, 'service_detail', None),
                'insurance_expiry_date',
                None,
            ) or (invoice.date + timedelta(days=365))
            reminder_dates = [
                insurance_expiry - timedelta(days=20),
                insurance_expiry - timedelta(days=1),
            ]
            for idx, scheduled_date in enumerate(reminder_dates, start=1):
                if not ReminderPlan.objects.filter(invoice=invoice, template_name='insurancereminder', reminder_no=idx, is_deleted=False).exists():
                    ReminderPlan.objects.create(
                        branch=branch,
                        invoice=invoice,
                        reminder=None,
                        service=item.service,
                        service_name=(item.service_name or (item.service.name if item.service else '') or None),
                        template_name='insurancereminder',
                        reminder_no=idx,
                        scheduled_date=scheduled_date,
                        auto_id=get_auto_id(ReminderPlan)
                    )

        for idx, rule in enumerate(reminder_rules, start=1):
            scheduled_date = invoice.date + timedelta(days=rule.days_after)
            
            exists = ReminderPlan.objects.filter(
                invoice=invoice,
                reminder=rule,
                is_deleted=False
            ).exists()
            
            if not exists:
                ReminderPlan.objects.create(
                    branch=branch,
                    invoice=invoice,
                    reminder=rule,
                    service=item.service,
                    service_name=(item.service_name or (item.service.name if item.service else '') or None),
                    template_name=rule.template_name or 'servicesreminder',
                    reminder_no=idx,
                    scheduled_date=scheduled_date,
                    auto_id=get_auto_id(ReminderPlan)
                )


def resolve_reminder_plan_context(plan):
    """Resolve the specific service, invoice item, category, and template flags for a ReminderPlan."""
    invoice = plan.invoice
    reminder = plan.reminder
    items = list(invoice.items.select_related('service', 'service__service_type', 'service_detail').all()) if invoice else []

    svc_obj = plan.service or (reminder.service if reminder else None)
    service_name = (
        (plan.service_name or '').strip()
        or (plan.service.name if plan.service else '')
        or (reminder.service.name if (reminder and reminder.service) else '')
    ).strip()
    service_category = ''
    if svc_obj and svc_obj.service_type:
        service_category = svc_obj.service_type.slug or ''

    tmpl_raw = (plan.template_name or (reminder.template_name if reminder else '') or '').strip()
    tmpl_lower = tmpl_raw.lower()

    target_item = None
    if items:
        if svc_obj:
            target_item = next((it for it in items if it.service_id == svc_obj.id), None)
        if not target_item and service_name:
            target_item = next(
                (
                    it for it in items
                    if (it.service_name or '').strip().lower() == service_name.lower()
                    or (it.service and it.service.name.strip().lower() == service_name.lower())
                ),
                None,
            )
        if not target_item and tmpl_lower == 'insurancereminder':
            target_item = next(
                (it for it in items if (
                    (hasattr(it, 'service_detail') and it.service_detail and it.service_detail.service_category in ['auto_insurance', 'insurance'])
                    or (it.service and it.service.service_type and it.service.service_type.slug in ['auto_insurance', 'insurance'])
                    or 'insurance' in (it.service_name or '').lower()
                )),
                None,
            )
        elif not target_item and tmpl_lower == 'smoketest':
            target_item = next(
                (it for it in items if (
                    (hasattr(it, 'service_detail') and it.service_detail and it.service_detail.service_category == 'smoke_test')
                    or (it.service and it.service.service_type and it.service.service_type.slug in ['smoke_test', 'pollution'])
                    or 'smoke' in (it.service_name or '').lower()
                    or 'pollution' in (it.service_name or '').lower()
                )),
                None,
            )
        elif not target_item and tmpl_lower == 'oilreminder':
            target_item = next(
                (it for it in items if (
                    (hasattr(it, 'service_detail') and it.service_detail and it.service_detail.service_category == 'oil_change')
                    or (it.service and it.service.service_type and it.service.service_type.slug == 'oil_change')
                    or 'oil' in (it.service_name or '').lower()
                )),
                None,
            )
        elif not target_item and tmpl_lower in ('wheelalignment', 'wheelbalancing', 'alignmentinvoicemsg'):
            target_item = next(
                (it for it in items if (
                    (hasattr(it, 'service_detail') and it.service_detail and it.service_detail.service_category in ['alignment', 'wheel_balancing', 'wheel_alignment'])
                    or (it.service and it.service.service_type and it.service.service_type.slug in ['wheel_alignment', 'wheel_balancing', 'alignment'])
                    or any(k in (it.service_name or '').lower() for k in ('wheel', 'align', 'balance'))
                )),
                None,
            )
        elif not target_item and tmpl_lower == 'batteryservice':
            target_item = next(
                (it for it in items if (
                    (it.service and it.service.service_type and 'battery' in (it.service.service_type.slug or '').lower())
                    or 'battery' in (it.service_name or '').lower()
                )),
                None,
            )

        # Legacy unattached plan without service or specific template -> fall back to first service item
        if not target_item and not svc_obj and not service_name and tmpl_lower in ('', 'servicesreminder', 'servicereminder', 'reminderservice'):
            target_item = next((it for it in items if it.service_id is not None), None) or items[0]

    if target_item:
        if not service_name:
            service_name = (target_item.service_name or (target_item.service.name if target_item.service else '')).strip()
        if not service_category:
            if hasattr(target_item, 'service_detail') and target_item.service_detail and target_item.service_detail.service_category:
                service_category = target_item.service_detail.service_category
            elif target_item.service and target_item.service.service_type:
                service_category = target_item.service.service_type.slug or ''

    if not service_name or service_name.lower() in ('insurancereminder', 'smoketest', 'oilreminder', 'wheelalignment', 'wheelbalancing', 'batteryservice', 'servicesreminder', 'service reminder', 'reminder'):
        if tmpl_lower == 'insurancereminder':
            service_name = 'Insurance'
            service_category = service_category or 'auto_insurance'
        elif tmpl_lower == 'smoketest':
            service_name = 'Smoke Test'
            service_category = service_category or 'smoke_test'
        elif tmpl_lower == 'oilreminder':
            service_name = 'Oil Change'
            service_category = service_category or 'oil_change'
        elif tmpl_lower in ('wheelalignment', 'wheelbalancing', 'alignmentinvoicemsg'):
            service_name = 'Wheel Alignment'
            service_category = service_category or 'wheel_alignment'
        elif tmpl_lower == 'batteryservice':
            service_name = 'Battery Service'
            service_category = service_category or 'battery_service'
        elif not service_name:
            service_name = 'Service'

    s_name_lower = service_name.lower()
    cat_lower = service_category.lower()

    is_insurance = (tmpl_lower == 'insurancereminder' or 'insurance' in cat_lower or 'insurance' in s_name_lower)
    is_smoke = (not is_insurance) and (tmpl_lower == 'smoketest' or 'smoke' in cat_lower or 'pollution' in cat_lower or 'smoke' in s_name_lower or 'pollution' in s_name_lower)
    is_wheel = (not is_insurance and not is_smoke) and (
        tmpl_lower in ('wheelalignment', 'wheelbalancing', 'alignmentinvoicemsg')
        or cat_lower in ('alignment', 'wheel_alignment', 'wheel_balancing')
        or any(k in s_name_lower for k in ('wheel', 'align', 'balance'))
    )
    is_oil = (not is_insurance and not is_smoke and not is_wheel) and (
        tmpl_lower == 'oilreminder'
        or cat_lower == 'oil_change'
        or 'oil' in s_name_lower
    )
    is_battery = (not is_insurance and not is_smoke and not is_wheel and not is_oil) and (
        tmpl_lower == 'batteryservice'
        or 'battery' in cat_lower
        or 'battery' in s_name_lower
    )

    sd = getattr(target_item, 'service_detail', None) if target_item else None
    next_oil_km = getattr(sd, 'next_oil_change_km', None) if sd else None
    next_alignment_km = getattr(sd, 'next_alignment_km', None) if sd else None
    smoke_due_date = getattr(sd, 'next_smoke_test_date', None) if sd else None
    insurance_expiry = getattr(sd, 'insurance_expiry_date', None) if sd else None

    # Fallback lookup across invoice items only within THIS plan's category
    for it in items:
        it_sd = getattr(it, 'service_detail', None)
        if not it_sd:
            continue
        if is_oil and not next_oil_km and it_sd.next_oil_change_km:
            next_oil_km = it_sd.next_oil_change_km
        if is_wheel and not next_alignment_km and it_sd.next_alignment_km:
            next_alignment_km = it_sd.next_alignment_km
        if is_smoke and not smoke_due_date and it_sd.next_smoke_test_date:
            smoke_due_date = it_sd.next_smoke_test_date
        if is_insurance and not insurance_expiry and getattr(it_sd, 'insurance_expiry_date', None):
            insurance_expiry = it_sd.insurance_expiry_date

    if is_wheel and not next_alignment_km and invoice and invoice.vehicle and invoice.vehicle.next_alignment_km:
        next_alignment_km = invoice.vehicle.next_alignment_km
    if is_smoke and not smoke_due_date and invoice and invoice.vehicle and invoice.vehicle.next_smoke_test_date:
        smoke_due_date = invoice.vehicle.next_smoke_test_date

    return {
        'service_obj': svc_obj,
        'service_name': service_name,
        'service_category': service_category,
        'target_item': target_item,
        'is_oil': is_oil,
        'is_wheel': is_wheel,
        'is_smoke': is_smoke,
        'is_insurance': is_insurance,
        'is_battery': is_battery,
        'next_oil_change_km': next_oil_km,
        'next_alignment_km': str(next_alignment_km) if next_alignment_km else None,
        'smoke_due_date': smoke_due_date,
        'insurance_expiry': insurance_expiry,
    }
