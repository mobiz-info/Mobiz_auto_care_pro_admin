from django.db import models
from django.utils import timezone
from core.models import BaseModel
from client_management.models import Customer, CustomerVehicle, Branch
from service_management.models import Service

class Invoice(BaseModel):
    invoice_number = models.CharField(max_length=50, unique=True)
    date = models.DateField(auto_now_add=True)
    
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='invoices')
    vehicle = models.ForeignKey(CustomerVehicle, on_delete=models.SET_NULL, null=True, blank=True, related_name='invoices')
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='invoices')
    is_direct_sale = models.BooleanField(default=False, help_text="True if counter/direct product sale without vehicle")
    job_card = models.OneToOneField(
        'booking_management.JobCard', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='invoice',
    )
    scheme = models.ForeignKey('client_management.Scheme', on_delete=models.SET_NULL, null=True, blank=True, related_name='invoices')
    assigned_staffs = models.ManyToManyField('client_management.Staff', blank=True, related_name='assigned_invoices')
    
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    amount_collected = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    credit_note_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    invoice_type = models.CharField(
        max_length=20, 
        choices=[('cashinvoice', 'Cash Invoice'), ('creditinvoice', 'Credit Invoice')], 
        default='cashinvoice'
    )
    
    remarks = models.TextField(blank=True, null=True)
    show_warranty_in_pdf = models.BooleanField(default=False, help_text="Include Warranty & Free Top-Up details in invoice PDF")
    supervisor_signature = models.ImageField(
        upload_to='invoice_signatures/supervisor/',
        blank=True,
        null=True,
        help_text="Supervisor signature captured from app"
    )
    customer_signature = models.ImageField(
        upload_to='invoice_signatures/customer/',
        blank=True,
        null=True,
        help_text="Customer signature captured from app"
    )
    
    def __str__(self):
        return f"INV-{self.invoice_number} - {self.customer.name}"

class InvoiceItem(BaseModel):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name='items')
    service = models.ForeignKey(Service, on_delete=models.SET_NULL, null=True, blank=True)
    service_name = models.CharField(max_length=150)
    extra = models.ForeignKey('client_management.Extra', on_delete=models.SET_NULL, null=True, blank=True)
    stock_item = models.ForeignKey('client_management.Stock', on_delete=models.SET_NULL, null=True, blank=True)
    qty = models.DecimalField(max_digits=10, decimal_places=2, default=1.00)
    rate = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    discount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)  # per-item scheme/manual discount
    net_taxable_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    is_operational = models.BooleanField(default=False, help_text="True if stock item was consumed operationally (0 rate)")
    apply_tax = models.BooleanField(default=True, help_text="Whether invoice tax applies to this line item")
    tax_mode = models.CharField(
        max_length=20,
        choices=[('none', 'No Tax'), ('exclusive', 'Tax Exclusive'), ('inclusive', 'Tax Inclusive')],
        default='none',
        help_text="Per-item tax mode for stock items (none, exclusive, inclusive)",
    )
    remarks = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"{self.invoice.invoice_number} - {self.service_name}"



class Receipt(BaseModel):
    PAYMENT_CHOICES = (
        ('cash', 'Cash'),
        ('card', 'Card'),
        ('digital_payments', 'Digital payments'),
        ('cheque', 'Cheque'),
    )

    receipt_number = models.CharField(max_length=50, unique=True)
    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.CASCADE,
        related_name='receipts'
    )

    amount = models.DecimalField(max_digits=12, decimal_places=2)
    payment_mode = models.CharField(max_length=20, choices=PAYMENT_CHOICES)

    remarks = models.TextField(blank=True, null=True)
    show_warranty_in_pdf = models.BooleanField(default=False, help_text="Include Warranty & Free Top-Up details in invoice PDF")

    cheque_no = models.CharField(max_length=100, blank=True, null=True)
    cheque_date = models.DateField(blank=True, null=True)
    bank_name = models.CharField(max_length=150, blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.receipt_number


# ─────────────────────────────────────────────────────────────────────────────
# Category-specific invoice metadata
# ─────────────────────────────────────────────────────────────────────────────

class InvoiceServiceDetail(BaseModel):
    """Stores category-specific metadata for an invoice line item.
    Only created for oil_change, tyre_change, wheel_alignment items.
    Washing items have no extra detail.
    """
    CATEGORY_WASHING = 'washing'
    CATEGORY_OIL = 'oil_change'
    CATEGORY_TYRE = 'tyre_change'
    CATEGORY_ALIGNMENT = 'wheel_alignment'
    CATEGORY_SMOKE = 'smoke_test'
    CATEGORY_DETAILING = 'car_detailing'
    CATEGORY_INSURANCE = 'auto_insurance'
    CATEGORY_CHOICES = [
        (CATEGORY_WASHING, 'Washing'),
        (CATEGORY_OIL, 'Oil Change'),
        (CATEGORY_TYRE, 'Tyre Change'),
        (CATEGORY_ALIGNMENT, 'Wheel Alignment'),
        (CATEGORY_SMOKE, 'Smoke Test'),
        (CATEGORY_DETAILING, 'Car Detailing'),
        (CATEGORY_INSURANCE, 'Auto Insurance'),
    ]

    invoice_item = models.OneToOneField(
        InvoiceItem, on_delete=models.CASCADE, related_name='service_detail'
    )
    service_category = models.CharField(max_length=30, choices=CATEGORY_CHOICES)

    # ── Car Detailing Warranty fields ─────────────────────────────────────────
    warranty_value = models.PositiveIntegerField(
        null=True, blank=True, help_text="Warranty duration value (e.g. 6)"
    )
    warranty_unit = models.CharField(
        max_length=10, blank=True, help_text="Warranty unit ('month' or 'year')"
    )

    # ── Oil Change fields ────────────────────────────────────────────────────
    oil_product = models.ForeignKey(
        'master.OilProduct', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='invoice_details'
    )
    oil_litres_used = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True,
        help_text="Litres of oil used in this service"
    )
    oil_filter_changed = models.BooleanField(default=False)
    oil_filter = models.ForeignKey(
        'master.OilFilter', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='invoice_details'
    )
    oil_filter_price = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Price charged for oil filter"
    )
    odometer_at_service = models.PositiveIntegerField(
        null=True, blank=True, help_text="Vehicle km at time of service"
    )
    next_oil_change_km = models.PositiveIntegerField(
        null=True, blank=True, help_text="Recommended next oil change odometer reading"
    )
    next_oil_change_date = models.DateField(
        null=True, blank=True, help_text="Recommended next oil change date (optional)"
    )

    # ── Tyre Change fields ───────────────────────────────────────────────────
    tyre_brand = models.ForeignKey(
        'master.TyreBrand', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='invoice_details'
    )
    tyre_size = models.CharField(
        max_length=50, blank=True, help_text="e.g. 195/65 R15"
    )
    tyres_changed_count = models.PositiveSmallIntegerField(
        default=0, help_text="Number of tyres replaced (0-4)"
    )
    next_tyre_change_km = models.PositiveIntegerField(
        null=True, blank=True, help_text="Recommended next tyre change odometer reading"
    )
    next_tyre_change_date = models.DateField(
        null=True, blank=True, help_text="Recommended next tyre change date"
    )

    # ── Wheel Alignment / Balancing fields ───────────────────────────────────
    alignment_done = models.BooleanField(default=False)
    balancing_done = models.BooleanField(default=False)
    alignment_notes = models.TextField(blank=True)
    next_alignment_km = models.PositiveIntegerField(
        null=True, blank=True, help_text="Recommended next wheel alignment & balancing odometer reading"
    )

    # ── Smoke Test fields ────────────────────────────────────────────────────
    smoke_test_period_months = models.PositiveIntegerField(
        null=True, blank=True, help_text="Renewal period in months (6 or 12)"
    )
    next_smoke_test_date = models.DateField(
        null=True, blank=True, help_text="Calculated next smoke test renewal date"
    )

    # -- Auto insurance fields ------------------------------------------------
    insurance_expiry_date = models.DateField(
        null=True,
        blank=True,
        help_text="Customer-selected insurance policy expiry date",
    )
    insurance_company = models.ForeignKey(
        'master.InsuranceCompany',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='invoice_details',
    )

    def __str__(self):
        return f"{self.get_service_category_display()} — {self.invoice_item.invoice.invoice_number}"


class BranchInvoiceCustomisation(BaseModel):
    branch = models.OneToOneField(Branch, on_delete=models.CASCADE, related_name='invoice_customisation')

    # Invoice Title customization (INVOICE or PROFORMA INVOICE) when not a tax invoice
    non_tax_title = models.CharField(
        max_length=30,
        choices=[
            ('INVOICE', 'INVOICE'),
            ('PROFORMA INVOICE', 'PROFORMA INVOICE'),
        ],
        default='PROFORMA INVOICE'
    )

    # Vehicle details show/hide checkboxes (all true initially)
    show_vehicle_number = models.BooleanField(default=True)
    show_vehicle_make = models.BooleanField(default=True)
    show_vehicle_model = models.BooleanField(default=True)
    show_vehicle_segment = models.BooleanField(default=True)
    show_vehicle_type = models.BooleanField(default=True)
    show_vehicle_color = models.BooleanField(default=True)
    show_vehicle_fuel_type = models.BooleanField(default=True)
    show_vehicle_wheel_type = models.BooleanField(default=True)
    show_vehicle_emission_std = models.BooleanField(default=True)
    show_vehicle_odometer = models.BooleanField(default=True)

    # WhatsApp automation
    send_invoice_via_whatsapp = models.BooleanField(
        default=False,
        help_text="Automatically send invoice via WhatsApp upon creation if WhatsApp settings exist"
    )

    # Global service validation settings (apply across all services using odometer/reminders)
    oil_change_odometer_required = models.BooleanField(
        default=True,
        help_text="Require current odometer and next due KM across services (Oil, Tyre, Wheel Alignment)"
    )
    oil_change_reminder_required = models.BooleanField(
        default=True,
        help_text="Require service reminders across services (Oil Change, Wheel Alignment)"
    )
    allow_negative_stock = models.BooleanField(
        default=False,
        help_text="Allow 0 and negative stock items in Create Invoice and deduct stock below 0"
    )
    show_odometer_next_km = models.BooleanField(
        default=False,
        help_text="Show Service Odometer and Next Service Due KM in Invoice PDF"
    )
    show_google_review_qr = models.BooleanField(
        default=False,
        help_text="Show Google Review QR code in Invoice PDF footer"
    )
    google_review_url = models.URLField(
        max_length=500,
        blank=True,
        null=True,
        help_text="Google Review URL to display as a scannable QR code in Invoice PDFs"
    )
    show_footer_thankyou = models.BooleanField(
        default=False,
        help_text="Show 'Thank you for choosing ...' message in Invoice PDF footer"
    )
    pdf_header_name_mode = models.CharField(
        max_length=20,
        choices=[
            ('business_name', 'Business Name'),
            ('regional_name', 'Regional Name'),
        ],
        default='business_name',
        help_text="Select whether Invoice PDF header displays Branch Business Name or Regional Name"
    )
    pdf_footer_terms = models.TextField(
        blank=True,
        null=True,
        help_text="Optional footer text / Terms & Conditions displayed on Invoice PDF"
    )
    pdf_footer_terms_arabic = models.TextField(
        blank=True,
        null=True,
        help_text="Optional Arabic footer text / Terms & Conditions displayed alongside English in Invoice PDF"
    )
    enable_invoice_signatures = models.BooleanField(
        default=False,
        help_text="Show Supervisor & Customer Signature section in App Create Invoice and Invoice PDF"
    )
    enable_custom_final_total = models.BooleanField(
        default=False,
        help_text="Show Custom Final Total field in Create Invoice to reverse-calculate Additional Discount"
    )

    def __str__(self):
        return f"Invoice Customisation - {self.branch.name}"


class CreditNote(BaseModel):
    credit_note_number = models.CharField(max_length=60, unique=True, db_index=True)
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name='credit_notes')
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='credit_notes')
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='credit_notes')
    date = models.DateField(default=timezone.now)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    reason = models.CharField(max_length=255, blank=True, null=True)
    remarks = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"{self.credit_note_number} - {self.customer.name} ({self.total})"


class CreditNoteItem(BaseModel):
    credit_note = models.ForeignKey(CreditNote, on_delete=models.CASCADE, related_name='items')
    invoice_item = models.ForeignKey(InvoiceItem, on_delete=models.SET_NULL, null=True, blank=True, related_name='credit_items')
    service_name = models.CharField(max_length=150)
    qty = models.DecimalField(max_digits=10, decimal_places=2, default=1.00)
    rate = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0.00)

    def __str__(self):
        return f"{self.credit_note.credit_note_number} - {self.service_name} ({self.total})"


