import json
import requests
import base64
import hmac
import hashlib
import uuid
from decimal import Decimal
from urllib.parse import quote
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils.crypto import get_random_string
from django.conf import settings
from django.urls import reverse
from django.db import transaction, IntegrityError
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.core.mail import send_mail
from store.models import Cart, Helmet
from .models import Order, OrderItem

FREE_SHIPPING_THRESHOLD = Decimal('200.00')
STANDARD_SHIPPING_FEE = Decimal('15.00')


# ==================== CHECKOUT ====================
@login_required
def checkout_view(request):
    buy_now = request.session.get('buy_now')
    is_buy_now = bool(buy_now)

    if is_buy_now:
        try:
            helmet = Helmet.objects.get(id=buy_now['helmet_id'], is_available=True)
        except Helmet.DoesNotExist:
            request.session.pop('buy_now', None)
            messages.error(request, 'The selected helmet is no longer available.')
            return redirect('store:helmet_list')

        qty = int(buy_now.get('quantity', 1))
        if qty < 1 or qty > helmet.stock:
            request.session.pop('buy_now', None)
            messages.error(request, f'Only {helmet.stock} unit(s) of "{helmet.name}" are available.')
            return redirect('store:helmet_detail', slug=helmet.slug)

        line_items = [{
            'helmet': helmet,
            'quantity': qty,
            'price': helmet.get_price(),
            'subtotal': qty * helmet.get_price(),
        }]
        subtotal_amount = line_items[0]['subtotal']
        cart = None
    else:
        try:
            cart = Cart.objects.get(user=request.user)
        except Cart.DoesNotExist:
            messages.error(request, 'Your cart is empty.')
            return redirect('store:cart_detail')

        if not cart.items.exists():
            messages.error(request, 'Your cart is empty.')
            return redirect('store:cart_detail')

        line_items = [{
            'helmet': item.helmet,
            'quantity': item.quantity,
            'price': item.helmet.get_price(),
            'subtotal': item.get_subtotal(),
        } for item in cart.items.select_related('helmet')]
        subtotal_amount = cart.get_total()

    shipping_amount = Decimal('0.00') if subtotal_amount > FREE_SHIPPING_THRESHOLD else STANDARD_SHIPPING_FEE
    grand_total = subtotal_amount + shipping_amount

    if request.method == 'POST':
        payment_method = request.POST.get('payment_method', 'cod')

        try:
            with transaction.atomic():
                if is_buy_now:
                    locked = Helmet.objects.select_for_update().get(id=buy_now['helmet_id'])
                    if qty > locked.stock:
                        messages.error(request, f'Only {locked.stock} unit(s) of "{locked.name}" are available.')
                        return redirect('orders:checkout')
                    locked_items = [(locked, qty)]
                else:
                    cart_items = list(cart.items.select_related('helmet').select_for_update())
                    for item in cart_items:
                        if item.quantity > item.helmet.stock:
                            messages.error(request, f'Sorry, only {item.helmet.stock} unit(s) of "{item.helmet.name}" are available.')
                            return redirect('store:cart_detail')
                    locked_items = [(item.helmet, item.quantity) for item in cart_items]

                order = Order.objects.create(
                    user=request.user,
                    order_id=get_random_string(10).upper(),
                    payment_method=payment_method,
                    full_name=request.POST.get('full_name'),
                    email=request.POST.get('email'),
                    phone=request.POST.get('phone'),
                    address=request.POST.get('address'),
                    city=request.POST.get('city'),
                    province=request.POST.get('province'),
                    total_amount=grand_total,
                    shipping_cost=shipping_amount,
                )

                for helmet_obj, quantity in locked_items:
                    OrderItem.objects.create(
                        order=order,
                        helmet=helmet_obj,
                        quantity=quantity,
                        price=helmet_obj.get_price(),
                    )
                    old_stock = helmet_obj.stock
                    helmet_obj.stock = old_stock - quantity
                    helmet_obj.save(update_fields=['stock'])
                    print(
                        f"\n🛒 STOCK UPDATE | {helmet_obj.name}: "
                        f"{old_stock} -> {helmet_obj.stock} (qty: {quantity}) | {payment_method}\n"
                    )

                if is_buy_now:
                    request.session.pop('buy_now', None)
                else:
                    cart.items.all().delete()

        except IntegrityError as e:
            print(f"❌ IntegrityError during checkout: {e}")
            messages.error(request, 'Stock error occurred. Please try again.')
            return redirect('orders:checkout')

        try:
            send_mail(
                subject=f'HelmetHub — Order #{order.order_id} received',
                message=(
                    f'Hello {order.full_name},\n\n'
                    f'Thank you for ordering with HelmetHub.\n'
                    f'Order ID: {order.order_id}\n'
                    f'Payment method: {order.get_payment_method_display()}\n'
                    f'Total: NRs {order.total_amount}\n\n'
                    f'You can track your order in your profile.\n'
                ),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[order.email],
                fail_silently=True,
            )
        except Exception:
            pass

        if payment_method == 'cod':
            messages.success(
                request,
                f'Order placed! Pay NRs {order.total_amount} on delivery. Order ID: {order.order_id}'
            )
            return redirect('orders:order_detail', order_id=order.order_id)
        return redirect('orders:initiate_payment', order_id=order.order_id)

    return render(request, 'orders/checkout.html', {
        'cart': cart,
        'line_items': line_items,
        'subtotal': subtotal_amount,
        'shipping_cost': shipping_amount,
        'total': grand_total,
        'grand_total': grand_total,
        'is_buy_now': is_buy_now,
    })


# ==================== ORDER DETAIL ====================
@login_required
def order_detail_view(request, order_id):
    order = get_object_or_404(Order, order_id=order_id, user=request.user)
    reviewed_helmet_ids = set(order.reviews.values_list('helmet_id', flat=True))

    return render(request, 'orders/order_detail.html', {
        'order': order,
        'reviewed_helmet_ids': reviewed_helmet_ids,
    })


# ==================== CUSTOMER CANCEL ORDER ====================
@login_required
@require_POST
def cancel_order_view(request, order_id):
    order = get_object_or_404(Order, order_id=order_id, user=request.user)

    if order.status in ('delivered', 'shipped', 'cancelled'):
        messages.error(request, 'This order can no longer be cancelled.')
        return redirect('orders:order_detail', order_id=order.order_id)

    if order.is_paid:
        messages.warning(request, 'Paid orders cannot be self-cancelled. Please contact support.')
        return redirect('orders:order_detail', order_id=order.order_id)

    order.restore_stock()
    order.status = 'cancelled'
    order.save()
    messages.success(request, f'Order #{order.order_id} cancelled and stock restored.')
    return redirect('orders:order_detail', order_id=order.order_id)


# ==================== PAYMENT ROUTER ====================
@login_required
@never_cache
def initiate_payment_view(request, order_id):
    order = get_object_or_404(Order, order_id=order_id, user=request.user)

    if order.is_paid:
        messages.warning(request, 'This order is already paid.')
        return redirect('orders:order_detail', order_id=order.order_id)

    if order.status == 'cancelled':
        messages.error(request, 'This order was cancelled. Please place a new order.')
        return redirect('orders:order_detail', order_id=order.order_id)

    if order.payment_method == 'esewa':
        return initiate_esewa_payment_form(request, order)
    elif order.payment_method == 'khalti':
        return initiate_khalti_payment(request, order)
    else:
        messages.error(request, 'Invalid payment method selected.')
        return redirect('orders:order_detail', order_id=order.order_id)


# ==================== KHALTI ====================
def initiate_khalti_payment(request, order):
    secret_key = settings.KHALTI_SECRET_KEY.strip()
    amount_in_paisa = int(float(order.total_amount) * 100)

    payload = {
        "return_url": settings.KHALTI_RETURN_URL,
        "website_url": settings.KHALTI_WEBSITE_URL,
        "amount": amount_in_paisa,
        "purchase_order_id": order.order_id,
        "purchase_order_name": f"Order {order.order_id}",
        "customer_info": {
            "name": order.full_name,
            "email": order.email,
            "phone": order.phone
        }
    }

    headers = {
        "Authorization": f"Key {secret_key}",
        "Content-Type": "application/json",
    }

    payment_url = None
    sandbox_error = None

    try:
        response = requests.post(
            settings.KHALTI_INITIATE_URL,
            json=payload,
            headers=headers,
            timeout=15
        )
        response_data = response.json()

        print("\n" + "=" * 60)
        print("📍 KHALTI INITIATE RESPONSE")
        print("Status Code:", response.status_code)
        print("Full Response:", json.dumps(response_data, indent=2))
        print("=" * 60 + "\n")

        if response.status_code == 200 and 'payment_url' in response_data:
            payment_url = response_data['payment_url']
        else:
            error_msg = response_data.get('detail') or response_data.get('error_message') or str(response_data)
            sandbox_error = f'Khalti initiation failed: {error_msg}'

    except requests.exceptions.RequestException as e:
        sandbox_error = f'Khalti sandbox unreachable: {str(e)}'
        print(f"\n❌ Khalti network error: {e}\n")

    # If live Khalti returned a payment_url, redirect to it directly.
    if payment_url:
        return redirect(payment_url)

    # If sandbox failed and DEBUG is off, show error on order detail.
    if not settings.DEBUG:
        messages.error(request, sandbox_error or 'Khalti initiation failed.')
        return redirect('orders:order_detail', order_id=order.order_id)

    # In DEBUG mode, render fallback page with demo buttons.
    return render(request, 'orders/khalti_form.html', {
        'order': order,
        'amount_in_paisa': amount_in_paisa,
        'total_amount': f'{float(order.total_amount):.2f}',
        'payment_url': None,
        'sandbox_error': sandbox_error,
        'is_debug': settings.DEBUG,
    })


@login_required
def khalti_callback_view(request):
    pidx = request.GET.get('pidx')
    purchase_order_id = request.GET.get('purchase_order_id')
    status = request.GET.get('status')

    if not purchase_order_id:
        messages.error(request, 'Invalid Khalti callback: missing order ID.')
        return redirect('store:home')

    order = Order.objects.filter(order_id=purchase_order_id).first()
    if not order:
        messages.error(request, 'Order not found.')
        return redirect('store:home')

    if status == 'Completed' and pidx:
        secret_key = settings.KHALTI_SECRET_KEY.strip()
        headers = {
            "Authorization": f"Key {secret_key}",
            "Content-Type": "application/json",
        }
        data = {"pidx": pidx}

        try:
            # Local mock bypass for presentation when sandbox is down
            if settings.DEBUG and str(pidx).startswith('MOCK_'):
                result = {'status': 'Completed', 'pidx': pidx}
                print("\n" + "=" * 60)
                print("📍 KHALTI MOCK LOOKUP (DEBUG)")
                print("Result:", result)
                print("=" * 60 + "\n")
            else:
                response = requests.post(
                    settings.KHALTI_LOOKUP_URL,
                    json=data,
                    headers=headers,
                    timeout=30
                )
                result = response.json()

                print("\n" + "=" * 60)
                print("📍 KHALTI LOOKUP RESPONSE")
                print("Status Code:", response.status_code)
                print("Full Response:", json.dumps(result, indent=2))
                print("=" * 60 + "\n")

            if result.get('status') == 'Completed':
                order.is_paid = True
                order.status = 'paid'
                order.save()
                messages.success(request, f'Khalti payment successful! Order #{order.order_id} is confirmed.')
            else:
                if order.status != 'cancelled':
                    order.restore_stock()
                    order.status = 'cancelled'
                    order.save()
                messages.error(request, f'Khalti verification failed: {result.get("status", "Unknown error")}')
        except Exception as e:
            messages.error(request, f'Khalti verification error: {str(e)}')
    else:
        if order.status != 'cancelled':
            order.restore_stock()
            order.status = 'cancelled'
            order.save()
        messages.error(request, f'Khalti payment was not completed. Status: {status}')

    return redirect('orders:order_detail', order_id=order.order_id)


@login_required
def khalti_mock_view(request, order_id, result):
    """Local demo fallback when Khalti sandbox is unreachable (DEBUG only)."""
    if not settings.DEBUG:
        messages.error(request, 'Mock payment is disabled in production.')
        return redirect('store:home')

    order = get_object_or_404(Order, order_id=order_id, user=request.user)

    if result == 'failure':
        url = reverse('orders:khalti_verify')
        return redirect(
            f"{url}?pidx=MOCK_FAIL_{order.order_id}"
            f"&purchase_order_id={order.order_id}"
            f"&status=User%20canceled"
        )

    url = reverse('orders:khalti_verify')
    amount_paisa = int(float(order.total_amount) * 100)
    return redirect(
        f"{url}?pidx=MOCK_OK_{order.order_id}"
        f"&purchase_order_id={order.order_id}"
        f"&status=Completed"
        f"&amount={amount_paisa}"
    )


# ==================== ESEWA ====================
def initiate_esewa_payment_form(request, order):
    esewa_url = "https://rc-epay.esewa.com.np/api/epay/main/v2/form"
    product_code = settings.ESEWA_MERCHANT_CODE.strip()
    secret_key = settings.ESEWA_SECRET_KEY.strip()
    total_amount = f"{float(order.total_amount):.2f}"
    tax_amount = "0.00"
    product_service_charge = "0.00"
    product_delivery_charge = "0.00"
    transaction_uuid = f"{order.order_id}_{uuid.uuid4().hex[:10]}"

    signed_field_names = "total_amount,transaction_uuid,product_code"
    message = (
        f"total_amount={total_amount},"
        f"transaction_uuid={transaction_uuid},"
        f"product_code={product_code}"
    )
    signature = base64.b64encode(
        hmac.new(secret_key.encode('utf-8'), message.encode('utf-8'), hashlib.sha256).digest()
    ).decode('utf-8')

    failure_base = settings.ESEWA_FAILURE_URL
    sep = '&' if '?' in failure_base else '?'
    failure_url_with_id = f"{failure_base}{sep}order_id={order.order_id}"

    context = {
        'esewa_url': esewa_url,
        'amount': total_amount,
        'tax_amount': tax_amount,
        'total_amount': total_amount,
        'product_service_charge': product_service_charge,
        'product_delivery_charge': product_delivery_charge,
        'product_code': product_code,
        'transaction_uuid': transaction_uuid,
        'success_url': settings.ESEWA_SUCCESS_URL,
        'failure_url': failure_url_with_id,
        'signed_field_names': signed_field_names,
        'signature': signature,
        'order': order,
        'is_debug': settings.DEBUG,
    }
    return render(request, 'orders/esewa_form.html', context)


@login_required
def esewa_callback_view(request):
    encoded_data = request.GET.get('data')
    if not encoded_data:
        messages.error(request, 'Invalid eSewa response (no data).')
        return redirect('store:home')

    try:
        data = json.loads(base64.b64decode(encoded_data).decode('utf-8'))
    except Exception as e:
        messages.error(request, f'Error parsing eSewa response: {str(e)}')
        return redirect('store:home')

    transaction_uuid = data.get('transaction_uuid', '')
    status = data.get('status')
    signature_from_esewa = data.get('signature')
    signed_field_names = data.get('signed_field_names', '')
    order_id = transaction_uuid.split('_')[0] if '_' in transaction_uuid else transaction_uuid

    secret_key = settings.ESEWA_SECRET_KEY.strip()
    field_names = [f.strip() for f in signed_field_names.split(',') if f.strip()]
    message = ",".join(f"{field}={data[field]}" for field in field_names if field in data)

    computed_signature = base64.b64encode(
        hmac.new(secret_key.encode('utf-8'), message.encode('utf-8'), hashlib.sha256).digest()
    ).decode('utf-8')

    if not hmac.compare_digest(computed_signature, str(signature_from_esewa or '')):
        messages.error(request, 'Payment verification failed: Invalid signature.')
        return redirect('store:home')

    order = Order.objects.filter(order_id=order_id).first()
    if not order:
        messages.error(request, 'Order not found.')
        return redirect('store:home')

    if status == 'COMPLETE':
        order.is_paid = True
        order.status = 'paid'
        order.save()
        messages.success(request, f'Payment successful! Order #{order.order_id} is confirmed.')
    else:
        if order.status != 'cancelled':
            order.restore_stock()
            order.status = 'cancelled'
            order.save()
        messages.error(request, f'Payment failed. Status: {status}')

    return redirect('orders:order_detail', order_id=order.order_id)


@login_required
def esewa_failure_view(request):
    order_id = request.GET.get('order_id')
    if order_id:
        order = Order.objects.filter(order_id=order_id, user=request.user).first()
        if order and order.status != 'cancelled':
            order.restore_stock()
            order.status = 'cancelled'
            order.save()
            messages.error(request, f'eSewa payment cancelled for Order #{order.order_id}. Stock restored.')
            return redirect('orders:order_detail', order_id=order.order_id)
    messages.error(request, 'eSewa payment was cancelled or failed. Please try again.')
    return redirect('store:cart_detail')


@login_required
def esewa_mock_view(request, order_id, result):
    if not settings.DEBUG:
        messages.error(request, 'Mock payment is disabled in production.')
        return redirect('store:home')

    order = get_object_or_404(Order, order_id=order_id, user=request.user)
    if result == 'failure':
        return redirect(f"{reverse('orders:esewa_failure')}?order_id={order.order_id}")

    product_code = settings.ESEWA_MERCHANT_CODE.strip()
    secret_key = settings.ESEWA_SECRET_KEY.strip()
    total_amount = f"{float(order.total_amount):.2f}"
    transaction_uuid = f"{order.order_id}_{uuid.uuid4().hex[:10]}"

    signed_field_names = "total_amount,transaction_uuid,product_code"
    message = f"total_amount={total_amount},transaction_uuid={transaction_uuid},product_code={product_code}"
    signature = base64.b64encode(
        hmac.new(secret_key.encode('utf-8'), message.encode('utf-8'), hashlib.sha256).digest()
    ).decode('utf-8')

    payload = {
        "transaction_code": "000TEST",
        "status": "COMPLETE",
        "total_amount": total_amount,
        "transaction_uuid": transaction_uuid,
        "product_code": product_code,
        "signed_field_names": signed_field_names,
        "signature": signature,
    }
    encoded = base64.b64encode(json.dumps(payload).encode('utf-8')).decode('utf-8')
    return redirect(f"{reverse('orders:esewa_success')}?data={quote(encoded)}")