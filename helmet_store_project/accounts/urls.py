from django.urls import path
from . import views

app_name = 'accounts'

urlpatterns = [
    # Customer auth
    path('register/', views.register_view, name='register'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('profile/', views.profile_view, name='profile'),

    # Staff / Admin panel
    path('staff/login/', views.staff_login_view, name='staff_login'),
    path('staff/logout/', views.staff_logout_view, name='staff_logout'),
    path('staff/', views.staff_dashboard_view, name='staff_dashboard'),
    path('staff/products/add/', views.staff_product_create_view, name='staff_product_add'),
    path('staff/products/<int:helmet_id>/edit/', views.staff_product_edit_view, name='staff_product_edit'),
    path('staff/orders/<str:order_id>/status/', views.staff_order_status_update_view, name='staff_order_status_update'),
]