"""Service helpers for fetching Wawy WhatsApp balance and conversation reports."""

from __future__ import annotations

import html as html_lib
import http.cookiejar
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from typing import Any

from django.core.cache import cache
from django.utils import timezone


class WawyClientError(Exception):
    """Raised when Wawy authentication, network request, or parsing fails."""


def _strip_tags(raw_html: str, preserve_breaks: bool = False) -> str:
    text = raw_html or ''
    if preserve_breaks:
        text = re.sub(r'<br\s*/?>', '\n', text, flags=re.I)
    text = re.sub(r'<[^>]+>', ' ' if not preserve_breaks else '', text)
    text = html_lib.unescape(text)
    if preserve_breaks:
        lines = [re.sub(r'[ \t]+', ' ', line).strip() for line in text.splitlines()]
        return '\n'.join(line for line in lines if line)
    return re.sub(r'\s+', ' ', text).strip()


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


def _build_wawy_opener_with_cookie(base_url: str, cookie_name: str | None = None, cookie_value: str | None = None):
    cj = http.cookiejar.CookieJar()
    if cookie_name and cookie_value:
        parsed = urllib.parse.urlparse(base_url)
        domain = parsed.hostname or 'wawy.org'
        ck = http.cookiejar.Cookie(
            version=0,
            name=cookie_name,
            value=cookie_value,
            port=None,
            port_specified=False,
            domain=domain,
            domain_specified=True,
            domain_initial_dot=False,
            path='/',
            path_specified=True,
            secure=(parsed.scheme == 'https'),
            expires=None,
            discard=True,
            comment=None,
            comment_url=None,
            rest={},
        )
        cj.set_cookie(ck)
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = [('User-Agent', 'Mozilla/5.0')]
    return opener, cj


def _is_logged_in_dashboard(dash_html: str) -> bool:
    """Return True if HTML looks like an authenticated Wawy dashboard (not the login page)."""
    low = (dash_html or '').lower()
    return ('my-acc' in low) or ('whatsapp_offl' in low) or ('logout' in low)


def _create_wawy_opener(setting, timeout: int = 8, session_ttl: int = 1800, error_backoff_ttl: int = 180):
    """
    Authenticate against the Wawy portal and return (opener, base_url, dashboard_html).

    Protections against IP bans:
    - Never blindly tries `api_password` when `panel_password` is missing.
    - Reuses cached `PHPSESSID` session cookie for up to 30 min (avoids repeated logins).
    - Caches login/network failures briefly (3 min) to prevent hammering Wawy.
    """
    base_url = _get_wawy_base_url(setting)
    username = (setting.username or '').strip()
    panel_pw = (getattr(setting, 'panel_password', None) or '').strip()

    if not username:
        print('[WAWY] LOGIN SKIPPED: username is empty', flush=True)
        raise WawyClientError('Wawy username is not configured.')

    if not panel_pw:
        print(f'[WAWY] LOGIN SKIPPED user={username!r}: panel_password missing (not trying api_password)', flush=True)
        raise WawyClientError(
            'Please set "Wawy Web Panel Password" in Settings → WhatsApp Settings.'
        )

    session_cache_key = f'wawy_session_{setting.id}_{username}'
    fail_cache_key = f'wawy_login_fail_{setting.id}_{username}'

    # 1. Try reusing cached PHPSESSID session cookie first
    cached_session = cache.get(session_cache_key)
    if isinstance(cached_session, dict) and cached_session.get('name') and cached_session.get('value'):
        try:
            opener, _ = _build_wawy_opener_with_cookie(
                base_url,
                cookie_name=cached_session['name'],
                cookie_value=cached_session['value'],
            )
            t0 = time.monotonic()
            dash_resp = opener.open(f'{base_url}/', timeout=timeout)
            dash_html = dash_resp.read().decode('utf-8', errors='ignore')
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            if _is_logged_in_dashboard(dash_html):
                print(
                    f'[WAWY] SESSION REUSED user={username!r} len={len(dash_html)} time={elapsed_ms}ms',
                    flush=True,
                )
                return opener, base_url, dash_html
            print(f'[WAWY] SESSION EXPIRED user={username!r}; clearing cached cookie', flush=True)
            cache.delete(session_cache_key)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            msg = f'Unable to reach Wawy server: {exc}'
            print(f'[WAWY] NETWORK ERROR (session reuse) {base_url}/ user={username!r}: {type(exc).__name__}: {exc}', flush=True)
            cache.set(fail_cache_key, msg, error_backoff_ttl)
            raise WawyClientError(msg) from exc

    # 2. Avoid repeated failed logins / timeouts within the backoff window
    recent_fail = cache.get(fail_cache_key)
    if recent_fail:
        print(f'[WAWY] LOGIN BACKOFF ACTIVE user={username!r}: {recent_fail}', flush=True)
        raise WawyClientError(recent_fail)

    # 3. Perform a single fresh login with panel_password
    try:
        opener, cj = _build_wawy_opener_with_cookie(base_url)
        login_data = urllib.parse.urlencode({
            'txtUser': username,
            'txtPassword': panel_pw,
            'check': 'ok',
            'forgot': '',
            'login': '',
        }).encode('utf-8')
        t0 = time.monotonic()
        print(f'[WAWY] LOGIN POST {base_url}/ user={username!r} using=panel_password', flush=True)
        resp = opener.open(f'{base_url}/', data=login_data, timeout=timeout)
        status_code = getattr(resp, 'status', None)
        login_html = resp.read().decode('utf-8', errors='ignore')
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        ok = 'login is successfull' in login_html.lower()
        print(
            f'[WAWY] LOGIN RESP status={status_code} ok={ok} len={len(login_html)} time={elapsed_ms}ms',
            flush=True,
        )
        if not ok:
            msg = 'Wawy login failed. Please verify Wawy username & panel password.'
            print(f'[WAWY] LOGIN FAILED user={username!r} (backoff {error_backoff_ttl}s)', flush=True)
            cache.set(fail_cache_key, msg, error_backoff_ttl)
            raise WawyClientError(msg)

        # Save session cookie for reuse across balance & report requests
        for ck in cj:
            if ck.name.upper() == 'PHPSESSID' and ck.value:
                cache.set(session_cache_key, {'name': ck.name, 'value': ck.value}, session_ttl)
                break

        cache.delete(fail_cache_key)

        t1 = time.monotonic()
        dash_resp = opener.open(f'{base_url}/', timeout=timeout)
        dash_html = dash_resp.read().decode('utf-8', errors='ignore')
        print(
            f'[WAWY] DASH GET {base_url}/ status={getattr(dash_resp, "status", None)} len={len(dash_html)} time={int((time.monotonic() - t1) * 1000)}ms',
            flush=True,
        )
        return opener, base_url, dash_html
    except WawyClientError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        msg = f'Unable to reach Wawy server: {exc}'
        print(f'[WAWY] NETWORK ERROR {base_url}/ user={username!r}: {type(exc).__name__}: {exc}', flush=True)
        cache.set(fail_cache_key, msg, error_backoff_ttl)
        raise WawyClientError(msg) from exc


def _parse_balance_from_dashboard(dash_html: str) -> dict[str, Any]:
    """Parse Credit Balance table (whatsapp_offl & other routes) from Wawy dashboard HTML."""
    balances: dict[str, dict[str, str]] = {}
    table_match = re.search(
        r"<table\b[^>]*class=['\"][^'\"]*my-acc[^'\"]*['\"][^>]*>([\s\S]*?)</table>",
        dash_html,
        re.I,
    )
    if not table_match:
        return balances

    tbody_match = re.search(r'<tbody\b[^>]*>([\s\S]*?)</tbody>', table_match.group(1), re.I)
    tbody_html = tbody_match.group(1) if tbody_match else table_match.group(1)

    for row_chunk in re.split(r'<tr\b[^>]*>', tbody_html, flags=re.I):
        tds = re.findall(r'<td\b[^>]*>([\s\S]*?)</td>', row_chunk, flags=re.I)
        if len(tds) >= 2:
            route_key = _strip_tags(tds[0])
            bal_val = _strip_tags(tds[1])
            validity = _strip_tags(tds[2]) if len(tds) >= 3 else ''
            if route_key:
                balances[route_key.lower()] = {
                    'route': route_key,
                    'balance': bal_val,
                    'validity': validity,
                }
    return balances


def fetch_wawy_balance(setting, force_refresh: bool = False, cache_ttl: int = 900) -> dict[str, Any]:
    """Fetch Wawy account WhatsApp credit balance (`whatsapp_offl`) with short caching."""
    if not setting:
        raise WawyClientError('WhatsApp settings are not configured.')

    cache_key = f'wawy_balance_{setting.id}_{setting.username}'
    if not force_refresh:
        cached = cache.get(cache_key)
        if cached:
            print(f'[WAWY] BALANCE CACHE HIT user={setting.username!r} bal={cached.get("whatsapp_balance")!r}', flush=True)
            result = dict(cached)
            result['cached'] = True
            return result
    print(f'[WAWY] BALANCE FETCH START user={setting.username!r} force_refresh={force_refresh}', flush=True)

    opener, base_url, dash_html = _create_wawy_opener(setting)
    balances = _parse_balance_from_dashboard(dash_html)

    wa_entry = balances.get('whatsapp_offl')
    if not wa_entry:
        try:
            bal_html = opener.open(
                f'{base_url}/processes/linkcheck/newviewbalance_l.php',
                data=b'myparams=0',
                timeout=15,
            ).read().decode('utf-8', errors='ignore')
            for label_raw, val_raw in re.findall(
                r"<span\b[^>]*class=['\"][^'\"]*input-group-addon[^'\"]*['\"][^>]*>([\s\S]*?)</span>\s*<input\b[^>]*value=['\"]([^'\"]*)['\"]",
                bal_html,
                re.I,
            ):
                if _strip_tags(label_raw).lower() == 'whatsapp_offl':
                    wa_entry = {
                        'route': 'whatsapp_offl',
                        'balance': html_lib.unescape(val_raw).strip() or '0',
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
    print(f'[WAWY] BALANCE SUCCESS user={setting.username!r} bal={raw_balance!r}', flush=True)
    cache.set(cache_key, payload, cache_ttl)
    return payload


def _parse_wawy_meta_cell(raw_td_html: str) -> tuple[str, str, str]:
    """Extract (direction, rate_usd, delivery_status) from Wawy's 5th table column."""
    text = _strip_tags(raw_td_html, preserve_breaks=True)
    parts = [p.strip() for p in text.splitlines() if p.strip()]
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


def _parse_wawy_conv_rows(conv_html: str) -> list[dict[str, Any]]:
    """Parse Wawy conversation report table safely without third-party HTML parsers."""
    if 'no result found' in conv_html.lower():
        return []

    tbody_match = re.search(r'<tbody\b[^>]*>([\s\S]*)', conv_html, re.I)
    tbody_html = tbody_match.group(1) if tbody_match else conv_html
    tbody_html = re.split(r'</tbody>|</table>', tbody_html, flags=re.I)[0]

    chunks = re.split(r'<tr\b[^>]*>', tbody_html, flags=re.I)
    rows: list[dict[str, Any]] = []

    for chunk in chunks:
        if '<td' not in chunk.lower():
            continue
        tds = re.findall(r'<td\b[^>]*>([\s\S]*?)</td>', chunk, flags=re.I)
        if len(tds) < 5:
            continue

        # Remove "Show this Conversation" anchor from From Number column
        from_clean_html = re.sub(r'<a\b[^>]*>[\s\S]*?</a>', '', tds[0], flags=re.I)
        from_number = _strip_tags(from_clean_html)
        to_number = _strip_tags(tds[1])
        message = _strip_tags(tds[2], preserve_breaks=True)
        sent_at = _strip_tags(tds[3])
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
        t0 = time.monotonic()
        print(f'[WAWY] CONV POST {base_url}/processes/linkcheck/wa_conv_dlr_l.php {from_str} -> {to_str}', flush=True)
        conv_html = opener.open(
            f'{base_url}/processes/linkcheck/wa_conv_dlr_l.php',
            data=post_data,
            timeout=25,
        ).read().decode('utf-8', errors='ignore')
        print(f'[WAWY] CONV RESP len={len(conv_html)} time={int((time.monotonic() - t0) * 1000)}ms', flush=True)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f'[WAWY] CONV ERROR: {type(exc).__name__}: {exc}', flush=True)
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


def get_wawy_balance_payload_for_user(
    user,
    company_id: str | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Return normalized Wawy balance JSON payload for web & mobile API endpoints."""
    setting = get_user_whatsapp_setting(user, company_id=company_id)
    if not setting:
        return {
            'success': False,
            'configured': False,
            'message': 'WhatsApp settings are not configured for this account.',
        }
    try:
        data = fetch_wawy_balance(setting, force_refresh=force_refresh)
        data['configured'] = True
        return data
    except WawyClientError as exc:
        return {
            'success': False,
            'configured': True,
            'username': setting.username,
            'message': str(exc),
        }
    except Exception as exc:
        return {
            'success': False,
            'configured': True,
            'username': setting.username,
            'message': f'Unexpected error fetching Wawy balance: {exc}',
        }


def _extract_label_val(raw_html: str, label: str) -> str:
    m = re.search(
        rf'<b>\s*{re.escape(label)}\s*:?\s*</b>\s*([^<\r\n]+)',
        raw_html,
        re.I,
    )
    return html_lib.unescape(m.group(1)).strip() if m else ''


def _parse_wawy_notify_meta(notify_html: str) -> dict[str, Any]:
    """Parse Total Count, Total Credit, Wawy balance, and pagination total pages."""
    count_m = re.search(
        r"Total\s*Count\s*:\s*<span[^>]*>\s*<b>\s*(\d+)\s*</b>",
        notify_html,
        re.I,
    )
    credit_m = re.search(
        r"Total\s*Credit\s*:\s*<span[^>]*>\s*<b>\s*(\d+)\s*</b>",
        notify_html,
        re.I,
    )
    bal_m = re.search(
        r"Your\s+Whatsapp\s+Official\s+Balance\s+is\s*([^\r\n<]+)",
        notify_html,
        re.I,
    )
    page_nums = [
        int(n) for n in re.findall(r"pagination_all\(\s*(\d+)\s*,\s*'wa_notify_dlr'", notify_html, re.I)
    ]
    total_count = int(count_m.group(1)) if count_m else 0
    total_credit = int(credit_m.group(1)) if credit_m else total_count
    wawy_pages = max(page_nums) if page_nums else (1 if total_count > 0 else 0)
    if total_count > 0 and wawy_pages < ((total_count + 9) // 10):
        wawy_pages = max(wawy_pages, (total_count + 9) // 10)
    return {
        'total_count': total_count,
        'total_credit': total_credit,
        'wawy_balance': bal_m.group(1).strip() if bal_m else '',
        'wawy_total_pages': wawy_pages,
    }


def _parse_wawy_notify_rows(notify_html: str) -> list[dict[str, Any]]:
    """Parse Wawy Notification Report table (`wa_notify_dlr_l.php`)."""
    if 'no result found' in notify_html.lower():
        return []

    tbody_match = re.search(r'<tbody\b[^>]*>([\s\S]*)', notify_html, re.I)
    tbody_html = tbody_match.group(1) if tbody_match else notify_html
    tbody_html = re.split(r'</tbody>|</table>', tbody_html, flags=re.I)[0]

    rows: list[dict[str, Any]] = []
    for chunk in re.split(r'<tr\b[^>]*>', tbody_html, flags=re.I):
        if '<td' not in chunk.lower():
            continue
        tds = re.findall(r'<td\b[^>]*>([\s\S]*?)</td>', chunk, flags=re.I)
        if len(tds) < 5:
            continue

        try:
            msg_count = int(_strip_tags(tds[0]) or 1)
        except ValueError:
            msg_count = 1

        rate_raw = _strip_tags(tds[1]) or '0'
        try:
            rate_usd = float(rate_raw)
        except ValueError:
            rate_usd = 0.0

        msg_td = tds[2]
        doc_match = re.search(
            r"<a\b[^>]*href=['\"]([^'\"]+)['\"][^>]*>\s*View\s*Document\s*</a>",
            msg_td,
            re.I,
        )
        document_url = html_lib.unescape(doc_match.group(1)).strip() if doc_match else ''

        template_name = _extract_label_val(msg_td, 'Template Name')
        category_type = _extract_label_val(msg_td, 'Type')
        sent_type = _extract_label_val(msg_td, 'Sent Type')
        message_type = _extract_label_val(msg_td, 'Message Type')
        track_id = _extract_label_val(msg_td, 'Track Id')
        sender_id = _extract_label_val(msg_td, 'SenderID')

        body_html = re.split(r'<b>\s*Template\s+Name', msg_td, maxsplit=1, flags=re.I)[0]
        body_html = re.sub(
            r"<a\b[^>]*>\s*View\s*Document\s*</a>",
            '',
            body_html,
            flags=re.I,
        )
        message_body = _strip_tags(body_html, preserve_breaks=True)

        time_parts = [p.strip() for p in _strip_tags(tds[3], preserve_breaks=True).splitlines() if p.strip()]
        sent_at = time_parts[0] if time_parts else ''
        submit_status = time_parts[1] if len(time_parts) > 1 else 'Submitted'

        epoch_m = re.search(r"time=(\d+)", tds[4], re.I)
        time_epoch = epoch_m.group(1) if epoch_m else ''

        rows.append({
            'count': msg_count,
            'rate_usd': rate_usd,
            'rate_usd_display': rate_raw,
            'message': message_body,
            'document_url': document_url,
            'template_name': template_name,
            'category_type': category_type,
            'sent_type': sent_type,
            'message_type': message_type,
            'track_id': track_id,
            'sender_id': sender_id,
            'sent_at': sent_at,
            'submit_status': submit_status,
            'time_epoch': time_epoch,
        })
    return rows


def fetch_wawy_notification_report(
    setting,
    from_date: date,
    to_date: date,
    page: int = 1,
    wawy_pages_per_view: int = 2,
    scan_max_wawy_pages: int | None = None,
) -> dict[str, Any]:
    """Fetch WhatsApp Notification Report (`wa_notify_dlr_l.php`) rows & summary from Wawy."""
    if not setting:
        raise WawyClientError('WhatsApp settings are not configured.')

    opener, base_url, _ = _create_wawy_opener(setting, timeout=20)
    from_str = f'{from_date.strftime("%d %B %Y")} 12:01 AM'
    to_str = f'{to_date.strftime("%d %B %Y")} 11:59 PM'

    def _fetch_wawy_page(w_page: int) -> str:
        payload = {
            'from_date': from_str,
            'to_date': to_str,
            'from_link': 'filter',
        }
        if w_page > 1:
            payload['page'] = str(w_page)
        encoded = urllib.parse.urlencode(payload).encode('utf-8')
        try:
            t0 = time.monotonic()
            print(f'[WAWY] NOTIFY POST {base_url}/processes/linkcheck/wa_notify_dlr_l.php page={w_page} {from_str} -> {to_str}', flush=True)
            notify_html = opener.open(
                f'{base_url}/processes/linkcheck/wa_notify_dlr_l.php',
                data=encoded,
                timeout=25,
            ).read().decode('utf-8', errors='ignore')
            print(f'[WAWY] NOTIFY RESP page={w_page} len={len(notify_html)} time={int((time.monotonic() - t0) * 1000)}ms', flush=True)
            return notify_html
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f'[WAWY] NOTIFY ERROR page={w_page}: {type(exc).__name__}: {exc}', flush=True)
            raise WawyClientError(f'Failed to load Wawy notification report: {exc}') from exc

    all_rows: list[dict[str, Any]] = []
    meta: dict[str, Any] = {
        'total_count': 0,
        'total_credit': 0,
        'wawy_balance': '',
        'wawy_total_pages': 0,
    }

    if scan_max_wawy_pages:
        first_html = _fetch_wawy_page(1)
        meta = _parse_wawy_notify_meta(first_html)
        all_rows.extend(_parse_wawy_notify_rows(first_html))
        limit = min(meta['wawy_total_pages'] or 1, scan_max_wawy_pages)
        for wp in range(2, limit + 1):
            all_rows.extend(_parse_wawy_notify_rows(_fetch_wawy_page(wp)))
        total_web_pages = 1
    else:
        page = max(1, page)
        start_wp = ((page - 1) * wawy_pages_per_view) + 1
        first_html = _fetch_wawy_page(start_wp)
        meta = _parse_wawy_notify_meta(first_html)
        all_rows.extend(_parse_wawy_notify_rows(first_html))

        max_wp = meta['wawy_total_pages'] or 1
        for offset in range(1, wawy_pages_per_view):
            wp = start_wp + offset
            if wp > max_wp:
                break
            all_rows.extend(_parse_wawy_notify_rows(_fetch_wawy_page(wp)))

        total_web_pages = max(1, (max_wp + wawy_pages_per_view - 1) // wawy_pages_per_view)

    cutoff_60d = timezone.localdate() - timedelta(days=60)
    exceeds_60_days = from_date < cutoff_60d

    return {
        'rows': all_rows,
        'summary': {
            'total_count': meta['total_count'],
            'total_credit': meta['total_credit'],
            'wawy_balance': meta['wawy_balance'],
            'wawy_total_pages': meta['wawy_total_pages'],
            'total_web_pages': total_web_pages,
            'loaded_rows': len(all_rows),
            'loaded_cost_usd': round(sum(r['rate_usd'] for r in all_rows), 4),
            'exceeds_60_days': exceeds_60_days,
        },
    }


def fetch_wawy_notification_dlr(
    setting,
    track_id: str,
    time_epoch: str,
    from_date: date,
    to_date: date,
) -> dict[str, Any]:
    """Fetch per-recipient delivery status (`wadisplaydlr_l.php`) for a Wawy notification track_id."""
    if not setting:
        raise WawyClientError('WhatsApp settings are not configured.')

    opener, base_url, _ = _create_wawy_opener(setting, timeout=15)
    from_str = f'{from_date.strftime("%d %B %Y")} 12:01 AM'
    to_str = f'{to_date.strftime("%d %B %Y")} 11:59 PM'
    post_data = urllib.parse.urlencode({
        'time': str(time_epoch or ''),
        'from_date': from_str,
        'to_date': to_str,
        'from_link': 'filter',
        'page_sent': '',
        'track_id': str(track_id or ''),
    }).encode('utf-8')

    try:
        dlr_html = opener.open(
            f'{base_url}/processes/linkcheck/wadisplaydlr_l.php',
            data=post_data,
            timeout=20,
        ).read().decode('utf-8', errors='ignore')
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise WawyClientError(f'Failed to load delivery details: {exc}') from exc

    delivered_m = re.search(r'Delivered/Read\s*</b>\s*:\s*(\d+)', dlr_html, re.I)
    delivered_read_count = int(delivered_m.group(1)) if delivered_m else 0

    recipients: list[dict[str, str]] = []
    tbody_match = re.search(r'<tbody\b[^>]*>([\s\S]*)', dlr_html, re.I)
    if tbody_match:
        tbody_html = re.split(r'</tbody>|</table>', tbody_match.group(1), flags=re.I)[0]
        for chunk in re.split(r'<tr\b[^>]*>', tbody_html, flags=re.I):
            tds = re.findall(r'<td\b[^>]*>([\s\S]*?)</td>', chunk, flags=re.I)
            if len(tds) >= 2:
                recipients.append({
                    'number': _strip_tags(tds[0]),
                    'status': _strip_tags(tds[1]),
                    'button_value': _strip_tags(tds[2]) if len(tds) > 2 else 'NA',
                    'reason': _strip_tags(tds[3]) if len(tds) > 3 else '',
                })

    return {
        'success': True,
        'track_id': track_id,
        'delivered_read_count': delivered_read_count,
        'recipients': recipients,
    }
