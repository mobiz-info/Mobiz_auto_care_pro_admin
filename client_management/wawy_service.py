"""Service helpers for fetching Wawy WhatsApp balance and conversation reports."""

from __future__ import annotations

import http.cookiejar
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from typing import Any

from bs4 import BeautifulSoup
from django.core.cache import cache
from django.utils import timezone


class WawyClientError(Exception):
    """Raised when Wawy authentication, network request, or parsing fails."""


def get_user_whatsapp_setting(user, company_id: str | None = None):
    """Return the active WhatsAppSetting with credentials for the user's company scope."""
    from client_management.models import Client, WhatsAppSetting

    if not user or not getattr(user, 'is_authenticated', False):
        return None

    company = None
    if getattr(user, 'is_superuser', False):
        if company_id:
            company = Client.objects.filter(id=company_id, is_deleted=False).first()
    else:
        profile = getattr(user, 'profile', None)
        role_name = getattr(getattr(profile, 'role', None), 'name', None)
        if role_name == 'BRANCH_ADMIN':
            branch = getattr(user, 'managed_branch', None)
            company = getattr(branch, 'company', None) or getattr(profile, 'company', None)
        elif profile:
            company = getattr(profile, 'company', None)

    if not company:
        return None

    return (
        WhatsAppSetting.objects.filter(company=company, is_deleted=False)
        .exclude(username__isnull=True)
        .exclude(username='')
        .exclude(password__isnull=True)
        .exclude(password='')
        .select_related('company')
        .first()
    )


def _get_wawy_base_url(setting) -> str:
    raw = (getattr(setting, 'url', None) or '').strip()
    if raw:
        parsed = urllib.parse.urlparse(raw)
        if parsed.scheme and parsed.netloc:
            return f'{parsed.scheme}://{parsed.netloc}'
    return 'http://wawy.org'


def _create_wawy_opener(setting, timeout: int = 15):
    """Authenticate against the Wawy portal and return (opener, base_url, dashboard_html)."""
    base_url = _get_wawy_base_url(setting)
    candidate_passwords = []
    panel_pw = (getattr(setting, 'panel_password', None) or '').strip()
    api_pw = (getattr(setting, 'password', None) or '').strip()
    if panel_pw:
        candidate_passwords.append(panel_pw)
    if api_pw and api_pw not in candidate_passwords:
        candidate_passwords.append(api_pw)

    if not candidate_passwords:
        raise WawyClientError('Wawy login password is not configured.')

    try:
        for pwd in candidate_passwords:
            cj = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
            opener.addheaders = [('User-Agent', 'Mozilla/5.0')]
            opener.open(f'{base_url}/', timeout=timeout).read()
            login_data = urllib.parse.urlencode({
                'txtUser': (setting.username or '').strip(),
                'txtPassword': pwd,
                'check': 'ok',
                'forgot': '',
                'login': '',
            }).encode('utf-8')
            login_html = opener.open(f'{base_url}/', data=login_data, timeout=timeout).read().decode(
                'utf-8', errors='ignore'
            )
            if 'login is successfull' in login_html.lower():
                dash_html = opener.open(f'{base_url}/', timeout=timeout).read().decode(
                    'utf-8', errors='ignore'
                )
                return opener, base_url, dash_html

        if not panel_pw:
            raise WawyClientError(
                'Wawy web panel login failed with API password. Please set "Wawy Web Panel Password" in Settings → WhatsApp Settings.'
            )
        raise WawyClientError('Wawy login failed. Please verify Wawy username & panel password.')
    except WawyClientError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise WawyClientError(f'Unable to reach Wawy server: {exc}') from exc


def _parse_balance_from_dashboard(dash_html: str) -> dict[str, Any]:
    """Parse Credit Balance table (whatsapp_offl & other routes) from Wawy dashboard HTML."""
    balances: dict[str, dict[str, str]] = {}
    soup = BeautifulSoup(dash_html, 'html.parser')
    table = soup.select_one('table.my-acc')
    if table:
        for row in table.select('tbody tr'):
            cells = [c.get_text(' ', strip=True) for c in row.find_all('td')]
            if len(cells) >= 2:
                route_key = cells[0].strip()
                bal_val = cells[1].strip()
                validity = cells[2].strip() if len(cells) >= 3 else ''
                balances[route_key.lower()] = {
                    'route': route_key,
                    'balance': bal_val,
                    'validity': validity,
                }
    return balances


def fetch_wawy_balance(setting, force_refresh: bool = False, cache_ttl: int = 300) -> dict[str, Any]:
    """Fetch Wawy account WhatsApp credit balance (`whatsapp_offl`) with short caching."""
    if not setting:
        raise WawyClientError('WhatsApp settings are not configured.')

    cache_key = f'wawy_balance_{setting.id}_{setting.username}'
    if not force_refresh:
        cached = cache.get(cache_key)
        if cached:
            result = dict(cached)
            result['cached'] = True
            return result

    opener, base_url, dash_html = _create_wawy_opener(setting)
    balances = _parse_balance_from_dashboard(dash_html)

    wa_entry = balances.get('whatsapp_offl')
    if not wa_entry:
        # Fallback: inspect detailed balance view
        try:
            bal_html = opener.open(
                f'{base_url}/processes/linkcheck/newviewbalance_l.php',
                data=b'myparams=0',
                timeout=15,
            ).read().decode('utf-8', errors='ignore')
            soup = BeautifulSoup(bal_html, 'html.parser')
            for grp in soup.select('.input-group'):
                addon = grp.select_one('.input-group-addon')
                inp = grp.select_one('input')
                if addon and inp and addon.get_text(strip=True).lower() == 'whatsapp_offl':
                    wa_entry = {
                        'route': 'whatsapp_offl',
                        'balance': (inp.get('value') or '0').strip(),
                        'validity': 'UL',
                    }
                    break
        except Exception:
            pass

    if not wa_entry:
        raise WawyClientError('WhatsApp balance (whatsapp_offl) was not found in Wawy response.')

    raw_balance = wa_entry['balance']
    num_match = re.search(r'-?\d+(?:\.\d+)?', raw_balance.replace(',', ''))
    amount = num_match.group(0) if num_match else '0'
    currency = '$' if '$' in raw_balance else ('€' if '€' in raw_balance else '')

    payload = {
        'success': True,
        'whatsapp_balance': raw_balance,
        'amount': amount,
        'currency': currency,
        'validity': wa_entry.get('validity') or 'UL',
        'username': setting.username,
        'company_name': setting.company.company_name if getattr(setting, 'company', None) else '',
        'fetched_at': timezone.localtime(timezone.now()).strftime('%d %b %Y, %I:%M %p'),
        'cached': False,
    }
    cache.set(cache_key, payload, cache_ttl)
    return payload


def _parse_wawy_meta_cell(cell_soup) -> tuple[str, str, str]:
    """Extract (direction, rate_usd, delivery_status) from Wawy's 5th table column."""
    parts = [p.strip() for p in cell_soup.get_text('\n', strip=True).split('\n') if p.strip()]
    first = parts[0] if parts else ''
    direction = 'Incoming' if 'incoming' in first.lower() else 'Outgoing'

    rate_usd = '0'
    status = 'Received' if direction == 'Incoming' else '-'

    for token in parts[1:]:
        cleaned = token.strip('() ').strip()
        if not cleaned:
            continue
        if re.fullmatch(r'-?\d+(?:\.\d+)?', cleaned):
            rate_usd = cleaned
        else:
            status = cleaned

    return direction, rate_usd, status


def _parse_wawy_conv_rows(html: str) -> list[dict[str, Any]]:
    """Parse Wawy conversation report table safely even when </tr> closing tags are omitted."""
    if 'no result found' in html.lower():
        return []

    tbody_match = re.search(r'<tbody\b[^>]*>([\s\S]*)', html, re.I)
    tbody_html = tbody_match.group(1) if tbody_match else html
    tbody_html = re.split(r'</tbody>|</table>', tbody_html, flags=re.I)[0]

    chunks = re.split(r'<tr\b[^>]*>', tbody_html, flags=re.I)
    rows: list[dict[str, Any]] = []

    for chunk in chunks:
        if '<td' not in chunk.lower():
            continue
        row_soup = BeautifulSoup(f'<tr>{chunk}</tr>', 'html.parser')
        tds = row_soup.find_all('td')
        if len(tds) < 5:
            continue

        # Remove "Show this Conversation" anchor from From Number column
        from_td = tds[0]
        for anchor in from_td.find_all('a'):
            anchor.decompose()
        from_number = from_td.get_text(' ', strip=True)
        to_number = tds[1].get_text(' ', strip=True)
        message = tds[2].get_text('\n', strip=True)
        sent_at = tds[3].get_text(' ', strip=True)
        direction, rate_usd, delivery_status = _parse_wawy_meta_cell(tds[4])

        rows.append({
            'from_number': from_number,
            'to_number': to_number,
            'message': message,
            'sent_at': sent_at,
            'direction': direction,
            'rate_usd': float(rate_usd),
            'rate_usd_display': rate_usd,
            'status': delivery_status,
        })

    return rows


def fetch_wawy_conversation_report(
    setting,
    from_date: date,
    to_date: date,
) -> dict[str, Any]:
    """Fetch WhatsApp Conversation Report rows & summary from Wawy for a date range."""
    if not setting:
        raise WawyClientError('WhatsApp settings are not configured.')

    opener, base_url, _ = _create_wawy_opener(setting, timeout=20)
    from_str = f'{from_date.strftime("%d %B %Y")} 12:01 AM'
    to_str = f'{to_date.strftime("%d %B %Y")} 11:59 PM'

    post_data = urllib.parse.urlencode({
        'from_date': from_str,
        'to_date': to_str,
        'from_link': 'filter',
    }).encode('utf-8')

    try:
        conv_html = opener.open(
            f'{base_url}/processes/linkcheck/wa_conv_dlr_l.php',
            data=post_data,
            timeout=25,
        ).read().decode('utf-8', errors='ignore')
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise WawyClientError(f'Failed to load Wawy conversation report: {exc}') from exc

    rows = _parse_wawy_conv_rows(conv_html)

    incoming_count = sum(1 for r in rows if r['direction'] == 'Incoming')
    outgoing_count = sum(1 for r in rows if r['direction'] == 'Outgoing')
    delivered_count = sum(
        1 for r in rows
        if r['direction'] == 'Outgoing' and r['status'].lower() in ('delivered', 'read', 'sent')
    )
    failed_count = sum(
        1 for r in rows
        if r['direction'] == 'Outgoing' and r['status'].lower() == 'failed'
    )
    total_cost_usd = round(sum(r['rate_usd'] for r in rows), 4)

    cutoff_30d = timezone.localdate() - timedelta(days=30)
    exceeds_30_days = from_date < cutoff_30d

    return {
        'rows': rows,
        'summary': {
            'total_messages': len(rows),
            'incoming_count': incoming_count,
            'outgoing_count': outgoing_count,
            'delivered_count': delivered_count,
            'failed_count': failed_count,
            'total_cost_usd': total_cost_usd,
            'exceeds_30_days': exceeds_30_days,
        },
    }
