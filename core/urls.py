from django.urls import path
from django.contrib.auth import views as auth_views
from . import views

urlpatterns = [
    path('', views.DashboardView.as_view(), name='dashboard'),
    path('api/wawy-balance/', views.wawy_balance_api, name='wawy_balance_api'),
    path('login/', views.custom_login, name='login'),
    path('logout/', auth_views.LogoutView.as_view(next_page='/login/'), name='logout'),
    path('change-password/', views.change_password, name='change_password'),
    
    path('users/', views.user_list, name='user_list'),
    path('users/create/', views.user_create, name='user_create'),
    path('users/edit/<int:pk>/', views.user_edit, name='user_edit'),
    path('users/delete/<int:pk>/', views.user_delete, name='user_delete'),
    path('roles/', views.role_list, name='role_list'),
    path('roles/create/', views.role_create, name='role_create'),
    path('roles/edit/<uuid:pk>/', views.role_edit, name='role_edit'),
    path('roles/delete/<uuid:pk>/', views.role_delete, name='role_delete'),
    
    path('logs/', views.log_list, name='log_list'),
]
