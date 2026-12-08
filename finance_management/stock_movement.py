from datetime import date, datetime
from decimal import Decimal
from django.db.models import Q


def _ts_val(dt_obj):
    if not dt_obj:
        return 0.0
    try:
        return dt_obj.timestamp()
    except Exception:
        return 0.0


def build_stock_movement_report_data(
    company=None,
    branch=None,
    from_date=None,
    to_date=None,
    group_id='',
    sub_group_id='',
    item_type='all',
    movement_filter='all',
    search='',
):
    """Aggregate Stock IN/OUT movements and reconcile Opening & Closing quantities."""
    from client_management.models import Stock, StockTransaction
    from master.models import PurchaseInvoiceItem
    from finance_management.models import InvoiceItem

    today = date.today()
    if not to_date:
        to_date = today
    if not from_date:
        from_date = to_date.replace(day=1)

    stocks_qs = Stock.objects.filter(is_deleted=False).select_related(
        'group', 'sub_group', 'company'
    ).order_by('item_name')

    if company:
        stocks_qs = stocks_qs.filter(Q(company=company) | Q(company__isnull=True))

    if group_id:
        stocks_qs = stocks_qs.filter(group_id=group_id)
    if sub_group_id:
        stocks_qs = stocks_qs.filter(sub_group_id=sub_group_id)

    if item_type == 'trading':
        stocks_qs = stocks_qs.filter(is_trading=True, is_operational=False)
    elif item_type == 'operational':
        stocks_qs = stocks_qs.filter(is_operational=True)

    if search:
        stocks_qs = stocks_qs.filter(
            Q(item_name__icontains=search)
            | Q(brand__icontains=search)
            | Q(product_code__icontains=search)
            | Q(part_number__icontains=search)
            | Q(barcode__icontains=search)
        )

    stocks = list(stocks_qs)
    stock_ids = [s.id for s in stocks]
    stock_map = {s.id: s for s in stocks}

    # Per-item accumulators
    stats = {
        sid: {
            'purchase_in': Decimal('0.00'),
            'other_in': Decimal('0.00'),
            'sales_out': Decimal('0.00'),
            'other_out': Decimal('0.00'),
            'after_net': Decimal('0.00'),
        }
        for sid in stock_ids
    }
    ledger_rows = []

    if stock_ids:
        # 1. Purchase Invoices -> Stock IN
        p_qs = PurchaseInvoiceItem.objects.filter(
            stock_item_id__in=stock_ids,
            is_deleted=False,
            purchase_invoice__is_deleted=False,
            purchase_invoice__invoice_date__gte=from_date,
        ).select_related('purchase_invoice', 'purchase_invoice__branch', 'purchase_invoice__supplier', 'stock_item')
        if company:
            p_qs = p_qs.filter(purchase_invoice__company=company)
        if branch:
            p_qs = p_qs.filter(purchase_invoice__branch=branch)

        for pi in p_qs:
            sid = pi.stock_item_id
            if sid not in stats:
                continue
            qty = Decimal(str(pi.quantity or 0)) * Decimal(str(pi.conversion_count or 1))
            if qty == 0:
                continue
            inv = pi.purchase_invoice
            inv_date = inv.invoice_date
            if inv_date <= to_date:
                stats[sid]['purchase_in'] += qty
                stk = stock_map[sid]
                unit_name = stk.get_unit_display() if hasattr(stk, 'get_unit_display') else (stk.unit or 'Piece')
                rate_val = float(pi.rate or 0)
                amt_val = float(pi.total_including_tax or (qty * Decimal(str(rate_val))))
                ledger_rows.append({
                    'date': inv_date.strftime('%d-%m-%Y'),
                    'iso_date': inv_date.strftime('%Y-%m-%d'),
                    'sort_key': (inv_date.toordinal(), _ts_val(inv.date_added)),
                    'stock_id': str(sid),
                    'item_name': stk.item_name,
                    'product_code': stk.product_code or '',
                    'category': stk.group.name if stk.group else 'General',
                    'unit': unit_name,
                    'direction': 'IN',
                    'source': 'Purchase Invoice',
                    'reference': inv.purchase_inv_number or '-',
                    'party': inv.supplier.name if inv.supplier else '-',
                    'branch_name': inv.branch.name if inv.branch else '-',
                    'qty': float(qty),
                    'rate': rate_val,
                    'amount': amt_val,
                })
            else:
                stats[sid]['after_net'] += qty

        # 2. Sales / Service Invoices -> Stock OUT
        c_qs = InvoiceItem.objects.filter(
            stock_item_id__in=stock_ids,
            is_deleted=False,
            invoice__is_deleted=False,
            invoice__date__gte=from_date,
        ).select_related('invoice', 'invoice__branch', 'invoice__customer', 'stock_item')
        if company:
            c_qs = c_qs.filter(invoice__branch__company=company)
        if branch:
            c_qs = c_qs.filter(invoice__branch=branch)

        for ci in c_qs:
            sid = ci.stock_item_id
            if sid not in stats:
                continue
            qty = Decimal(str(ci.qty or 0))
            if qty == 0:
                continue
            inv = ci.invoice
            inv_date = inv.date
            if inv_date <= to_date:
                stats[sid]['sales_out'] += qty
                stk = stock_map[sid]
                unit_name = stk.get_unit_display() if hasattr(stk, 'get_unit_display') else (stk.unit or 'Piece')
                is_op = bool(ci.is_operational or (stk.is_operational and not stk.is_trading))
                ledger_rows.append({
                    'date': inv_date.strftime('%d-%m-%Y'),
                    'iso_date': inv_date.strftime('%Y-%m-%d'),
                    'sort_key': (inv_date.toordinal(), _ts_val(ci.date_added)),
                    'stock_id': str(sid),
                    'item_name': stk.item_name,
                    'product_code': stk.product_code or '',
                    'category': stk.group.name if stk.group else 'General',
                    'unit': unit_name,
                    'direction': 'OUT',
                    'source': 'Operational Use' if is_op else 'Invoice Sale',
                    'reference': inv.invoice_number or '-',
                    'party': inv.customer.name if inv.customer else '-',
                    'branch_name': inv.branch.name if inv.branch else '-',
                    'qty': float(qty),
                    'rate': float(ci.rate or 0),
                    'amount': float(ci.net_taxable_amount or 0),
                })
            else:
                stats[sid]['after_net'] -= qty

        # 3. Stock Transactions (Opening Stock, Adjustments, Damage, Internal Use, etc.)
        tx_qs = StockTransaction.objects.filter(
            stock_id__in=stock_ids,
            is_deleted=False,
            date_added__date__gte=from_date,
        ).exclude(reason='invoice_sale').select_related('branch', 'creator', 'stock')
        if company:
            tx_qs = tx_qs.filter(Q(company=company) | Q(company__isnull=True))
        if branch:
            tx_qs = tx_qs.filter(branch=branch)

        for tx in tx_qs:
            sid = tx.stock_id
            if sid not in stats or not tx.date_added:
                continue
            qty = Decimal(str(tx.quantity or 0))
            if qty == 0:
                continue
            tx_date = tx.date_added.date()
            is_in = tx.transaction_type == StockTransaction.TYPE_IN
            if tx_date <= to_date:
                if is_in:
                    stats[sid]['other_in'] += qty
                else:
                    stats[sid]['other_out'] += qty
                stk = stock_map[sid]
                unit_name = stk.get_unit_display() if hasattr(stk, 'get_unit_display') else (stk.unit or 'Piece')
                rate_val = float(tx.unit_cost or stk.purchase_rate or 0)
                ledger_rows.append({
                    'date': tx_date.strftime('%d-%m-%Y'),
                    'iso_date': tx_date.strftime('%Y-%m-%d'),
                    'sort_key': (tx_date.toordinal(), _ts_val(tx.date_added)),
                    'stock_id': str(sid),
                    'item_name': stk.item_name,
                    'product_code': stk.product_code or '',
                    'category': stk.group.name if stk.group else 'General',
                    'unit': unit_name,
                    'direction': 'IN' if is_in else 'OUT',
                    'source': tx.get_reason_display(),
                    'reference': tx.reference_number or (tx.notes or '-'),
                    'party': (tx.creator.first_name or tx.creator.username) if tx.creator else '-',
                    'branch_name': tx.branch.name if tx.branch else 'Head Office',
                    'qty': float(qty),
                    'rate': rate_val,
                    'amount': round(float(qty) * rate_val, 2),
                })
            else:
                stats[sid]['after_net'] += qty if is_in else -qty

    is_branch_filtered = branch is not None
    rows = []

    tot_opening = Decimal('0.00')
    tot_purchase_in = Decimal('0.00')
    tot_other_in = Decimal('0.00')
    tot_in = Decimal('0.00')
    tot_sales_out = Decimal('0.00')
    tot_other_out = Decimal('0.00')
    tot_out = Decimal('0.00')
    tot_closing = Decimal('0.00')
    tot_closing_val = Decimal('0.00')
    moved_items_count = 0

    for stk in stocks:
        st = stats[stk.id]
        purchase_in = st['purchase_in']
        other_in = st['other_in']
        total_in = purchase_in + other_in
        sales_out = st['sales_out']
        other_out = st['other_out']
        total_out = sales_out + other_out
        net_change = total_in - total_out

        if movement_filter == 'moved' and total_in == 0 and total_out == 0:
            continue
        if movement_filter == 'in' and total_in == 0:
            continue
        if movement_filter == 'out' and total_out == 0:
            continue

        current_qty = Decimal(str(stk.quantity or 0))
        if is_branch_filtered:
            opening_qty = Decimal('0.00')
            closing_qty = net_change
        else:
            closing_qty = current_qty - st['after_net']
            opening_qty = closing_qty - net_change

        purchase_rate = Decimal(str(stk.purchase_rate or 0))
        closing_val = max(closing_qty, Decimal('0.00')) * purchase_rate

        if total_in > 0 or total_out > 0:
            moved_items_count += 1

        tot_opening += opening_qty
        tot_purchase_in += purchase_in
        tot_other_in += other_in
        tot_in += total_in
        tot_sales_out += sales_out
        tot_other_out += other_out
        tot_out += total_out
        tot_closing += closing_qty
        tot_closing_val += closing_val

        unit_name = stk.get_unit_display() if hasattr(stk, 'get_unit_display') else (stk.unit or 'Piece')
        if stk.is_trading and stk.is_operational:
            u_type = 'Trading & Operational'
        elif stk.is_operational:
            u_type = 'Operational'
        else:
            u_type = 'Trading'

        rows.append({
            'stock_id': str(stk.id),
            'item_name': stk.item_name,
            'product_code': stk.product_code or '',
            'brand': stk.brand or '-',
            'group_name': stk.group.name if stk.group else 'General',
            'sub_group_name': stk.sub_group.name if stk.sub_group else '-',
            'unit': unit_name,
            'usage_type': u_type,
            'opening_qty': float(round(opening_qty, 2)),
            'purchase_in_qty': float(round(purchase_in, 2)),
            'other_in_qty': float(round(other_in, 2)),
            'total_in_qty': float(round(total_in, 2)),
            'sales_out_qty': float(round(sales_out, 2)),
            'other_out_qty': float(round(other_out, 2)),
            'total_out_qty': float(round(total_out, 2)),
            'net_change': float(round(net_change, 2)),
            'closing_qty': float(round(closing_qty, 2)),
            'current_qty': float(round(current_qty, 2)),
            'purchase_rate': float(round(purchase_rate, 2)),
            'closing_value': float(round(closing_val, 2)),
        })

    # Sort ledger newest first, and strip non-JSON sort_key before returning
    ledger_rows.sort(key=lambda r: r['sort_key'], reverse=True)
    for lr in ledger_rows:
        lr.pop('sort_key', None)

    summary = {
        'total_items': len(rows),
        'moved_items': moved_items_count,
        'total_opening_qty': float(round(tot_opening, 2)),
        'total_purchase_in_qty': float(round(tot_purchase_in, 2)),
        'total_other_in_qty': float(round(tot_other_in, 2)),
        'total_in_qty': float(round(tot_in, 2)),
        'total_sales_out_qty': float(round(tot_sales_out, 2)),
        'total_other_out_qty': float(round(tot_other_out, 2)),
        'total_out_qty': float(round(tot_out, 2)),
        'total_net_change': float(round(tot_in - tot_out, 2)),
        'total_closing_qty': float(round(tot_closing, 2)),
        'total_closing_value': float(round(tot_closing_val, 2)),
        'total_transactions': len(ledger_rows),
        'is_branch_filtered': is_branch_filtered,
    }

    return {
        'summary': summary,
        'rows': rows,
        'ledger_rows': ledger_rows,
        'from_date': from_date,
        'to_date': to_date,
    }
