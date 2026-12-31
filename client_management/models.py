import uuid
from django.db import models
from django.core.exceptions import ValidationError
from PIL import Image

from core.models import BaseModel

def validate_png(image):
    if not image.name.lower().endswith('.png'):
        raise ValidationError("Only PNG images are allowed.")

def validate_image_dimensions(image):
    pass
    
    
class Client(BaseModel):
    client_code = models.CharField(max_length=50, blank=True, null=True, unique=True, verbose_name="Client ID / Code")
    company_name = models.CharField(max_length=200)
    owner_name = models.CharField(max_length=200)
    email = models.EmailField(blank=True, null=True)
    phone = models.CharField(max_length=50, blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    status = models.BooleanField(default=True)
    gst_number = models.CharField(max_length=100, blank=True, null=True)
    tin_pan_no = models.CharField(max_length=100, blank=True, null=True, verbose_name="TIN No / PAN No")
    is_tax_inclusive = models.BooleanField(
        default=False,
        help_text="If True, prices entered are inclusive of tax. If False, tax is added on top (exclusive)."
    )
    reference = models.CharField(max_length=200, blank=True, null=True, verbose_name="Reference")
    country = models.ForeignKey('master.Country', on_delete=models.SET_NULL, blank=True, null=True)
    state = models.ForeignKey('master.State', on_delete=models.SET_NULL, blank=True, null=True)
    district = models.ForeignKey('master.District', on_delete=models.SET_NULL, blank=True, null=True)
    area = models.ForeignKey('master.Area', on_delete=models.SET_NULL, blank=True, null=True)

    business_name = models.CharField(max_length=200, blank=True, null=True)
    licenses_count = models.IntegerField(blank=True, null=True)
    max_branches = models.IntegerField(blank=True, null=True)
    monthly_tariff = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    # next_renewal_date = models.DateField(blank=True, null=True)

    scheme_types = models.ManyToManyField('master.SchemeType', blank=True)
    
    logo_color = models.ImageField(
        upload_to='client_logos/color/',
        validators=[validate_png, validate_image_dimensions],
        blank=True,
        null=True
    )

    logo_bw = models.ImageField(
        upload_to='client_logos/bw/',
        validators=[validate_png, validate_image_dimensions],
        blank=True,
        null=True
    )

    company_seal = models.ImageField(
        upload_to='client_seals/',
        validators=[validate_png, validate_image_dimensions],
        blank=True,
        null=True
    )

    @property
    def display_client_id(self):
        if self.client_code:
            return self.client_code
        if self.auto_id:
            return f"CL-{self.auto_id:03d}"
        return f"CL-{str(self.id)[:6].upper()}"

    def save(self, *args, **kwargs):
        from core.functions import get_auto_id
        if not self.auto_id:
            self.auto_id = get_auto_id(Client)
        if self.client_code:
            self.client_code = self.client_code.strip().upper()
            if not self.client_code:
                self.client_code = None
        if not self.client_code and self.auto_id:
            self.client_code = f"CL-{self.auto_id:03d}"
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"[{self.display_client_id}] {self.company_name} ({self.owner_name})"


class Subscription(BaseModel):
    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='subscriptions')
    start_date = models.DateField()
    end_date = models.DateField()
    usage_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    no_of_licenses = models.PositiveIntegerField(default=1)

    # Feature flags
    whatsapp_integration = models.BooleanField(default=False)
    bulk_sms = models.BooleanField(default=False)
    email_integration = models.BooleanField(default=False)
    bluetooth_printing = models.BooleanField(default=False)
    tally_integration = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.company.company_name} ({self.start_date} → {self.end_date})"

    @property
    def is_active(self):
        from django.utils import timezone
        return self.start_date <= timezone.now().date() <= self.end_date

    @classmethod
    def latest_ids_per_company(cls):
        """Return primary keys of the latest non-deleted Subscription per active company."""
        seen_companies = set()
        latest_ids = []
        rows = (
            cls.objects.filter(is_deleted=False, company__is_deleted=False)
            .order_by('-end_date', '-date_added', '-auto_id')
            .values_list('id', 'company_id')
        )
        for sub_id, comp_id in rows:
            if comp_id not in seen_companies:
                seen_companies.add(comp_id)
                latest_ids.append(sub_id)
        return latest_ids


class SubscriptionNotification(models.Model):
    subscription = models.ForeignKey(
        'Subscription',
        on_delete=models.CASCADE,
        related_name='notifications'
    )
    message = models.TextField()
    notify_date = models.DateField(auto_now_add=True)
    is_sent = models.BooleanField(default=False)

    def __str__(self):
        return self.message


class RenewalTransaction(BaseModel):
    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='renewal_transactions')
    subscription = models.ForeignKey(Subscription, on_delete=models.SET_NULL, null=True, blank=True, related_name='renewal_transactions')
    payment_method = models.CharField(max_length=50)
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2)
    transaction_id = models.CharField(max_length=100, blank=True, null=True)
    remarks = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"{self.company.company_name} - {self.payment_method} ({self.amount_paid})"
    
    
from django.contrib.auth.models import User

class Branch(BaseModel):
    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='branches')
    name = models.CharField(max_length=200)
    business_name = models.CharField(max_length=200, blank=True, null=True, verbose_name="Branch Business Name")
    business_regional_name = models.CharField(max_length=200, blank=True, null=True, verbose_name="Branch Business Regional Name")
    address = models.TextField(blank=True, null=True)
    phone = models.CharField(max_length=50, blank=True, null=True)
    email = models.EmailField(blank=True, null=True)
    gst_number = models.CharField(max_length=100, blank=True, null=True)
    website = models.URLField(blank=True, null=True)
    logo = models.ImageField(upload_to='branch_logos/', blank=True, null=True)
    logo_bw = models.ImageField(upload_to='branch_logos/bw/', blank=True, null=True)
    seal = models.ImageField(upload_to='branch_seals/', blank=True, null=True)
    branch_admin = models.OneToOneField(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='managed_branch')

    scheme_types = models.ManyToManyField('master.SchemeType', blank=True)
    enabled_vehicle_types = models.ManyToManyField('master.VehicleType', related_name='enabled_branches', blank=True)
    enabled_vehicle_segments = models.ManyToManyField('master.VehicleTypeModel', related_name='enabled_branches', blank=True)
    invoice_prefix = models.CharField(
        max_length=5, blank=True, null=True,
        help_text="Letter prefix for invoices (e.g. A → INV-A-1). Leave blank to auto-assign."
    )
    
    def __str__(self):
        return f"{self.name} - {self.company.company_name}"

class Designation(BaseModel):
    company = models.ForeignKey(
        Client,
        on_delete=models.CASCADE,
        related_name='designations',
        null=True,
        blank=True,
        help_text="Null for global default designations",
    )
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=50, blank=True, null=True)
    permissions = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name', 'auto_id']

    def __str__(self):
        return self.name


class Staff(BaseModel):
    DESIGNATION_CHOICES = (
        ('BRANCH_MANAGER', 'Branch manager'),
        ('MARKETING', 'Marketing'),
        ('CLERICAL', 'Clerical'),
        ('SERVICE', 'Service'),
    )

    SALARY_MODE_SALARIED = 'SALARIED'
    SALARY_MODE_WAGE = 'WAGE'
    SALARY_MODE_COMMISSION = 'COMMISSION'
    SALARY_MODE_CHOICES = (
        (SALARY_MODE_SALARIED, 'Salaried'),
        (SALARY_MODE_WAGE, 'Wage'),
    )

    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='staffs')
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='staffs')
    designation = models.CharField(max_length=50, choices=DESIGNATION_CHOICES, blank=True, null=True)
    designation_obj = models.ForeignKey(
        Designation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='staffs',
    )
    name = models.CharField(max_length=200)
    employee_id = models.CharField(max_length=50, blank=True, null=True, unique=True)
    phone = models.CharField(max_length=50, blank=True, null=True)
    user = models.OneToOneField(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='staff_profile')

    # Salary
    salary_mode = models.CharField(
        max_length=20,
        choices=SALARY_MODE_CHOICES,
        default=SALARY_MODE_SALARIED
    )
    monthly_salary = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True,
                                          help_text='Applicable when Salary Mode is Salaried')
    daily_wage = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True,
                                      help_text='Applicable when Salary Mode is Wage')

    def __str__(self):
        desig_label = self.designation_obj.name if self.designation_obj else (self.get_designation_display() or self.designation or '')
        return f"{self.name} ({self.employee_id}) - {desig_label}"


class StaffCommission(BaseModel):
    """Commission configuration for a commissioned staff member per service + vehicle type."""
    COMMISSION_TYPE_PERCENTAGE = 'PERCENTAGE'
    COMMISSION_TYPE_EXACT = 'EXACT'
    COMMISSION_TYPE_CHOICES = (
        (COMMISSION_TYPE_PERCENTAGE, 'Percentage (%)'),
        (COMMISSION_TYPE_EXACT, 'Exact Amount (₹)'),
    )

    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='commissions')
    service = models.ForeignKey('service_management.Service', on_delete=models.CASCADE, related_name='staff_commissions')
    vehicle_type = models.ForeignKey('master.VehicleType', on_delete=models.CASCADE, related_name='staff_commissions')
    commission_type = models.CharField(max_length=20, choices=COMMISSION_TYPE_CHOICES, default=COMMISSION_TYPE_PERCENTAGE)
    amount = models.DecimalField(max_digits=10, decimal_places=2, help_text='Percentage or exact amount depending on commission_type')

    class Meta:
        unique_together = ('staff', 'service', 'vehicle_type')

    def __str__(self):
        return f"{self.staff.name} | {self.service.name} | {self.vehicle_type.name} → {self.amount}"


class CustomerType(BaseModel):
    name = models.CharField(max_length=100, unique=True)

    def __str__(self):
        return self.name

    class Meta:
        db_table = 'customer_type'
        ordering = ['-id']

class Customer(BaseModel):
    CATEGORY_MOTOR = 'motor'
    CATEGORY_NON_MOTOR = 'non_motor'
    CATEGORY_CHOICES = [
        (CATEGORY_MOTOR, 'Motor'),
        (CATEGORY_NON_MOTOR, 'Non-Motor'),
    ]

    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='customers')
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='customers')
    name = models.CharField(max_length=200)
    phone = models.CharField(max_length=50)
    customer_type = models.ForeignKey(CustomerType, on_delete=models.SET_NULL, null=True, blank=False)
    whatsapp_number = models.CharField(max_length=50, blank=True, null=True)
    email = models.EmailField(blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    pincode = models.CharField(max_length=20, blank=True, null=True)
    tax_number = models.CharField(max_length=100, blank=True, null=True, help_text="Tax / GST / TRN Number for Corporate customers")
    tin_number = models.CharField(max_length=100, blank=True, null=True, help_text="TIN Number (optional)")
    pan_number = models.CharField(max_length=100, blank=True, null=True, help_text="PAN number for corporate customers")
    city = models.CharField(max_length=100, blank=True, null=True)
    state = models.CharField(max_length=100, blank=True, null=True)
    country = models.CharField(max_length=100, blank=True, null=True)

    # Insurance-related categorisation
    customer_category = models.CharField(
        max_length=20,
        choices=CATEGORY_CHOICES,
        default=CATEGORY_MOTOR,
        help_text="Motor: has vehicle. Non-Motor: no vehicle (life/health insurance)."
    )
    aadhaar_number = models.CharField(
        max_length=20, blank=True, null=True,
        help_text="Aadhaar number (required for Non-Motor customers)"
    )
    date_of_birth = models.DateField(
        blank=True, null=True,
        help_text="Date of birth (required for Non-Motor customers)"
    )

    def __str__(self):
        return f"{self.name} ({self.phone})"

class CustomerVehicle(BaseModel):
    WHEEL_TYPE_ALLOY = 'alloy_wheel'
    WHEEL_TYPE_NORMAL = 'normal_wheel'
    WHEEL_TYPE_CHOICES = (
        (WHEEL_TYPE_ALLOY, 'Alloy Wheel'),
        (WHEEL_TYPE_NORMAL, 'Normal Wheel'),
    )

    FUEL_TYPE_PETROL = 'PETROL'
    FUEL_TYPE_DIESEL = 'DIESEL'
    FUEL_TYPE_CNG = 'CNG'
    FUEL_TYPE_LPG = 'LPG'
    FUEL_TYPE_ELECTRIC = 'ELECTRIC'
    FUEL_TYPE_CHOICES = (
        (FUEL_TYPE_PETROL, 'Petrol'),
        (FUEL_TYPE_DIESEL, 'Diesel'),
        (FUEL_TYPE_CNG, 'CNG'),
        (FUEL_TYPE_LPG, 'LPG'),
        (FUEL_TYPE_ELECTRIC, 'Electric'),
    )

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='vehicles')
    vehicle_type = models.ForeignKey('master.VehicleType', on_delete=models.CASCADE, blank=True, null=True)
    vehicle_type_model = models.ForeignKey('master.VehicleTypeModel', on_delete=models.CASCADE)
    vehicle_number = models.CharField(max_length=100)
    color = models.ForeignKey('master.VehicleColor', on_delete=models.SET_NULL, blank=True, null=True)
    make = models.ForeignKey('master.VehicleMake', on_delete=models.SET_NULL, blank=True, null=True)
    brand_model = models.ForeignKey('master.VehicleBrandModel', on_delete=models.SET_NULL, blank=True, null=True)
    emission_standard = models.ForeignKey('master.EmissionStandard', on_delete=models.SET_NULL, blank=True, null=True, related_name='customer_vehicles')
    fuel_type = models.CharField(max_length=20, choices=FUEL_TYPE_CHOICES, blank=True, null=True)
    wheel_type = models.CharField(max_length=20, choices=WHEEL_TYPE_CHOICES, default=WHEEL_TYPE_NORMAL)
    chassis_number = models.CharField(max_length=100, blank=True, null=True, help_text="Chassis number")
    engine_number = models.CharField(max_length=100, blank=True, null=True, help_text="Engine number")
    model_year = models.CharField(max_length=10, blank=True, null=True, help_text="Model Year")
    variant_trim = models.CharField(max_length=100, blank=True, null=True, help_text="Vehicle Variant / Trim")
    segment = models.CharField(max_length=100, blank=True, null=True, help_text="Vehicle Segment (e.g. Hatchback, Sedan, SUV)")
    transmission_type = models.CharField(max_length=50, blank=True, null=True, help_text="Transmission Type (e.g. Automatic, Manual)")

    # ── Service tracking (denormalized, updated when invoice saved) ───────────
    current_odometer_km = models.PositiveIntegerField(
        null=True, blank=True, help_text="Last recorded odometer reading (km)"
    )
    next_oil_change_km = models.PositiveIntegerField(
        null=True, blank=True, help_text="Next recommended oil change at this km"
    )
    next_tyre_change_km = models.PositiveIntegerField(
        null=True, blank=True, help_text="Next recommended tyre change at this km"
    )
    next_alignment_km = models.PositiveIntegerField(
        null=True, blank=True, help_text="Next recommended wheel alignment at this km"
    )
    last_oil_change_date = models.DateField(
        null=True, blank=True, help_text="Date of last oil change"
    )
    last_tyre_change_date = models.DateField(
        null=True, blank=True, help_text="Date of last tyre change"
    )
    last_alignment_date = models.DateField(
        null=True, blank=True, help_text="Date of last wheel alignment"
    )
    last_smoke_test_date = models.DateField(
        null=True, blank=True, help_text="Date of last smoke test"
    )
    next_smoke_test_date = models.DateField(
        null=True, blank=True, help_text="Recommended next smoke test renewal date"
    )
    insurance_expiry_date = models.DateField(
        null=True, blank=True, help_text="Optional vehicle insurance expiry date"
    )

    def __str__(self):
        return f"{self.vehicle_number} - {self.vehicle_type_model.name}"

    class Meta:
        ordering = ['-date_added', '-auto_id']


class Scheme(BaseModel):
    SCHEME_BENEFIT_QTY = 'Quantity'
    SCHEME_BENEFIT_DISCOUNT = 'Discount'
    SCHEME_BENEFIT_VOUCHER = 'Voucher'

    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='schemes')
    scheme_type = models.ForeignKey('master.SchemeType', on_delete=models.CASCADE, related_name='schemes')
    name = models.CharField(max_length=200)
    start_date = models.DateField()
    end_date = models.DateField()

    services = models.ManyToManyField('service_management.Service', blank=True, related_name='schemes')
    customer_types = models.ManyToManyField(CustomerType, blank=True, related_name='schemes')
    vehicle_types = models.ManyToManyField('master.VehicleType', blank=True, related_name='schemes')

    # Quantity benefit
    paid_visits = models.IntegerField(null=True, blank=True)
    free_visits = models.IntegerField(null=True, blank=True)

    # Discount benefit
    discount_percentage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['-date_added']


class SchemeVoucher(BaseModel):
    scheme = models.ForeignKey(Scheme, on_delete=models.CASCADE, related_name='vouchers')
    voucher_number = models.CharField(max_length=100)
    discount = models.DecimalField(max_digits=10, decimal_places=2)

    def __str__(self):
        return f"{self.scheme.name} - {self.voucher_number}"


class ComplaintType(BaseModel):
    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='complaint_types')
    name = models.CharField(max_length=200)

    def __str__(self):
        return f"{self.name} ({self.company.company_name})"


class Complaint(BaseModel):
    PRIORITY_LOW = 'low'
    PRIORITY_MEDIUM = 'medium'
    PRIORITY_HIGH = 'high'
    PRIORITY_CHOICES = [
        (PRIORITY_LOW, 'Low'),
        (PRIORITY_MEDIUM, 'Medium'),
        (PRIORITY_HIGH, 'High'),
    ]

    STATUS_NEW = 'new'
    STATUS_PENDING = 'pending'
    STATUS_RESOLVED = 'resolved'
    STATUS_CHOICES = [
        (STATUS_NEW, 'New'),
        (STATUS_PENDING, 'Pending'),
        (STATUS_RESOLVED, 'Resolved'),
    ]

    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='complaints')
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='complaints')
    complaint_type = models.ForeignKey(ComplaintType, on_delete=models.CASCADE, related_name='complaints')
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default=PRIORITY_LOW)
    complaint_description = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_NEW)
    resolve_remarks = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"Complaint #{self.auto_id} - {self.branch.name} ({self.status})"


class WhatsAppSetting(BaseModel):
    company = models.OneToOneField(Client, on_delete=models.CASCADE, related_name='whatsapp_setting')
    url = models.CharField(max_length=500, blank=True, null=True)
    username = models.CharField(max_length=150, blank=True, null=True)
    password = models.CharField(max_length=150, blank=True, null=True)
    panel_password = models.CharField(
        max_length=150,
        blank=True,
        null=True,
        help_text='Wawy web panel login password (for Dashboard balance & Conversation report).',
    )
    sender_id = models.CharField(max_length=100, blank=True, null=True)
    whatsapp_number = models.CharField(max_length=30, blank=True, null=True)
    is_official_api = models.BooleanField(default=False)

    def __str__(self):
        return f"WhatsApp Setting - {self.company.company_name}"


class WhatsAppType(BaseModel):
    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='whatsapp_types')
    name = models.CharField(max_length=100)
    account = models.CharField(max_length=150, blank=True, null=True)
    message_type = models.CharField(max_length=100, blank=True, null=True)

    def __str__(self):
        return f"{self.name} - {self.company.company_name}"


class WhatsAppTemplate(BaseModel):
    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='whatsapp_templates')
    whatsapp_type = models.ForeignKey(WhatsAppType, on_delete=models.SET_NULL, null=True, blank=True, related_name='templates')
    template_name = models.CharField(max_length=200)
    content = models.TextField()
    wawy_template_name = models.CharField(max_length=100, blank=True, default='',
        help_text='Wawy API template name (e.g. festivalgreeting). Leave blank for plain text sending.')

    def __str__(self):
        return f"{self.template_name} - {self.company.company_name}"


class WhatsAppMessage(BaseModel):
    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='whatsapp_messages')
    whatsapp_type = models.ForeignKey(WhatsAppType, on_delete=models.SET_NULL, null=True, blank=True, related_name='messages')
    recipient_number = models.CharField(max_length=30)
    message = models.TextField()
    status = models.CharField(max_length=50, default='Sent')
    attachment = models.FileField(upload_to='whatsapp_attachments/', blank=True, null=True)

    def __str__(self):
        return f"To {self.recipient_number} - {self.status}"



class Stock(BaseModel):
    UNIT_CHOICES = (
        ('Litre', 'Litre (Ltr)'),
        ('Millilitre', 'Millilitre (ml)'),
        ('Kilogram', 'Kilogram (Kg)'),
        ('Gram', 'Gram (g)'),
        ('Piece', 'Piece (Pcs)'),
        ('Box', 'Box'),
        ('Packet', 'Packet'),
        ('Bottle', 'Bottle'),
        ('Can', 'Can'),
        ('Roll', 'Roll'),
    )

    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='stocks', null=True, blank=True)
    group = models.ForeignKey('master.StockGroup', on_delete=models.SET_NULL, null=True, blank=True, related_name='stocks')
    sub_group = models.ForeignKey('master.StockSubGroup', on_delete=models.SET_NULL, null=True, blank=True, related_name='stocks')
    item_name = models.CharField(max_length=200)
    brand = models.CharField(max_length=150, blank=True, null=True)
    hsn_code = models.CharField(max_length=50, blank=True, null=True)
    barcode = models.CharField(max_length=100, blank=True, null=True)
    part_number = models.CharField(max_length=100, blank=True, null=True, db_index=True, help_text="Part Number")
    alternate_part_number = models.CharField(max_length=100, blank=True, null=True, db_index=True, help_text="Alternate Part Number")
    product_code = models.CharField(max_length=100, blank=True, null=True, db_index=True, help_text="Product Code")
    country_of_origin = models.CharField(max_length=150, blank=True, null=True, help_text="Country of Origin")
    supplier = models.ForeignKey('master.Supplier', on_delete=models.SET_NULL, null=True, blank=True, related_name='stocks')
    supplier_name = models.CharField(max_length=200, blank=True, null=True, help_text="Supplier Name")
    purchase_rate = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, help_text="Purchase Rate")
    selling_price = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, help_text="Standard selling price")
    tax_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0.00, help_text="Tax / VAT Percentage")
    is_trading = models.BooleanField(default=True)
    is_operational = models.BooleanField(default=False)
    unit = models.CharField(max_length=50, choices=UNIT_CHOICES, blank=True, null=True)
    base_unit = models.CharField(max_length=50, blank=True, null=True)
    main_unit = models.CharField(max_length=50, blank=True, null=True)
    conversion_count = models.DecimalField(max_digits=10, decimal_places=2, default=1.00)
    cgst_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0.00)
    sgst_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0.00)
    igst_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0.00)
    vat_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0.00, help_text="VAT / Tax percentage for non-India countries")
    profit_margin_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0.00)
    critical_level = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, help_text="Low stock alert level")
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text="Current stock quantity in base unit")
    expense_head = models.ForeignKey('master.ExpenseHead', on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_items')

    @property
    def total_tax_percent(self):
        if getattr(self, 'tax_percent', None) is not None and self.tax_percent > 0:
            return self.tax_percent
        if getattr(self, 'vat_percent', 0):
            return self.vat_percent
        if self.cgst_percent or self.sgst_percent:
            return (self.cgst_percent or 0) + (self.sgst_percent or 0)
        return self.igst_percent or 0

    def get_effective_selling_rate(self, latest_purchase_price=0.0):
        """Return explicit selling_price when set; otherwise apply profit margin to purchase price."""
        selling = float(getattr(self, 'selling_price', 0) or 0.0)
        if selling > 0:
            return selling
        purchase = float(latest_purchase_price or 0.0)
        if purchase <= 0:
            purchase = float(getattr(self, 'purchase_rate', 0) or 0.0)
        if purchase > 0:
            margin = float(getattr(self, 'profit_margin_percent', 0) or 0.0)
            return round(purchase * (1 + margin / 100.0), 2)
        return 0.0

    def save(self, *args, **kwargs):
        if self.product_code and not self.part_number:
            self.part_number = self.product_code
        elif self.part_number and not self.product_code:
            self.product_code = self.part_number

        if self.base_unit and not self.unit:
            self.unit = self.base_unit
        elif self.unit and not self.base_unit:
            self.base_unit = self.unit

        if self.supplier and not self.supplier_name:
            self.supplier_name = self.supplier.name

        # Sync tax
        if self.tax_percent is not None and self.tax_percent > 0:
            if not self.vat_percent or self.vat_percent == 0:
                self.vat_percent = self.tax_percent
            if not self.igst_percent or self.igst_percent == 0:
                self.igst_percent = self.tax_percent
        elif self.vat_percent and self.vat_percent > 0:
            self.tax_percent = self.vat_percent
        elif self.igst_percent and self.igst_percent > 0:
            self.tax_percent = self.igst_percent

        super().save(*args, **kwargs)

    def __str__(self):
        unit_display = self.get_unit_display() if self.unit else (self.base_unit or '')
        if self.company:
            return f"{self.item_name} ({unit_display}) - {self.company.company_name}"
        return f"{self.item_name} ({unit_display}) - Global"


class StockTransaction(BaseModel):
    TYPE_IN = 'in'
    TYPE_OUT = 'out'
    TYPE_CHOICES = (
        (TYPE_IN, 'Stock In'),
        (TYPE_OUT, 'Stock Out'),
    )

    REASON_CHOICES = (
        ('purchase', 'Direct Purchase'),
        ('opening_stock', 'Opening Stock'),
        ('customer_return', 'Customer Return'),
        ('audit_addition', 'Audit / Physical Count Addition'),
        ('internal_use', 'Internal / Workshop Use'),
        ('damage', 'Damage / Wastage'),
        ('expired', 'Expired'),
        ('supplier_return', 'Return to Supplier'),
        ('audit_reduction', 'Audit / Physical Count Reduction'),
        ('loss', 'Loss / Theft'),
        ('invoice_sale', 'Invoice / Service Usage'),
        ('other', 'Other'),
    )

    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='stock_transactions', null=True, blank=True)
    branch = models.ForeignKey(Branch, on_delete=models.SET_NULL, null=True, blank=True, related_name='stock_transactions')
    stock = models.ForeignKey(Stock, on_delete=models.CASCADE, related_name='transactions')
    transaction_type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, blank=True, null=True)
    reason = models.CharField(max_length=50, choices=REASON_CHOICES, default='other')
    notes = models.TextField(blank=True, null=True)
    reference_number = models.CharField(max_length=100, blank=True, null=True)
    previous_quantity = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    new_quantity = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)

    def save(self, *args, **kwargs):
        if not self.auto_id:
            from core.functions import get_auto_id
            self.auto_id = get_auto_id(StockTransaction)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.stock.item_name} - {self.get_transaction_type_display()} ({self.quantity})"


class StaffLeave(BaseModel):
    STATUS_CHOICES = (
        ('PENDING', 'Pending'),
        ('APPROVED', 'Approved'),
        ('REJECTED', 'Rejected'),
    )

    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='leaves')
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.TextField(blank=True, null=True)
    remarks = models.TextField(blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='APPROVED')

    def __str__(self):
        return f"{self.staff.name} ({self.start_date} to {self.end_date})"


class PurchaseRequest(BaseModel):
    STATUS_CHOICES = (
        ('PENDING', 'Pending'),
        ('APPROVED', 'Approved'),
        ('REJECTED', 'Rejected'),
    )

    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='purchase_requests')
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='purchase_requests', null=True, blank=True)
    date = models.DateField()
    material = models.ForeignKey(Stock, on_delete=models.CASCADE, related_name='purchase_requests')
    qty = models.DecimalField(max_digits=10, decimal_places=2)
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='purchase_requests')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING')
    remarks = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"{self.material.item_name} - {self.qty} ({self.date})"


class Extra(BaseModel):
    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='extras', null=True, blank=True)
    service_type = models.ForeignKey('service_management.ServiceType', on_delete=models.SET_NULL, null=True, blank=True, related_name='extras')
    name = models.CharField(max_length=200)

    def __str__(self):
        cat = f" [{self.service_type.name}]" if self.service_type else ""
        if self.company:
            return f"{self.name}{cat} - {self.company.company_name}"
        return f"{self.name}{cat}"


class ExtraRemark(BaseModel):
    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='extra_remarks', null=True, blank=True)
    remark = models.CharField(max_length=255)

    class Meta:
        ordering = ['remark']

    def __str__(self):
        return self.remark


class FirebaseSetting(BaseModel):
    company = models.OneToOneField(Client, on_delete=models.CASCADE, related_name='firebase_setting')
    api_key = models.CharField(max_length=255, blank=True, null=True)
    project_id = models.CharField(max_length=255, blank=True, null=True)
    messaging_sender_id = models.CharField(max_length=255, blank=True, null=True)
    app_id = models.CharField(max_length=255, blank=True, null=True)
    server_key = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"Firebase Setting - {self.company.company_name}"


class BulkSmsSetting(BaseModel):
    company = models.OneToOneField(Client, on_delete=models.CASCADE, related_name='bulk_sms_setting')
    api_key = models.CharField(max_length=255, blank=True, null=True)
    sender_id = models.CharField(max_length=100, blank=True, null=True)
    sms_url = models.URLField(max_length=500, blank=True, null=True)

    def __str__(self):
        return f"Bulk SMS Setting - {self.company.company_name}"


class GmailCredential(BaseModel):
    company = models.OneToOneField(Client, on_delete=models.CASCADE, related_name='gmail_credential')
    email_address = models.EmailField(max_length=255, blank=True, null=True)
    app_password = models.CharField(max_length=255, blank=True, null=True)
    smtp_server = models.CharField(max_length=255, default='smtp.gmail.com')
    smtp_port = models.IntegerField(default=587)

    def __str__(self):
        return f"Gmail Credential - {self.company.company_name}"


# ─────────────────────────────────────────────────────────────────────────────
# Vehicle Odometer Tracking
# ─────────────────────────────────────────────────────────────────────────────

class VehicleOdometerLog(BaseModel):
    """Records the odometer reading each time a vehicle comes in for service.
    Linked to the invoice that triggered the reading.
    """
    vehicle = models.ForeignKey(
        CustomerVehicle, on_delete=models.CASCADE, related_name='odometer_logs'
    )
    invoice = models.ForeignKey(
        'finance_management.Invoice',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='odometer_logs'
    )
    odometer_km = models.PositiveIntegerField(help_text="Odometer reading in km")
    recorded_date = models.DateField(auto_now_add=True)

    class Meta:
        ordering = ['-recorded_date']

    def __str__(self):
        return f"{self.vehicle.vehicle_number} — {self.odometer_km} km on {self.recorded_date}"

# ─────────────────────────────────────────────────────────────────────────────
# Quotation Management
# ─────────────────────────────────────────────────────────────────────────────

class Quotation(BaseModel):
    quotation_number = models.CharField(max_length=50, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='quotations')
    vehicle = models.ForeignKey(CustomerVehicle, on_delete=models.CASCADE, related_name='quotations')
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='quotations', null=True, blank=True)
    lead = models.ForeignKey('Lead', on_delete=models.SET_NULL, null=True, blank=True, related_name='quotations')
    revised_from = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='revisions')
    is_accepted = models.BooleanField(default=False)
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='accepted_quotations')
    additional_services = models.TextField(blank=True, null=True)
    additional_days_needed = models.PositiveIntegerField(default=0)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_type = models.CharField(max_length=20, default='amount')
    discount_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    grand_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    is_grand_total = models.BooleanField(default=True)

    def __str__(self):
        return f"Quotation {self.quotation_number} - {self.customer.name}"


class QuotationItem(BaseModel):
    quotation = models.ForeignKey(Quotation, on_delete=models.CASCADE, related_name='items')
    service = models.ForeignKey('service_management.Service', on_delete=models.SET_NULL, null=True, blank=True)
    service_name = models.CharField(max_length=200)
    stock_item = models.ForeignKey(Stock, on_delete=models.SET_NULL, null=True, blank=True)
    stock_item_name = models.CharField(max_length=200, blank=True, null=True)
    warranty_years = models.DecimalField(max_digits=4, decimal_places=1, default=0)
    rate = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    free_topup = models.CharField(max_length=100, blank=True, null=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)


class QuotationExtra(BaseModel):
    quotation = models.ForeignKey(Quotation, on_delete=models.CASCADE, related_name='extras')
    name = models.CharField(max_length=200)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    discount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    discount_type = models.CharField(max_length=20, default='amount')
    discount_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    remarks = models.TextField(blank=True, null=True)



# ─────────────────────────────────────────────────────────────────────────────
# Leads Management
# ─────────────────────────────────────────────────────────────────────────────

class Lead(BaseModel):
    STATUS_FOLLOW_UP = 'follow_up'
    STATUS_QUOTED = 'quoted'
    STATUS_SUCCESS = 'success'
    STATUS_LOST = 'lost'
    STATUS_CHOICES = (
        (STATUS_FOLLOW_UP, 'Follow-up'),
        (STATUS_QUOTED, 'Quoted'),
        (STATUS_SUCCESS, 'Success'),
        (STATUS_LOST, 'Lost'),
    )

    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='leads')
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='leads', null=True, blank=True)
    customer_name = models.CharField(max_length=200)
    phone_number = models.CharField(max_length=50)
    whatsapp_number = models.CharField(max_length=50, blank=True, null=True)
    lead_generation_mode = models.CharField(max_length=100, blank=True, null=True)
    reference = models.CharField(max_length=200, blank=True, null=True)
    expected_value = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_FOLLOW_UP, db_index=True)
    success_chance = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    lost_reason = models.CharField(max_length=200, blank=True, null=True)
    next_follow_up_date = models.DateField(null=True, blank=True)
    service = models.ForeignKey('service_management.Service', on_delete=models.SET_NULL, null=True, blank=True, related_name='leads')
    staff = models.ForeignKey('Staff', on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_leads')
    service_name = models.CharField(max_length=200, blank=True, null=True)
    staff_name = models.CharField(max_length=200, blank=True, null=True)

    # Structured vehicle fields (mirrors CustomerVehicle)
    vehicle_number = models.CharField(max_length=100, blank=True, null=True)
    vehicle_type = models.ForeignKey('master.VehicleType', on_delete=models.SET_NULL, blank=True, null=True, related_name='leads')
    vehicle_type_model = models.ForeignKey('master.VehicleTypeModel', on_delete=models.SET_NULL, blank=True, null=True, related_name='leads')
    vehicle_make = models.ForeignKey('master.VehicleMake', on_delete=models.SET_NULL, blank=True, null=True, related_name='leads')
    vehicle_brand_model = models.ForeignKey('master.VehicleBrandModel', on_delete=models.SET_NULL, blank=True, null=True, related_name='leads')
    vehicle_color = models.ForeignKey('master.VehicleColor', on_delete=models.SET_NULL, blank=True, null=True, related_name='leads')
    WHEEL_TYPE_ALLOY = 'alloy_wheel'
    WHEEL_TYPE_NORMAL = 'normal_wheel'
    WHEEL_TYPE_CHOICES = (
        (WHEEL_TYPE_ALLOY, 'Alloy Wheel'),
        (WHEEL_TYPE_NORMAL, 'Normal Wheel'),
    )
    wheel_type = models.CharField(max_length=20, choices=WHEEL_TYPE_CHOICES, default=WHEEL_TYPE_NORMAL)

    renewal_date = models.DateField(null=True, blank=True)

    def __str__(self):
        return f"{self.customer_name} ({self.phone_number})"

    @property
    def vehicle_display(self):
        parts = []
        if self.vehicle_brand_model:
            parts.append(self.vehicle_brand_model.name)
        elif self.vehicle_make:
            parts.append(self.vehicle_make.name)
        if self.vehicle_type_model:
            parts.append(self.vehicle_type_model.name)
        if self.vehicle_number:
            parts.append(self.vehicle_number)
        return ' | '.join(parts) if parts else ''

    class Meta:
        ordering = ['-date_added']


class LeadFollowUp(BaseModel):
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name='follow_ups')
    remarks = models.TextField()
    next_follow_up_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Lead.STATUS_CHOICES, default=Lead.STATUS_FOLLOW_UP)
    success_chance = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    lost_reason = models.CharField(max_length=200, blank=True, null=True)

    class Meta:
        ordering = ['-date_added']


class StaffPayslip(BaseModel):
    STATUS_CHOICES = (
        ('UNPAID', 'Unpaid'),
        ('PARTIAL', 'Partially Paid'),
        ('PAID', 'Paid'),
    )

    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='payslips')
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='payslips')
    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='payslips')

    payslip_number = models.CharField(max_length=50, unique=True)
    salary_month = models.DateField(help_text="First day of month e.g. 2026-11-01")

    salary_mode = models.CharField(max_length=20, choices=Staff.SALARY_MODE_CHOICES, default=Staff.SALARY_MODE_SALARIED)
    basic_salary = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    daily_wage_rate = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    total_days = models.PositiveSmallIntegerField(default=30)
    working_days = models.DecimalField(max_digits=5, decimal_places=1, default=0.0)
    leave_days = models.DecimalField(max_digits=5, decimal_places=1, default=0.0)

    allowances = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, help_text="Overtime, bonus, incentives")
    commissions = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    gross_salary = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)

    advance_deduction = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    other_deductions = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    total_deductions = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)

    net_salary = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    paid_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    balance_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)

    payment_status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='UNPAID')
    payment_date = models.DateField(blank=True, null=True)
    remarks = models.TextField(blank=True, null=True)

    class Meta:
        unique_together = ('staff', 'salary_month')
        ordering = ['-salary_month', 'staff__name']

    def __str__(self):
        return f"{self.payslip_number} - {self.staff.name} ({self.salary_month.strftime('%b %Y')})"


class WishCampaign(BaseModel):
    """Queued bulk WhatsApp wish / broadcast campaign processed in background."""
    STATUS_CHOICES = (
        ('queued', 'Queued'),
        ('processing', 'Processing'),
        ('completed', 'Completed'),
        ('completed_with_errors', 'Completed with Errors'),
        ('failed', 'Failed'),
        ('cancelled', 'Cancelled'),
    )
    RECIPIENT_TYPE_CHOICES = (
        ('all_customers', 'All Customers'),
        ('inactive_customers', 'Inactive Customers'),
        ('specific_customers', 'Specific Customers'),
    )

    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='wish_campaigns')
    branch = models.ForeignKey(Branch, on_delete=models.SET_NULL, null=True, blank=True, related_name='wish_campaigns')
    title = models.CharField(max_length=200, blank=True, default='')
    template_name = models.CharField(max_length=120, blank=True, default='')
    wawy_template_name = models.CharField(max_length=100, blank=True, default='')
    message_template = models.TextField()
    var_2 = models.CharField(max_length=200, blank=True, default='')
    recipient_type = models.CharField(max_length=30, choices=RECIPIENT_TYPE_CHOICES, default='all_customers')
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='queued', db_index=True)
    total_count = models.PositiveIntegerField(default=0)
    sent_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    daily_limit = models.PositiveIntegerField(
        default=0,
        help_text='Max messages per day for this campaign (0 = no daily limit).',
    )
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-date_added']
        indexes = [
            models.Index(fields=['company', 'status']),
        ]

    def __str__(self):
        return f"{self.title or self.wawy_template_name or 'Wish Campaign'} ({self.status})"


class WishRecipient(models.Model):
    """Single queued WhatsApp message recipient belonging to a WishCampaign."""
    STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('sent', 'Sent'),
        ('failed', 'Failed'),
        ('skipped', 'Skipped'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey(WishCampaign, on_delete=models.CASCADE, related_name='recipients')
    customer = models.ForeignKey(Customer, on_delete=models.SET_NULL, null=True, blank=True, related_name='wish_recipients')
    customer_name = models.CharField(max_length=200, blank=True, default='')
    branch_name = models.CharField(max_length=200, blank=True, default='')
    phone = models.CharField(max_length=30, db_index=True)
    message = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_index=True)
    error_message = models.TextField(blank=True, default='')
    attempts = models.PositiveSmallIntegerField(default=0)
    sent_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    date_added = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date_added']
        indexes = [
            models.Index(fields=['status', 'campaign']),
            models.Index(fields=['campaign', 'status']),
        ]

    def __str__(self):
        return f"{self.customer_name or self.phone} - {self.status}"


class TodayQueueEntry(BaseModel):
    """Existing vehicles manually checked in / added to New Job Today's Queue."""
    company = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='today_queue_entries', null=True, blank=True)
    branch = models.ForeignKey(Branch, on_delete=models.CASCADE, related_name='today_queue_entries', null=True, blank=True)
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='today_queue_entries')
    vehicle = models.ForeignKey(CustomerVehicle, on_delete=models.CASCADE, related_name='today_queue_entries')
    queue_date = models.DateField(db_index=True)

    class Meta:
        ordering = ['-date_added']
        unique_together = ('branch', 'vehicle', 'queue_date')

    def __str__(self):
        return f"{self.vehicle.vehicle_number} ({self.queue_date})"



from django.db.models.signals import post_save
from django.dispatch import receiver

@receiver(post_save, sender=Client)
def create_default_expense_heads(sender, instance, created, **kwargs):
    if created:
        from master.models import ExpenseHead
        from core.functions import get_auto_id
        for name in ['Purchase', 'Salary & Wages']:
            ExpenseHead.objects.get_or_create(
                company=instance,
                name=name,
                defaults={
                    'auto_id': get_auto_id(ExpenseHead),
                    'creator': instance.creator if hasattr(instance, 'creator') else None
                }
            )
