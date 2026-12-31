from django.urls import path
from . import views
from . import api_views

urlpatterns = [
    path('client/', views.client_list, name='client_list'),
    path('client/activity/', views.client_activity_list, name='client_activity_list'),
    path('client/create/', views.client_create, name='client_create'),
    path('client/edit/<uuid:id>/', views.client_edit, name='client_edit'),
    path('client/delete/<uuid:id>/', views.client_delete, name='client_delete'),
    path('company/profile/edit/', views.company_profile_edit, name='company_profile_edit'),
    path('ajax/states/', views.ajax_get_states, name='ajax_get_states'),
    path('ajax/areas/', views.ajax_get_areas, name='ajax_get_areas'),
    path('ajax/district/', views.ajax_get_districts, name='ajax_get_districts'),
    
    # Subscription
    path('subscription/', views.subscription_list, name='subscription_list'),
    path('subscription/create/', views.subscription_create, name='subscription_create'),
    path('subscription/edit/<uuid:id>/', views.subscription_edit, name='subscription_edit'),
    path('subscription/delete/<uuid:id>/', views.subscription_delete, name='subscription_delete'),
    path('subscription/expired/', views.subscription_expired_list, name='subscription_expired_list'),
    path('subscription/renew/<uuid:client_id>/', views.subscription_renew, name='subscription_renew'),
    path('subscription/renewals/transactions/', views.renewal_transaction_list, name='renewal_transaction_list'),

    # Branch Management
    path('branch/', views.branch_list, name='branch_list'),
    path('branch/create/', views.branch_create, name='branch_create'),
    path('branch/edit/<uuid:id>/', views.branch_edit, name='branch_edit'),
    path('branch/delete/<uuid:id>/', views.branch_delete, name='branch_delete'),
    path('branch/configure-services/<uuid:id>/', views.branch_services_configure, name='branch_services_configure'),
    path('services/enable-categories/', views.branch_services_configure, name='enable_categories'),
    path('services/enable-categories/<uuid:id>/', views.branch_services_configure, name='enable_categories_branch'),


    # Staff Management
    path('staff/', views.staff_list, name='staff_list'),
    path('staff/create/', views.staff_create, name='staff_create'),
    path('staff/edit/<uuid:id>/', views.staff_edit, name='staff_edit'),
    path('staff/delete/<uuid:id>/', views.staff_delete, name='staff_delete'),
    path('master/designations/', views.designation_list, name='designation_list'),
    path('master/designations/create/', views.designation_create, name='designation_create'),
    path('master/designations/edit/<uuid:id>/', views.designation_edit, name='designation_edit'),
    path('master/designations/delete/<uuid:id>/', views.designation_delete, name='designation_delete'),
    path('staff/salary/', views.staff_salary_list, name='staff_salary_list'),
    path('staff/salary/edit/<uuid:id>/', views.staff_salary_edit, name='staff_salary_edit'),

    # Staff Payslips
    path('staff/payslips/', views.staff_payslip_list, name='staff_payslip_list'),
    path('staff/payslips/pay/', views.staff_payslip_quick_pay, name='staff_payslip_quick_pay'),
    path('staff/payslips/<uuid:staff_id>/<int:year>/<int:month>/', views.staff_payslip_detail, name='staff_payslip_detail'),
    path('staff/payslips/<uuid:staff_id>/<int:year>/<int:month>/pdf/', views.staff_payslip_pdf, name='staff_payslip_pdf'),

    # Staff Leaves
    path('staff/leaves/', views.staff_leave_list, name='staff_leave_list'),
    path('staff/leaves/create/', views.staff_leave_create, name='staff_leave_create'),
    path('staff/leaves/edit/<uuid:id>/', views.staff_leave_edit, name='staff_leave_edit'),
    path('staff/leaves/delete/<uuid:id>/', views.staff_leave_delete, name='staff_leave_delete'),

    # Stock Management
    path('stock/', views.stock_list, name='stock_list'),
    path('stock/sample-excel/', views.stock_sample_excel, name='stock_sample_excel'),
    path('stock/import-excel/', views.stock_import_excel, name='stock_import_excel'),
    path('purchased-stock/', views.purchased_stock_list, name='purchased_stock_list'),
    path('stock-consumption-report/', views.stock_consumption_report, name='stock_consumption_report'),
    path('stock/create/', views.stock_create, name='stock_create'),
    path('stock/edit/<uuid:id>/', views.stock_edit, name='stock_edit'),
    path('stock/delete/<uuid:id>/', views.stock_delete, name='stock_delete'),
    path('stock/delete-all/', views.stock_delete_all, name='stock_delete_all'),

    # Customer Type
    path('customer-type/', views.customer_type_list, name='customer_type_list'),
    path('customer-type/create/', views.customer_type_create, name='customer_type_create'),
    path('customer-type/edit/<uuid:id>/', views.customer_type_edit, name='customer_type_edit'),
    path('customer-type/delete/<uuid:id>/', views.customer_type_delete, name='customer_type_delete'),

    # Customer Management
    path('customer/', views.customer_list, name='customer_list'),
    path('customer/create/', views.customer_create, name='customer_create'),
    path('customer/edit/<uuid:id>/', views.customer_edit, name='customer_edit'),
    path('customer/delete/<uuid:id>/', views.customer_delete, name='customer_delete'),
    path('customer/import-excel/', views.customer_import_excel, name='customer_import_excel'),
    path('customer/sample-excel/', views.customer_sample_excel, name='customer_sample_excel'),
    path('ajax/load-vehicle-models/', views.ajax_load_vehicle_models, name='ajax_load_vehicle_models'),
    path('ajax/load-makes/', views.ajax_load_makes, name='ajax_load_makes'),
    path('ajax/load-brand-models/', views.ajax_load_brand_models, name='ajax_load_brand_models'),

    # Scheme Management
    path('scheme/', views.scheme_list, name='scheme_list'),
    path('scheme/usages/', views.scheme_usage_list, name='scheme_usage_list'),
    path('scheme/create/', views.scheme_create, name='scheme_create'),
    path('scheme/edit/<uuid:id>/', views.scheme_edit, name='scheme_edit'),
    path('scheme/delete/<uuid:id>/', views.scheme_delete, name='scheme_delete'),
    path('scheme/detail/<uuid:id>/', views.scheme_detail, name='scheme_detail'),
    path('scheme/<uuid:scheme_id>/voucher/add/', views.voucher_add, name='voucher_add'),
    path('voucher/delete/<uuid:voucher_id>/', views.voucher_delete, name='voucher_delete'),

    # Vehicle Management
    path('customer-vehicle/', views.customer_vehicle_list, name='customer_vehicle_list'),
    path('customer-vehicle/create/', views.customer_vehicle_create, name='customer_vehicle_create'),
    path('customer-vehicle/invoice-add/', views.invoice_add_customer_vehicle, name='invoice_add_customer_vehicle'),
    path('customer-vehicle/edit/<uuid:pk>/', views.customer_vehicle_edit, name='customer_vehicle_edit'),
    path('customer-vehicle/delete/<uuid:pk>/', views.customer_vehicle_delete, name='customer_vehicle_delete'),
    path('branch/vehicle-types/', views.branch_vehicle_type_manage, name='branch_vehicle_type_manage'),

    # Mobile API Endpoints
    path('api/permissions/', api_views.api_get_my_permissions, name='api_get_my_permissions'),
    path('api/login/', api_views.api_login, name='api_login'),
    path('api/user/ping/', api_views.api_ping_app_open, name='api_ping_app_open'),

    path('api/customer/search/', api_views.api_customer_search, name='api_customer_search'),
    path('api/customer/search-list/', api_views.api_customer_search_list, name='api_customer_search_list'),
    path('api/invoice/services/', api_views.api_get_services, name='api_get_services'),
    path('api/invoice/create/', api_views.api_create_invoice, name='api_create_invoice'),
    path('api/invoice/update/', api_views.api_update_invoice, name='api_update_invoice'),
    path('api/invoice/send-whatsapp/', api_views.api_send_invoice_whatsapp, name='api_send_invoice_whatsapp'),
    path('api/customer/form-data/', api_views.api_get_form_data, name='api_get_form_data'),
    
    # Expense APIs
    path('api/expenses/heads/', api_views.api_get_expense_heads, name='api_get_expense_heads'),
    path('api/expenses/items-by-head/', api_views.api_get_expense_items_by_head, name='api_get_expense_items_by_head'),
    path('api/expenses/create/', api_views.api_create_expense_entry, name='api_create_expense_entry'),
    path('api/expenses/list/', api_views.api_get_all_expenses, name='api_get_all_expenses'),
    path('api/expenses/delete/', api_views.api_delete_expense_entry, name='api_delete_expense_entry'),
    
    # Supplier APIs
    path('api/supplier/list/', api_views.api_list_suppliers, name='api_list_suppliers'),
    path('api/supplier/create/', api_views.api_create_supplier, name='api_create_supplier'),
    path('api/supplier/delete/', api_views.api_delete_supplier, name='api_delete_supplier'),
    
    # Purchase Expense APIs
    path('api/purchase-expenses/list/', api_views.api_list_purchase_expenses, name='api_list_purchase_expenses'),
    path('api/purchase-expenses/update-payment/', api_views.api_update_purchase_expense_payment, name='api_update_purchase_expense_payment'),
    
    # Staff Leaves APIs
    path('api/staff/list/', api_views.api_get_staff_list, name='api_get_staff_list'),
    path('api/staff/leaves/', api_views.api_get_staff_leaves, name='api_get_staff_leaves'),
    path('api/staff/leaves/create/', api_views.api_create_staff_leave, name='api_create_staff_leave'),

    path('api/customer/add/', api_views.api_add_customer, name='api_add_customer'),
    path('api/customer/list/', api_views.api_list_customers, name='api_list_customers'),
    path('api/customer/inactive/', api_views.api_inactive_customers, name='api_inactive_customers'),
    path('api/customer/get/', api_views.api_get_customer, name='api_get_customer'),
    path('api/customer/edit/', api_views.api_edit_customer, name='api_edit_customer'),
    path('api/customer/delete/', api_views.api_delete_customer, name='api_delete_customer'),
    path('api/vehicle/search/', api_views.api_vehicle_search, name='api_vehicle_search'),
    path('api/vehicle/search-list/', api_views.api_vehicle_search_list, name='api_vehicle_search_list'),
    path('api/vehicle-insurances/', api_views.api_vehicle_insurances, name='api_vehicle_insurances'),
    path('api/vehicle-insurances/send-reminder/', api_views.api_send_vehicle_insurance_reminder, name='api_send_vehicle_insurance_reminder'),
    path('api/whatsapp/templates/', api_views.api_whatsapp_templates, name='api_whatsapp_templates'),
    path('api/whatsapp/broadcast/', api_views.api_whatsapp_broadcast, name='api_whatsapp_broadcast'),
    path('api/whatsapp/broadcast/status/', api_views.api_whatsapp_broadcast_status, name='api_whatsapp_broadcast_status_list'),
    path('api/whatsapp/broadcast/status/<uuid:campaign_id>/', api_views.api_whatsapp_broadcast_status, name='api_whatsapp_broadcast_status'),
    path('api/whatsapp/broadcast/retry/', api_views.api_whatsapp_broadcast_retry, name='api_whatsapp_broadcast_retry'),
    path('api/dashboard/stats/', api_views.api_dashboard_stats, name='api_dashboard_stats'),
    path('api/dashboard/whatsapp-credit/', api_views.api_dashboard_whatsapp_credit, name='api_dashboard_whatsapp_credit'),
    path('api/company/branches/', api_views.api_company_branches, name='api_company_branches'),
    path('api/schemes/available/', api_views.api_available_schemes, name='api_available_schemes'),
    path('api/schemes/branch/', api_views.api_branch_schemes, name='api_branch_schemes'),
    path('api/schemes/options/', api_views.api_scheme_options, name='api_scheme_options'),
    path('api/schemes/create/', api_views.api_create_scheme, name='api_create_scheme'),
    path('api/schemes/validate-voucher/', api_views.api_validate_voucher, name='api_validate_voucher'),

    # Reports
    path('api/reports/jobs/', api_views.api_report_jobs, name='api_report_jobs'),
    path('api/reports/scheme-beneficiary/', api_views.api_report_scheme_beneficiary, name='api_report_scheme_beneficiary'),
    path('api/reports/collection/', api_views.api_report_collection, name='api_report_collection'),
    path('api/reports/outstanding/', api_views.api_report_outstanding, name='api_report_outstanding'),
    path('api/reports/bookings/', api_views.api_report_bookings, name='api_report_bookings'),
    path('api/reports/cancellations/', api_views.api_report_cancellations, name='api_report_cancellations'),
    path('api/reports/service-type/', api_views.api_report_service_type, name='api_report_service_type'),
    path('api/reports/service-type/detail/', api_views.api_report_service_type_detail, name='api_report_service_type_detail'),
    path('api/reports/service-type/vehicle-breakdown/', api_views.api_report_service_type_vehicle_breakdown, name='api_report_service_type_vehicle_breakdown'),
    path('api/reports/profit-loss/', api_views.api_report_profit_loss, name='api_report_profit_loss'),
    path('api/reports/daywise/', api_views.api_report_daywise_consolidated, name='api_report_daywise_consolidated'),
    path('api/reports/stock-consumption/', api_views.api_report_stock_consumption, name='api_report_stock_consumption'),
    path('api/reports/stock-movement/', api_views.api_report_stock_movement, name='api_report_stock_movement'),
    path('api/reports/staff-income/', api_views.api_report_staff_income, name='api_report_staff_income'),



    # Complaint Management
    path('api/complaint-types/', api_views.api_list_complaint_types, name='api_list_complaint_types'),
    path('api/complaint-types/create/', api_views.api_create_complaint_type, name='api_create_complaint_type'),
    path('api/complaints/create/', api_views.api_create_complaint, name='api_create_complaint'),
    path('api/complaints/list/', api_views.api_list_complaints, name='api_list_complaints'),
    path('api/complaints/update-status/', api_views.api_update_complaint_status, name='api_update_complaint_status'),

    # Complaint Web views
    path('complaint/', views.complaint_list, name='complaint_list'),
    path('complaint/create/', views.complaint_create, name='complaint_create'),
    path('complaint/resolve/<uuid:id>/', views.complaint_resolve, name='complaint_resolve'),
    path('complaint/type/create/', views.complaint_type_create, name='complaint_type_create'),

    # Company Web Settings (WhatsApp & Template & Other Integrations)
    path('settings/whatsapp/', views.whatsapp_settings, name='whatsapp_settings'),
    path('settings/whatsapp/deploy-templates/', views.company_whatsapp_deploy, name='company_whatsapp_deploy'),
    path('settings/whatsapp/deploy-single-template/', views.company_whatsapp_deploy_single_template, name='company_whatsapp_deploy_single_template'),
    path('settings/templates/', views.whatsapp_template_list, name='whatsapp_template_list'),
    path('settings/templates/create/', views.whatsapp_template_create, name='whatsapp_template_create'),
    path('settings/templates/edit/<uuid:id>/', views.whatsapp_template_edit, name='whatsapp_template_edit'),
    path('settings/templates/delete/<uuid:id>/', views.whatsapp_template_delete, name='whatsapp_template_delete'),
    
    # Superadmin WhatsApp Template Automation
    path('superadmin/whatsapp-automation/', views.superadmin_whatsapp_hub, name='superadmin_whatsapp_hub'),
    path('superadmin/whatsapp-automation/deploy/', views.superadmin_whatsapp_deploy, name='superadmin_whatsapp_deploy'),
    path('superadmin/whatsapp-automation/deploy-single/', views.superadmin_whatsapp_deploy_single, name='superadmin_whatsapp_deploy_single'),
    path('settings/whatsapp/types/', views.whatsapp_type_list, name='whatsapp_type_list'),
    path('settings/whatsapp/types/create/', views.whatsapp_type_create, name='whatsapp_type_create'),
    path('settings/whatsapp/types/edit/<uuid:id>/', views.whatsapp_type_edit, name='whatsapp_type_edit'),
    path('settings/whatsapp/types/delete/<uuid:id>/', views.whatsapp_type_delete, name='whatsapp_type_delete'),
    path('settings/whatsapp/compose/', views.whatsapp_compose, name='whatsapp_compose'),
    path('settings/whatsapp/sent-report/', views.whatsapp_sent_report, name='whatsapp_sent_report'),
    path('settings/firebase/', views.firebase_settings, name='firebase_settings'),
    path('settings/bulk-sms/', views.bulk_sms_settings, name='bulk_sms_settings'),
    path('settings/gmail-credentials/', views.gmail_credentials, name='gmail_credentials'),
    
    path('customer-ledger/', views.customer_ledger, name='customer_ledger'),
    path('customer-ledger/search-ajax/', views.customer_search_ajax, name='customer_search_ajax'),
    path('customer-ledger/pdf/', views.customer_statement_pdf, name='customer_statement_pdf'),
    path('customer-ledger/statement-modal/<uuid:customer_id>/', views.customer_statement_modal_ajax, name='customer_statement_modal_ajax'),
    path('inactive-customer/', views.inactive_customer, name='inactive_customer'),
    path('new-customer/', views.new_customer, name='new_customer'),
    
    # Purchase Requests
    path('purchase-requests/', views.purchase_request_list, name='purchase_request_list'),
    path('purchase-requests/create/', views.purchase_request_create, name='purchase_request_create'),
    path('purchase-requests/edit/<uuid:id>/', views.purchase_request_edit, name='purchase_request_edit'),
    path('purchase-requests/delete/<uuid:id>/', views.purchase_request_delete, name='purchase_request_delete'),
    path('purchase-requests/approve/<uuid:id>/', views.purchase_request_approve, name='purchase_request_approve'),
    path('purchase-requests/reject/<uuid:id>/', views.purchase_request_reject, name='purchase_request_reject'),
    
    # Extras Master (Web Admin)
    path('extras/', views.extras_list, name='extras_list'),
    path('extras/create/', views.extras_create, name='extras_create'),
    path('extras/edit/<uuid:id>/', views.extras_edit, name='extras_edit'),
    path('extras/delete/<uuid:id>/', views.extras_delete, name='extras_delete'),

    path('api/stock/list/', api_views.api_get_stock_list, name='api_get_stock_list'),
    path('api/stock-groups/list/', api_views.api_get_stock_groups, name='api_get_stock_groups'),
    path('api/purchase-requests/list/', api_views.api_get_purchase_requests, name='api_get_purchase_requests'),
    path('api/purchase-requests/create/', api_views.api_create_purchase_request, name='api_create_purchase_request'),
    path('api/expenses/heads/create/', api_views.api_create_expense_head, name='api_create_expense_head'),
    path('api/stock/create/', api_views.api_create_stock, name='api_create_stock'),
    path('api/extras/list/', api_views.api_get_extras_list, name='api_get_extras_list'),
    path('api/extras/remarks/save/', api_views.api_save_extra_remark, name='api_save_extra_remark'),
    path('api/service-categories/', api_views.api_get_service_categories, name='api_get_service_categories'),

    path('api/extras/create/', api_views.api_create_extra, name='api_create_extra'),
    path('api/new-job/today-queue/', api_views.api_new_job_today_queue, name='api_new_job_today_queue'),
    path('api/new-job/today-queue/add/', api_views.api_new_job_today_queue_add, name='api_new_job_today_queue_add'),
    path('api/new-job/today-queue/remove/', api_views.api_new_job_today_queue_remove, name='api_new_job_today_queue_remove'),
    path('api/extras/edit/<uuid:id>/', api_views.api_edit_extra, name='api_edit_extra'),
    path('api/extras/edit/', api_views.api_edit_extra, name='api_edit_extra_body'),
    path('api/extras/delete/<uuid:id>/', api_views.api_delete_extra, name='api_delete_extra'),
    path('api/extras/delete/', api_views.api_delete_extra, name='api_delete_extra_body'),
    path('api/reports/expense-head-wise/', api_views.api_report_expense_head_wise, name='api_report_expense_head_wise'),
    path('api/expenses/heads/edit/<uuid:id>/', api_views.api_edit_expense_head, name='api_edit_expense_head'),
    path('api/expenses/heads/delete/<uuid:id>/', api_views.api_delete_expense_head, name='api_delete_expense_head'),
    path('api/stock/edit/<uuid:id>/', api_views.api_edit_stock, name='api_edit_stock'),
    path('api/stock/delete/<uuid:id>/', api_views.api_delete_stock, name='api_delete_stock'),
    path('api/stock/adjust/', api_views.api_stock_adjust, name='api_stock_adjust'),
    path('api/stock/transactions/', api_views.api_stock_transactions, name='api_stock_transactions'),
    path('api/reports/expense-head-wise/detail/', api_views.api_report_expense_head_detail, name='api_report_expense_head_detail'),
    path('api/reports/leave/', api_views.api_report_leave, name='api_report_leave'),

    # Multi-Category Service Platform APIs
    path('api/oil-products/', api_views.api_oil_products, name='api_oil_products'),
    path('api/oil-filters/', api_views.api_oil_filters, name='api_oil_filters'),
    path('api/oil-price/', api_views.api_get_oil_price, name='api_get_oil_price'),
    path('api/tyre-brands/', api_views.api_tyre_brands, name='api_tyre_brands'),
    path('api/tyres/', api_views.api_tyres, name='api_tyres'),
    path('api/oil-stock/', api_views.api_oil_stock, name='api_oil_stock'),
    path('api/vehicle-service-history/<uuid:vehicle_id>/', api_views.api_vehicle_service_history, name='api_vehicle_service_history'),
    path('api/branch-categories/', api_views.api_branch_categories, name='api_branch_categories'),

    # Quotation APIs
    path('api/quotation/create/', api_views.api_create_quotation, name='api_create_quotation'),
    path('api/quotation/list/', api_views.api_get_quotation_list, name='api_get_quotation_list'),
    path('api/quotation/detail/<uuid:quotation_id>/', api_views.api_get_quotation_detail, name='api_get_quotation_detail'),
    path('api/quotation/detail/', api_views.api_get_quotation_detail, name='api_get_quotation_detail_param'),
    path('api/quotation/edit/<uuid:quotation_id>/', api_views.api_update_quotation, name='api_update_quotation'),
    path('api/quotation/edit/', api_views.api_update_quotation, name='api_update_quotation_param'),
    path('api/quotation/delete/<uuid:quotation_id>/', api_views.api_delete_quotation, name='api_delete_quotation'),
    path('api/quotation/<uuid:quotation_id>/delete/', api_views.api_delete_quotation, name='api_delete_quotation_alt'),
    path('api/quotation/delete/', api_views.api_delete_quotation, name='api_delete_quotation_body'),

    # Battery Master & Stock APIs
    path('api/battery-makes/', api_views.api_battery_makes, name='api_battery_makes'),
    path('api/battery-amperes/', api_views.api_battery_amperes, name='api_battery_amperes'),
    path('api/battery-segments/', api_views.api_battery_segments, name='api_battery_segments'),
    path('api/batteries/', api_views.api_batteries, name='api_batteries'),

    # ERP Purchase & Payables APIs
    path('api/erp/purchase-invoice/create/', api_views.api_create_purchase_invoice, name='api_create_purchase_invoice'),
    path('api/erp/purchase-invoices/list/', api_views.api_get_purchase_invoices, name='api_get_purchase_invoices'),
    path('api/erp/suppliers-payables/', api_views.api_get_suppliers_payables, name='api_get_suppliers_payables'),
    path('api/erp/supplier-payment/create/', api_views.api_create_supplier_payment, name='api_create_supplier_payment'),

    # Tally Integration APIs
    path('api/tally/invoices/', api_views.api_tally_invoices, name='api_tally_invoices'),
    path('api/tally/receipts/', api_views.api_tally_receipts, name='api_tally_receipts'),
    path('api/tally/customers/', api_views.api_tally_customers, name='api_tally_customers'),
    path('api/tally/stockitems/', api_views.api_tally_stockitems, name='api_tally_stockitems'),
    path('api/tally/expenses/', api_views.api_tally_expenses, name='api_tally_expenses'),

    # Leads Management APIs
    path('api/leads/list/', api_views.api_leads_list, name='api_leads_list'),
    path('api/leads/create/', api_views.api_leads_create, name='api_leads_create'),
    path('api/leads/edit/<uuid:lead_id>/', api_views.api_leads_edit, name='api_leads_edit'),
    path('api/leads/edit/', api_views.api_leads_edit, name='api_leads_edit_body'),
    path('api/leads/delete/<uuid:lead_id>/', api_views.api_leads_delete, name='api_leads_delete'),
    path('api/leads/delete/', api_views.api_leads_delete, name='api_leads_delete_body'),
    path('api/leads/reminders/', api_views.api_leads_reminders, name='api_leads_reminders'),
    path('api/leads/<uuid:lead_id>/follow-ups/', api_views.api_lead_follow_up_create, name='api_lead_follow_up_create'),
    path('api/quotation/<uuid:quotation_id>/accept/', api_views.api_accept_quotation, name='api_accept_quotation'),

    # Insurance Module APIs
    path('api/insurance/customer-search/', api_views.api_insurance_customer_search, name='api_insurance_customer_search'),
    path('api/insurance/services/', api_views.api_insurance_services, name='api_insurance_services'),
    path('api/insurance/reminders/', api_views.api_insurance_reminders, name='api_insurance_reminders'),
    path('api/insurance-companies/', api_views.api_insurance_companies, name='api_insurance_companies'),
    path('api/insurance/companies/', api_views.api_insurance_companies, name='api_insurance_companies_alias'),

    # Vehicle Master APIs (app-side management)
    path('api/master/vehicle-makes/', api_views.api_vehicle_makes, name='api_vehicle_makes'),
    path('api/master/vehicle-brand-models/', api_views.api_vehicle_brand_models, name='api_vehicle_brand_models'),
    path('api/master/vehicle-types/', api_views.api_vehicle_types_list, name='api_vehicle_types_list'),
    path('api/master/vehicle-makes-by-type/', api_views.api_vehicle_makes_by_type, name='api_vehicle_makes_by_type'),

    # URL aliases in case ApiService.baseUrl (/api) is prepended with /api
    path('api/api/master/vehicle-makes/', api_views.api_vehicle_makes, name='api_api_vehicle_makes'),
    path('api/api/master/vehicle-brand-models/', api_views.api_vehicle_brand_models, name='api_api_vehicle_brand_models'),
    path('api/api/master/vehicle-types/', api_views.api_vehicle_types_list, name='api_api_vehicle_types_list'),
    # Credit Note APIs
    path('api/credit-notes/info/', api_views.api_credit_note_info, name='api_credit_note_info'),
    path('api/credit-notes/create/', api_views.api_create_credit_note, name='api_create_credit_note'),
    path('api/api/credit-notes/info/', api_views.api_credit_note_info, name='api_api_credit_note_info'),
    path('api/api/credit-notes/create/', api_views.api_create_credit_note, name='api_api_create_credit_note'),

    # Oil Brands & Grades APIs
    path('api/oil-brands/', api_views.api_oil_brands, name='api_oil_brands'),
    path('api/oil-brands/create/', api_views.api_oil_brands_create, name='api_oil_brands_create'),
    path('api/master/oil-brands/', api_views.api_oil_brands, name='api_master_oil_brands'),
    path('api/master/oil-brands/create/', api_views.api_oil_brands_create, name='api_master_oil_brands_create'),
    path('api/oil-grades/', api_views.api_oil_grades, name='api_oil_grades'),
    path('api/oil-grades/create/', api_views.api_oil_grades_create, name='api_oil_grades_create'),
    path('api/master/oil-grades/', api_views.api_oil_grades, name='api_master_oil_grades'),
    path('api/master/oil-grades/create/', api_views.api_oil_grades_create, name='api_master_oil_grades_create'),

    # Bank Accounts & Staff Payslip APIs
    path('api/bank-accounts/', api_views.api_get_bank_accounts, name='api_get_bank_accounts'),
    path('api/api/bank-accounts/', api_views.api_get_bank_accounts, name='api_api_get_bank_accounts'),
    path('api/staff/payslips/', api_views.api_staff_payslip_list, name='api_staff_payslip_list'),
    path('api/api/staff/payslips/', api_views.api_staff_payslip_list, name='api_api_staff_payslip_list'),
    path('api/staff/payslip/pdf/', api_views.api_staff_payslip_pdf, name='api_staff_payslip_pdf'),
    path('api/api/staff/payslip/pdf/', api_views.api_staff_payslip_pdf, name='api_api_staff_payslip_pdf'),
    path('api/staff/payslip/pay/', api_views.api_record_payslip_payment, name='api_record_payslip_payment'),
    path('api/api/staff/payslip/pay/', api_views.api_record_payslip_payment, name='api_api_record_payslip_payment'),
]




