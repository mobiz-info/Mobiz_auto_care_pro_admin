import fcntl
import time
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Count, Q
from django.utils import timezone

from booking_management.api_views import send_whatsapp_simple, send_whatsapp_template
from client_management.models import (
    WhatsAppMessage,
    WhatsAppSetting,
    WishCampaign,
    WishRecipient,
)
from core.functions import get_auto_id

LOCK_FILE_PATH = '/tmp/wash_pilot_wish_worker.lock'


def _is_wawy_send_ok(res):
    """Return (is_ok, error_text) from send_whatsapp_template/simple result."""
    res_str = str(res or '').strip()
    lower = res_str.lower()
    failure_prefixes = ('aborted:', 'urlerror:', 'exception:', 'http error', 'error:')
    failure_tokens = (
        'template or sender not found',
        'invalid username',
        'invalid password',
        'wrong username',
        'timed out',
        'insufficient',
        'not found',
        'failed',
        'unauthorized',
    )
    if lower.startswith(failure_prefixes) or any(tok in lower for tok in failure_tokens):
        return False, (res_str[:400] or 'WhatsApp API send failed')
    return True, ''


class Command(BaseCommand):
    help = (
        'Process queued WishCampaign WhatsApp broadcasts in background using '
        'fair round-robin across active campaigns and a single-instance lock.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--max-messages',
            type=int,
            default=100,
            help='Total max messages to send in this run across all campaigns (default: 100).',
        )
        parser.add_argument(
            '--per-campaign',
            type=int,
            default=10,
            help='Max messages per active campaign per round-robin cycle (default: 10).',
        )
        parser.add_argument(
            '--delay',
            type=float,
            default=0.35,
            help='Seconds to sleep between consecutive Wawy API calls (default: 0.35).',
        )
        parser.add_argument(
            '--campaign-id',
            type=str,
            default='',
            help='Optional specific WishCampaign UUID to process.',
        )

    def handle(self, *args, **options):
        max_messages = max(1, options['max_messages'])
        per_campaign = max(1, options['per_campaign'])
        delay_sec = max(0.0, options['delay'])
        campaign_id = (options['campaign_id'] or '').strip()

        lock_fh = open(LOCK_FILE_PATH, 'w')
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.stdout.write('Another wish worker is already running; exiting.')
            lock_fh.close()
            return

        try:
            self._run_worker(max_messages, per_campaign, delay_sec, campaign_id)
        finally:
            try:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            lock_fh.close()

    def _run_worker(self, max_messages, per_campaign, delay_sec, campaign_id):
        now_ts = timezone.now()
        today = timezone.localdate() if hasattr(timezone, 'localdate') else now_ts.date()

        # Crash/restart recovery: reset stale 'processing' recipients back to 'pending'
        stale_cutoff = now_ts - timedelta(minutes=5)
        WishRecipient.objects.filter(
            status='processing',
            updated_at__lt=stale_cutoff,
        ).update(status='pending')

        campaigns_qs = WishCampaign.objects.filter(
            is_deleted=False,
            status__in=('queued', 'processing'),
        ).select_related('company', 'branch').order_by('date_added')

        if campaign_id:
            campaigns_qs = campaigns_qs.filter(id=campaign_id)

        active_campaigns = list(campaigns_qs)
        if not active_campaigns:
            self.stdout.write('No queued wish campaigns.')
            return

        # Preload active WhatsAppSettings per company (1 query)
        company_ids = {c.company_id for c in active_campaigns}
        wa_settings = {}
        for s in (
            WhatsAppSetting.objects.filter(company_id__in=company_ids, is_deleted=False)
            .exclude(username__isnull=True)
            .exclude(username='')
            .exclude(password__isnull=True)
            .exclude(password='')
        ):
            wa_settings.setdefault(s.company_id, s)

        # Preload today's sent counts per campaign for daily_limit enforcement
        today_sent_map = {}
        for row in (
            WishRecipient.objects.filter(
                campaign__in=active_campaigns,
                status='sent',
                sent_at__date=today,
            )
            .values('campaign_id')
            .annotate(cnt=Count('id'))
        ):
            today_sent_map[row['campaign_id']] = row['cnt']

        total_processed = 0
        touched_campaigns = set()

        # Fair round-robin across active campaigns
        while total_processed < max_messages:
            progressed_this_round = False

            for campaign in list(active_campaigns):
                if total_processed >= max_messages:
                    break

                # Enforce optional daily_limit
                if campaign.daily_limit and campaign.daily_limit > 0:
                    sent_today = today_sent_map.get(campaign.id, 0)
                    remaining_today = campaign.daily_limit - sent_today
                    if remaining_today <= 0:
                        continue
                    batch_limit = min(per_campaign, remaining_today, max_messages - total_processed)
                else:
                    batch_limit = min(per_campaign, max_messages - total_processed)

                setting = wa_settings.get(campaign.company_id)
                if not setting:
                    # Company lost WhatsApp settings — fail remaining pending cleanly
                    WishRecipient.objects.filter(
                        campaign=campaign,
                        status='pending',
                    ).update(
                        status='failed',
                        error_message='WhatsApp API settings not configured for this company.',
                    )
                    touched_campaigns.add(campaign.id)
                    active_campaigns.remove(campaign)
                    continue

                batch = list(
                    WishRecipient.objects.filter(
                        campaign=campaign,
                        status='pending',
                    ).order_by('date_added')[:batch_limit]
                )

                if not batch:
                    touched_campaigns.add(campaign.id)
                    active_campaigns.remove(campaign)
                    continue

                if campaign.status == 'queued':
                    campaign.status = 'processing'
                    campaign.started_at = campaign.started_at or timezone.now()
                    campaign.save(update_fields=['status', 'started_at'])

                progressed_this_round = True
                touched_campaigns.add(campaign.id)

                wawy_tmpl = (campaign.wawy_template_name or '').strip()
                use_template = bool(setting.is_official_api and wawy_tmpl)

                for recipient in batch:
                    recipient.status = 'processing'
                    recipient.attempts += 1
                    recipient.save(update_fields=['status', 'attempts', 'updated_at'])

                    try:
                        if use_template:
                            cust_name = recipient.customer_name or 'Customer'
                            branch_name = recipient.branch_name or (
                                campaign.branch.name if campaign.branch else campaign.company.company_name
                            ) or 'Team'
                            if wawy_tmpl.lower() == 'festivalgreeting':
                                values = [cust_name, campaign.var_2 or 'Festival', branch_name]
                            else:
                                values = [cust_name, campaign.var_2 or '', branch_name]
                            res = send_whatsapp_template(
                                to_number=recipient.phone,
                                template_name=wawy_tmpl,
                                values=values,
                                setting=setting,
                            )
                        else:
                            res = send_whatsapp_simple(
                                to_number=recipient.phone,
                                message=recipient.message,
                                setting=setting,
                            )

                        is_ok, err_msg = _is_wawy_send_ok(res)
                    except Exception as exc:
                        is_ok, err_msg = False, str(exc)[:400]

                    if is_ok:
                        recipient.status = 'sent'
                        recipient.sent_at = timezone.now()
                        recipient.error_message = ''
                        recipient.save(update_fields=['status', 'sent_at', 'error_message', 'updated_at'])
                        today_sent_map[campaign.id] = today_sent_map.get(campaign.id, 0) + 1
                    else:
                        recipient.status = 'failed'
                        recipient.error_message = err_msg
                        recipient.save(update_fields=['status', 'error_message', 'updated_at'])

                    # Log cleanly to WhatsAppMessage using valid model fields only
                    try:
                        WhatsAppMessage.objects.create(
                            company=campaign.company,
                            auto_id=get_auto_id(WhatsAppMessage),
                            recipient_number=recipient.phone,
                            message=recipient.message,
                            status='Sent' if is_ok else 'Failed',
                        )
                    except Exception:
                        pass

                    total_processed += 1
                    if delay_sec > 0 and total_processed < max_messages:
                        time.sleep(delay_sec)

            if not progressed_this_round:
                break

        # Refresh counters & completion status for every touched campaign
        for c_id in touched_campaigns:
            campaign = WishCampaign.objects.filter(id=c_id).first()
            if not campaign:
                continue
            counts = campaign.recipients.aggregate(
                total=Count('id'),
                sent=Count('id', filter=Q(status='sent')),
                failed=Count('id', filter=Q(status='failed')),
                skipped=Count('id', filter=Q(status='skipped')),
                pending=Count('id', filter=Q(status__in=('pending', 'processing'))),
            )
            campaign.total_count = counts['total']
            campaign.sent_count = counts['sent']
            campaign.failed_count = counts['failed']
            campaign.skipped_count = counts['skipped']

            if counts['pending'] == 0:
                if counts['failed'] == 0:
                    campaign.status = 'completed'
                elif counts['sent'] > 0:
                    campaign.status = 'completed_with_errors'
                else:
                    campaign.status = 'failed'
                campaign.completed_at = timezone.now()
            else:
                campaign.status = 'processing'

            campaign.save(update_fields=[
                'total_count', 'sent_count', 'failed_count', 'skipped_count',
                'status', 'completed_at',
            ])

        self.stdout.write(f'Processed {total_processed} wish message(s) across {len(touched_campaigns)} campaign(s).')
