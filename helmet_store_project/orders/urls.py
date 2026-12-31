from django.urls import path
from . import views

app_name = 'orders'

urlpatterns = [
    path('checkout/', views.checkout_view, name='checkout'),
    path('detail/<str:order_id>/', views.order_detail_view, name='order_detail'),
    path('cancel/<str:order_id>/', views.cancel_order_view, name='cancel_order'),

    # Payment Initiation
    path('initiate/<str:order_id>/', views.initiate_payment_view, name='initiate_payment'),

    # eSewa Callbacks
    path('esewa-success/', views.esewa_callback_view, name='esewa_success'),
    path('esewa-failure/', views.esewa_failure_view, name='esewa_failure'),

    # eSewa Local Demo Fallback (DEBUG only)
    path('esewa-mock-success/<str:order_id>/', views.esewa_mock_view, {'result': 'success'}, name='esewa_mock_success'),
    path('esewa-mock-failure/<str:order_id>/', views.esewa_mock_view, {'result': 'failure'}, name='esewa_mock_failure'),

    # Khalti Callback
    path('khalti-verify/', views.khalti_callback_view, name='khalti_verify'),

    # Khalti Local Demo Fallback (DEBUG only)
    path('khalti-mock-success/<str:order_id>/', views.khalti_mock_view, {'result': 'success'}, name='khalti_mock_success'),
    path('khalti-mock-failure/<str:order_id>/', views.khalti_mock_view, {'result': 'failure'}, name='khalti_mock_failure'),
]