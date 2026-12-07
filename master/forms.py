from django import forms
from django.forms import TextInput, Select
from .models import *
class CountryForm(forms.ModelForm):
    class Meta:
        model = Country
        fields = ['name', 'currency_code', 'currency_symbol']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Country Name'}),
            'currency_code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. INR, AED'}),
            'currency_symbol': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. ₹, د.إ'})
        }

class StateForm(forms.ModelForm):
    class Meta:
        model = State
        fields = ['country', 'name']
        widgets = {
            'country': forms.Select(attrs={'class': 'form-control'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'State Name'})
        }

class DistrictForm(forms.ModelForm):
    class Meta:
        model = District
        fields = ['state', 'name']
        widgets = {
            'state': forms.Select(attrs={'class': 'form-control'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'District Name'})
        }

class AreaForm(forms.ModelForm):
    class Meta:
        model = Area
        fields = ['district', 'name']
        widgets = {
            'district': forms.Select(attrs={'class': 'form-control'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Area Name'})
        }


class VehicleTypeForm(forms.ModelForm):
    class Meta:
        model = VehicleType
        fields = ['name', 'description', 'is_active']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for field_name, field in self.fields.items():
            if field_name == 'is_active':
                field.widget.attrs['class'] = 'form-check-input'
            else:
                field.widget.attrs['class'] = 'form-control'
                
                
class EmissionStandardForm(forms.ModelForm):
    class Meta:
        model = EmissionStandard
        fields = ['name', 'fuel_type', 'validity_months', 'reminder_1_days', 'reminder_2_days', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. BS-3, BS-4, BS-6, EV'}),
            'fuel_type': forms.Select(attrs={'class': 'form-control'}),
            'validity_months': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 6 or 12', 'min': '1'}),
            'reminder_1_days': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 15', 'min': '0'}),
            'reminder_2_days': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 3', 'min': '0'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


from django.db.models import Q

class VehicleTypeModelForm(forms.ModelForm):
    class Meta:
        model = VehicleTypeModel
        fields = ['vehicle_type', 'name', 'emission_standard', 'is_active']

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)

        vt_qs = VehicleType.objects.filter(is_deleted=False, is_active=True)
        if company:
            vt_qs = vt_qs.filter(Q(company=company) | Q(company__isnull=True))
        else:
            vt_qs = vt_qs.filter(company__isnull=True)
        self.fields['vehicle_type'].queryset = vt_qs.order_by('name')
        self.fields['emission_standard'].queryset = EmissionStandard.objects.filter(
            is_active=True, is_deleted=False
        ).order_by('validity_months', 'name')
        self.fields['emission_standard'].empty_label = '-- Select Emission Standard (Optional) --'
        self.fields['emission_standard'].required = False


class SchemeTypeForm(forms.ModelForm):
    class Meta:
        model = SchemeType
        fields = ['name']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Scheme Type Name'})
        }
        

class ExpenseHeadForm(forms.ModelForm):
    class Meta:
        model = ExpenseHead
        fields = ['name']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Expense Head Name'})
        }


class VehicleColorForm(forms.ModelForm):
    class Meta:
        model = VehicleColor
        fields = ['name']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Color Name'})
        }


class VehicleMakeForm(forms.ModelForm):
    class Meta:
        model = VehicleMake
        fields = ['name', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Make Name (e.g. Honda, Toyota)'}),
        }


class VehicleBrandModelForm(forms.ModelForm):
    class Meta:
        model = VehicleBrandModel
        fields = ['vehicle_type_model', 'make', 'name', 'is_active']
        widgets = {
            'vehicle_type_model': forms.Select(attrs={'class': 'form-control'}),
            'make': forms.Select(attrs={'class': 'form-control'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Model Name (e.g. City, Virtus)'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['vehicle_type_model'].queryset = VehicleTypeModel.objects.filter(is_deleted=False).order_by('vehicle_type__name', 'name')
        self.fields['make'].queryset = VehicleMake.objects.filter(is_deleted=False, is_active=True).order_by('name')
        self.fields['make'].required = True
        self.fields['make'].empty_label = '-- Select Make --'


class SupplierForm(forms.ModelForm):
    class Meta:
        model = Supplier
        fields = ['branch', 'name', 'address', 'gst_no', 'phone_no', 'supplier_type', 'credit_limit', 'credit_days', 'no_of_invoices', 'payables', 'is_active']
        widgets = {
            'branch': forms.Select(attrs={'class': 'form-control'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Supplier Name'}),
            'address': forms.Textarea(attrs={'class': 'form-control', 'placeholder': 'Supplier Address', 'rows': 3}),
            'gst_no': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'GST No. (Optional)'}),
            'phone_no': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Phone Number'}),
            'supplier_type': forms.Select(attrs={'class': 'form-control', 'id': 'id_supplier_type'}),
            'credit_limit': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'Credit Limit (₹)', 'step': '0.01'}),
            'credit_days': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'Credit Days (e.g. 30)', 'min': '0'}),
            'no_of_invoices': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'Max Credit Invoices', 'min': '0'}),
            'payables': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'Opening Payables (₹)', 'step': '0.01'}),
        }

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)
        if company:
            from client_management.models import Branch
            self.fields['branch'].queryset = Branch.objects.filter(company=company, is_deleted=False).order_by('name')
            self.fields['branch'].empty_label = '-- All Branches (Company Level) --'
            self.fields['branch'].required = False
        else:
            self.fields['branch'].widget = forms.HiddenInput()
            self.fields['branch'].required = False


class OilBrandForm(forms.ModelForm):
    class Meta:
        model = OilBrand
        fields = ['name', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Castrol, Mobil 1, Shell, Total, Motul'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class OilFilterBrandForm(forms.ModelForm):
    class Meta:
        model = OilFilterBrand
        fields = ['name', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Bosch, Mann, FRAM, Mobil 1, Wix, Denso'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class OilFilterForm(forms.ModelForm):
    class Meta:
        model = OilFilter
        fields = ['oil_filter_brand', 'name', 'price', 'running_km', 'stock_qty', 'is_active']
        widgets = {
            'oil_filter_brand': forms.Select(attrs={'class': 'form-control'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Part No / Filter Model e.g. OF-101'}),
            'price': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 250.00', 'step': '0.01', 'min': '0'}),
            'running_km': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 5000', 'min': '0'}),
            'stock_qty': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 10', 'min': '0'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['oil_filter_brand'].queryset = OilFilterBrand.objects.filter(is_active=True, is_deleted=False).order_by('name')
        self.fields['oil_filter_brand'].empty_label = '-- Select Oil Filter Brand --'
        self.fields['oil_filter_brand'].required = True
        self.fields['name'].required = True
        self.fields['price'].required = True
        self.fields['running_km'].required = True
        self.fields['running_km'].label = "Running KM"
        self.fields['stock_qty'].required = False
        self.fields['stock_qty'].label = "Stock Quantity (Units)"
        self.fields['stock_qty'].help_text = "Current available units in stock"


class OilGradeForm(forms.ModelForm):
    class Meta:
        model = OilGrade
        fields = ['name', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 5W-30, 10W-40, 15W-40, 0W-20, 20W-50'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class OilProductForm(forms.ModelForm):
    class Meta:
        model = OilProduct
        fields = [
            'category', 'oil_brand', 'oil_grade', 'name', 'vehicle_type', 'vehicle_make',
            'price_per_litre', 'recommended_qty_litres', 'oil_run_km',
            'for_petrol', 'for_diesel', 'oil_run_days', 'is_active'
        ]
        widgets = {
            'category': forms.Select(attrs={'class': 'form-control'}),
            'oil_brand': forms.Select(attrs={'class': 'form-control'}),
            'oil_grade': forms.Select(attrs={'class': 'form-control'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Product name (e.g. GTX, Edge, Helix)'}),
            'vehicle_type': forms.Select(attrs={'class': 'form-control'}),
            'vehicle_make': forms.Select(attrs={'class': 'form-control'}),
            'price_per_litre': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 450.00', 'step': '0.01', 'min': '0'}),
            'recommended_qty_litres': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 4.0 (optional)', 'step': '0.1', 'min': '0'}),
            'oil_run_km': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 5000', 'min': '0'}),
            'for_petrol': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'for_diesel': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'oil_run_days': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 30, 90, 180', 'min': '0'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['oil_brand'].queryset = OilBrand.objects.filter(is_active=True, is_deleted=False).order_by('name')
        self.fields['oil_grade'].queryset = OilGrade.objects.filter(is_active=True, is_deleted=False).order_by('name')
        self.fields['vehicle_type'].queryset = VehicleType.objects.filter(is_active=True, is_deleted=False).order_by('name')
        self.fields['vehicle_make'].queryset = VehicleMake.objects.filter(is_active=True, is_deleted=False).order_by('name')
        
        self.fields['oil_brand'].empty_label = '-- Select Oil Brand --'
        self.fields['oil_grade'].empty_label = '-- Select Oil Grade --'
        self.fields['vehicle_type'].empty_label = '-- All Vehicle Types --'
        self.fields['vehicle_make'].empty_label = '-- All Vehicle Makes --'
        
        self.fields['oil_brand'].required = True
        self.fields['oil_grade'].required = True
        self.fields['name'].required = False
        self.fields['vehicle_type'].required = False
        self.fields['vehicle_make'].required = False
        self.fields['recommended_qty_litres'].required = True
        self.fields['recommended_qty_litres'].label = "Volume (Litres)"
        self.fields['recommended_qty_litres'].help_text = "Volume in litres (e.g. 1.0, 3.0)"
        self.fields['oil_run_km'].required = True
        self.fields['oil_run_km'].label = "Lifespan (KM)"
        self.fields['oil_run_km'].help_text = "Number of KM this oil lasts (e.g. 5000)"


class TyreBrandForm(forms.ModelForm):
    class Meta:
        model = TyreBrand
        fields = ['brand', 'is_active']
        widgets = {
            'brand': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. MRF, Apollo, Bridgestone, CEAT'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class TyreForm(forms.ModelForm):
    class Meta:
        model = Tyre
        fields = ['tyre_brand', 'name', 'size', 'price', 'stock_qty', 'running_km', 'pattern_type', 'is_active']
        widgets = {
            'tyre_brand': forms.Select(attrs={'class': 'form-control'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. ZLX, Earth-1, Turanza, SecuraDrive'}),
            'size': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 185/65 R15, 195/55 R16, 205/65 R16'}),
            'price': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 4500.00', 'step': '0.01', 'min': '0'}),
            'stock_qty': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 8', 'min': '0'}),
            'running_km': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 40000', 'min': '0'}),
            'pattern_type': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Tubeless, Radial, All-Terrain'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)
        qs = TyreBrand.objects.filter(is_active=True, is_deleted=False)
        if company:
            qs = qs.filter(company=company)
        self.fields['tyre_brand'].queryset = qs.order_by('brand')
        self.fields['tyre_brand'].empty_label = '-- Select Tyre Brand --'
        self.fields['tyre_brand'].required = True
        self.fields['name'].required = True
        self.fields['size'].required = True
        self.fields['price'].required = True
        self.fields['stock_qty'].required = False
        self.fields['stock_qty'].label = "Stock Quantity (Units)"
        self.fields['running_km'].required = False
        self.fields['running_km'].label = "Lifespan / Warranty (KM)"
        self.fields['pattern_type'].required = False
        self.fields['pattern_type'].label = "Pattern / Type (Optional)"


class OilProductPriceForm(forms.ModelForm):
    class Meta:
        model = OilProductPrice
        fields = ['oil_product', 'vehicle_type', 'vehicle_make', 'price_per_litre', 'recommended_qty_litres', 'is_active']
        widgets = {
            'oil_product': forms.Select(attrs={'class': 'form-control'}),
            'vehicle_type': forms.Select(attrs={'class': 'form-control'}),
            'vehicle_make': forms.Select(attrs={'class': 'form-control'}),
            'price_per_litre': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 450.00', 'step': '0.01', 'min': '0'}),
            'recommended_qty_litres': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 1.0, 3.0', 'step': '0.1', 'min': '0'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)
        if company:
            self.fields['oil_product'].queryset = OilProduct.objects.filter(
                company=company, is_active=True, is_deleted=False
            ).order_by('brand', 'name')
        self.fields['vehicle_type'].queryset = VehicleType.objects.filter(
            is_active=True, is_deleted=False
        ).order_by('name')
        self.fields['vehicle_make'].queryset = VehicleMake.objects.filter(
            is_active=True, is_deleted=False
        ).order_by('name')
        self.fields['vehicle_type'].required = False
        self.fields['vehicle_make'].required = False
        self.fields['vehicle_type'].empty_label = '-- All Vehicle Types --'
        self.fields['vehicle_make'].empty_label = '-- All Makes --'
        self.fields['recommended_qty_litres'].required = False
        self.fields['recommended_qty_litres'].label = "Volume (Litres)"


class BatteryMakeForm(forms.ModelForm):
    class Meta:
        model = BatteryMake
        fields = ['name', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Amaron, Exide, SF Sonic, Tata Green, Bosch'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class BatteryAmpereForm(forms.ModelForm):
    class Meta:
        model = BatteryAmpere
        fields = ['name', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 35 Ah, 45 Ah, 60 Ah, 75 Ah, 100 Ah'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class BatterySegmentForm(forms.ModelForm):
    class Meta:
        model = BatterySegment
        fields = ['name', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Tubular, Lithium-ion, SMF, VRLA, Conventional Lead-Acid'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class BatteryForm(forms.ModelForm):
    class Meta:
        model = Battery
        fields = ['make', 'ampere', 'segment', 'warranty_years', 'price', 'stock_qty', 'is_active']
        widgets = {
            'make': forms.Select(attrs={'class': 'form-control'}),
            'ampere': forms.Select(attrs={'class': 'form-control'}),
            'segment': forms.Select(attrs={'class': 'form-control'}),
            'warranty_years': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 1.0, 2.0, 3.0, 5.0', 'step': '0.5', 'min': '0'}),
            'price': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 4500.00', 'step': '0.01', 'min': '0'}),
            'stock_qty': forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 10', 'min': '0'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['make'].queryset = BatteryMake.objects.filter(is_active=True, is_deleted=False).order_by('name')
        self.fields['ampere'].queryset = BatteryAmpere.objects.filter(is_active=True, is_deleted=False).order_by('name')
        self.fields['segment'].queryset = BatterySegment.objects.filter(is_active=True, is_deleted=False).order_by('name')

        self.fields['make'].empty_label = '-- Select Battery Make --'
        self.fields['ampere'].empty_label = '-- Select Battery Ampere --'
        self.fields['segment'].empty_label = '-- Select Battery Segment --'

        self.fields['make'].required = True
        self.fields['ampere'].required = True
        self.fields['segment'].required = True
        self.fields['warranty_years'].required = True
        self.fields['warranty_years'].label = "Warranty (Years)"
        self.fields['price'].required = True
        self.fields['price'].label = "Price (₹)"
        self.fields['stock_qty'].required = False
        self.fields['stock_qty'].label = "Stock Quantity (Units)"


class InsuranceCompanyForm(forms.ModelForm):
    class Meta:
        model = InsuranceCompany
        fields = ['name', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. ICICI Lombard, HDFC ERGO, Tata AIG'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class BankAccountForm(forms.ModelForm):
    class Meta:
        model = BankAccount
        fields = ['branch', 'bank_name', 'account_number', 'ifsc_code', 'bank_branch', 'opening_balance', 'is_active']
        widgets = {
            'branch': forms.Select(attrs={'class': 'form-control'}),
            'bank_name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. State Bank of India, HDFC Bank'}),
            'account_number': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 123456789012'}),
            'ifsc_code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. SBIN0001234 / Swift / IBAN'}),
            'bank_branch': forms.TextInput(attrs={'class': 'form-control', 'placeholder': "e.g. Downtown Branch, MG Road"}),
            'opening_balance': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'placeholder': '0.00'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        self.company = kwargs.pop('company', None)
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

        if self.company:
            self.fields['branch'].queryset = Branch.objects.filter(company=self.company, is_deleted=False).order_by('name')
        else:
            self.fields['branch'].queryset = Branch.objects.filter(is_deleted=False).order_by('name')

        self.fields['branch'].empty_label = "-- All Branches / Head Office --"
        self.fields['branch'].required = False
        self.fields['ifsc_code'].required = False
        self.fields['bank_branch'].required = False
        self.fields['bank_name'].required = True
        self.fields['account_number'].required = True
        self.fields['opening_balance'].required = True


class SmokeTestValidityForm(forms.ModelForm):
    """Form for configuring smoke test validity value and Month/Year unit."""
    class Meta:
        model = SmokeTestValidity
        fields = ['validity_value', 'validity_unit', 'is_active']
        widgets = {
            'validity_value': forms.NumberInput(attrs={
                'class': 'form-control',
                'placeholder': 'e.g. 3, 6, 1, 2',
                'min': '1',
            }),
            'validity_unit': forms.Select(attrs={'class': 'form-control'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def clean_validity_value(self):
        val = self.cleaned_data.get('validity_value')
        if not val or val < 1:
            raise forms.ValidationError("Validity must be at least 1.")
        return val
