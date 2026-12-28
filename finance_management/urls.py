from django.urls import path
from . import views

urlpatterns = [
    path('invoices/', views.invoice_list, name='invoice_list'),
    path('invoices/create/', views.invoice_create, name='invoice_create'),
    path('ajax/customer-vehicles/<uuid:customer_id>/', views.ajax_get_customer_vehicles, name='ajax_get_customer_vehicles'),
    path('outstanding/', views.outstanding_list, name='outstanding_list'),
    path('collection/', views.outstanding_list, name='collection_list'),
    path('outstanding/collect/<uuid:invoice_id>/', views.collect_payment, name='collect_payment'),
    path('collection/collect/<uuid:invoice_id>/', views.collect_payment, name='collection_collect'),
    path('api/invoice/list/', views.api_list_invoices, name='api_list_invoices'),

    # Sales & receipts (upstream)
    path('sales-report/', views.sales_report, name='sales_report'),
    path('invoice-receipt/<uuid:pk>/', views.invoice_receipt, name='invoice_receipt'),
    path('invoices/<uuid:pk>/whatsapp-share/', views.invoice_whatsapp_share, name='invoice_whatsapp_share'),
    path('invoices/<uuid:pk>/pdf/', views.invoice_pdf_view, name='invoice_pdf_view'),
    path('invoices/<uuid:pk>/thermal/', views.invoice_thermal_receipt, name='invoice_thermal_receipt'),
    path('receipt-list/', views.receipt_list, name='receipt_list'),
    path('receipt-create/', views.receipt_create, name='receipt_create'),

    # Mobile APIs (stash)
    path('api/outstanding/list/', views.api_outstanding_list, name='api_outstanding_list'),
    path('api/outstanding/collect/', views.api_collect_payment, name='api_collect_payment'),
    path('api/outstanding/customer-list/', views.api_customer_outstanding_list, name='api_customer_outstanding_list'),
    path('api/outstanding/customer-collect/', views.api_collect_customer_outstanding, name='api_collect_customer_outstanding'),
    path('api/receipt/list/', views.api_receipt_list, name='api_receipt_list'),
    path('api/invoice/delete/', views.api_delete_invoice, name='api_delete_invoice'),
    path('api/receipt/delete/', views.api_delete_receipt, name='api_delete_receipt'),
    
    path('reports/job-report/',views.job_report,name='job_report'),
    path('booking-report/', views.booking_report, name='booking_report'),
    path('cancellation-report/',views.cancellation_report,name='cancellation_report'),
    
    path('profit-report/',views.profit_report,name='profit_report'),
    path('reports/profit-report/pdf/',views.profit_report_pdf,name='profit_report_pdf'),
    path('expense-report/',views.expense_report,name='expense_report'),
    path('expense-head-report/',views.expense_head_report,name='expense_head_report'),
    path('expense-head-detail/<uuid:pk>/',views.expense_head_detail_report,name='expense_head_detail_report'),
    path('reports/daily-summary-report/', views.daily_summary_report, name='daily_summary_report'),
    path('reports/daily-summary-report/pdf/', views.daily_summary_report_pdf, name='daily_summary_report_pdf'),
    path('daily-summary-report/', views.daily_summary_report),
    path('api/reports/daily-summary/', views.api_report_daily_summary, name='api_report_daily_summary'),
    path('api/reports/daily-summary/pdf/', views.api_report_daily_summary_pdf, name='api_report_daily_summary_pdf'),
    path('reports/payment-type/', views.payment_type_report, name='payment_type_report'),
    path('reports/collection-report/', views.collection_report, name='collection_report'),
    path('collection-report/', views.collection_report),
    path('reports/staff-income-report/', views.staff_income_report, name='staff_income_report'),
    path('reports/tax-report/', views.tax_report, name='tax_report'),
    path('tax-report/', views.tax_report),
    path('reports/supplier-tax-report/', views.supplier_tax_report, name='supplier_tax_report'),
    path('supplier-tax-report/', views.supplier_tax_report),
    path('reports/outstanding-report/', views.outstanding_report, name='outstanding_report'),
    path('reports/outstanding-report/pdf/', views.outstanding_report_pdf, name='outstanding_report_pdf'),
    path('reports/stock-report/', views.stock_report, name='stock_report'),
    path('stock-report/', views.stock_report),
    path('reports/stock-movement-report/', views.stock_movement_report, name='stock_movement_report'),
    path('reports/whatsapp-conversation-report/', views.whatsapp_conversation_report, name='whatsapp_conversation_report'),
    path('reports/whatsapp-notification-report/', views.whatsapp_notification_report, name='whatsapp_notification_report'),
    path('api/reports/whatsapp-notification-dlr/', views.api_wawy_notification_dlr, name='api_wawy_notification_dlr'),
    path('reports/credit-note-report/', views.credit_note_report, name='credit_note_report'),
    path('credit-note-report/', views.credit_note_report),
    path('api/reports/credit-note-report/', views.api_credit_note_report, name='api_credit_note_report'),
    path('credit-notes/<uuid:pk>/receipt/', views.credit_note_receipt, name='credit_note_receipt'),
    path('credit-notes/<uuid:pk>/pdf/', views.credit_note_pdf_view, name='credit_note_pdf_view'),
    path('credit-notes/<uuid:pk>/whatsapp-share/', views.credit_note_whatsapp_share, name='credit_note_whatsapp_share'),

    # Invoice Customisation
    path('customisation/invoice/', views.invoice_customisation_redirect, name='invoice_customisation_redirect'),
    path('customisation/invoice/<uuid:branch_id>/', views.invoice_customisation_manage, name='invoice_customisation_manage'),
]

