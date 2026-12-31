from decimal import Decimal
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, authenticate, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.contrib.auth.models import User
from django.db.models import Sum, F, ExpressionWrapper, DecimalField
from django.http import JsonResponse
from django.urls import reverse
from django.utils.text import slugify
from django.views.decorators.http import require_POST
from django.contrib.admin.views.decorators import staff_member_required
from django.utils.http import url_has_allowed_host_and_scheme
from django.core.mail import send_mail
from django.conf import settings
from .forms import RegisterForm
from store.models import Helmet, Category, Brand, HelmetImage
from orders.models import Order, OrderItem


def is_ajax(request):
    return request.headers.get('X-Requested-With') == 'XMLHttpRequest'


def _dashboard_stats():
    """Shared live KPI stats used by both initial render and AJAX updates."""
    active_orders = Order.objects.exclude(status='cancelled')
    paid_orders = Order.objects.filter(is_paid=True).exclude(status='cancelled')

    total_revenue = paid_orders.aggregate(total=Sum('total_amount'))['total'] or Decimal('0.00')
    gross_order_value = active_orders.aggregate(total=Sum('total_amount'))['total'] or Decimal('0.00')
    active_order_count = active_orders.count()
    avg_order_value = (gross_order_value / active_order_count) if active_order_count else Decimal('0.00')

    return {
        'order_count': Order.objects.count(),
        'pending_orders': Order.objects.filter(status='pending').count(),
        'cancelled_count': Order.objects.filter(status='cancelled').count(),
        'total_revenue': float(total_revenue),
        'gross_order_value': float(gross_order_value),
        'avg_order_value': float(avg_order_value),
        'active_order_count': active_order_count,
        'units_sold': OrderItem.objects.filter(order__in=active_orders).aggregate(qty=Sum('quantity'))['qty'] or 0,
        'helmet_count': Helmet.objects.count(),
        'low_stock_count': Helmet.objects.filter(is_available=True, stock__gt=0, stock__lt=5).count(),
        'out_of_stock_count': Helmet.objects.filter(is_available=True, stock=0).count(),
        'user_count': User.objects.count(),
    }


# ==================== CUSTOMER AUTH ====================
def register_view(request):
    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            try:
                send_mail(
                    subject='Welcome to HelmetHub!',
                    message=(
                        f'Hello {user.first_name or user.username},\n\n'
                        f'Your HelmetHub account has been created successfully.\n'
                        f'Username: {user.username}\n\n'
                        f'Ride safe!\n— HelmetHub Team'
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[user.email],
                    fail_silently=True,
                )
            except Exception:
                pass
            messages.success(request, 'Account created! Please log in.')
            return redirect('accounts:login')
    else:
        form = RegisterForm()
    return render(request, 'accounts/register.html', {'form': form})


def login_view(request):
    if request.method == 'POST':
        login_input = request.POST.get('username', '').strip()
        password = request.POST.get('password')
        username_to_auth = login_input

        if not User.objects.filter(username=login_input).exists() and '@' in login_input:
            user_by_email = User.objects.filter(email__iexact=login_input).first()
            if user_by_email:
                username_to_auth = user_by_email.username

        user = authenticate(request, username=username_to_auth, password=password)

        if user is not None:
            login(request, user)
            messages.success(request, 'Welcome back!')
            return redirect('store:home')
        messages.error(request, 'Invalid username/email or password.')

    return render(request, 'accounts/login.html')


def logout_view(request):
    logout(request)
    messages.info(request, 'You have been logged out.')
    return redirect('store:home')


@login_required
def profile_view(request):
    orders = (
        request.user.order_set
        .prefetch_related('items__helmet__images')
        .order_by('-created_at')
    )
    return render(request, 'accounts/profile.html', {'orders': orders})


# ==================== ADMIN / STAFF SECTION ====================
def staff_login_view(request):
    if request.user.is_authenticated and request.user.is_staff:
        return redirect('accounts:staff_dashboard')

    next_url = request.POST.get('next') or request.GET.get('next')

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password')
        username_to_auth = username

        if not User.objects.filter(username=username).exists() and '@' in username:
            user_by_email = User.objects.filter(email__iexact=username).first()
            if user_by_email:
                username_to_auth = user_by_email.username

        user = authenticate(request, username=username_to_auth, password=password)

        if user is not None and user.is_staff:
            login(request, user)
            messages.success(request, f'Welcome to AdminPanel, {user.first_name or user.username}!')
            if next_url and url_has_allowed_host_and_scheme(
                url=next_url,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure()
            ):
                return redirect(next_url)
            return redirect('accounts:staff_dashboard')
        elif user is not None and not user.is_staff:
            messages.error(request, 'This account does not have administrator privileges. Use the normal customer login.')
        else:
            messages.error(request, 'Invalid administrator username/email or password.')

    return render(request, 'staff/login.html', {'next': next_url or ''})


def staff_logout_view(request):
    logout(request)
    messages.info(request, 'Admin session ended.')
    return redirect('accounts:staff_login')


@staff_member_required(login_url='accounts:staff_login')
def staff_dashboard_view(request):
    helmets = Helmet.objects.select_related('brand', 'category').order_by('-updated_at')
    recent_orders = (
        Order.objects.select_related('user')
        .prefetch_related('items__helmet__images')
        .order_by('-created_at')[:15]
    )

    active_orders = Order.objects.exclude(status='cancelled')
    paid_orders = Order.objects.filter(is_paid=True).exclude(status='cancelled')

    total_revenue = paid_orders.aggregate(total=Sum('total_amount'))['total'] or Decimal('0.00')
    gross_order_value = active_orders.aggregate(total=Sum('total_amount'))['total'] or Decimal('0.00')
    active_order_count = active_orders.count()
    avg_order_value = (gross_order_value / active_order_count) if active_order_count else Decimal('0.00')

    cancelled_count = Order.objects.filter(status='cancelled').count()
    units_sold = OrderItem.objects.filter(order__in=active_orders).aggregate(qty=Sum('quantity'))['qty'] or 0

    low_stock_helmets = (
        Helmet.objects.filter(is_available=True, stock__lt=5)
        .select_related('brand', 'category')
        .order_by('stock')[:10]
    )
    low_stock_count = Helmet.objects.filter(is_available=True, stock__gt=0, stock__lt=5).count()
    out_of_stock_count = Helmet.objects.filter(is_available=True, stock=0).count()

    payment_colors = {
        'cod': '#ff6b35',
        'khalti': '#5C2D91',
        'esewa': '#60BB46',
    }
    payment_breakdown = []
    for code, label in Order.PAYMENT_CHOICES:
        qs = Order.objects.filter(payment_method=code)
        cnt = qs.count()
        paid_cnt = qs.filter(is_paid=True).exclude(status='cancelled').count()
        rev = qs.filter(is_paid=True).exclude(status='cancelled').aggregate(s=Sum('total_amount'))['s'] or Decimal('0.00')
        payment_breakdown.append({
            'code': code,
            'label': label,
            'count': cnt,
            'paid_count': paid_cnt,
            'revenue': rev,
            'color': payment_colors.get(code, '#6c757d'),
        })

    status_colors = {
        'pending': '#f59e0b',
        'paid': '#198754',
        'processing': '#0d6efd',
        'shipped': '#0dcaf0',
        'delivered': '#28a745',
        'cancelled': '#dc3545',
    }
    status_breakdown = []
    for code, label in Order.STATUS_CHOICES:
        cnt = Order.objects.filter(status=code).count()
        status_breakdown.append({
            'code': code,
            'label': label,
            'count': cnt,
            'color': status_colors.get(code, '#6c757d'),
        })

    line_total = ExpressionWrapper(
        F('quantity') * F('price'),
        output_field=DecimalField(max_digits=12, decimal_places=2)
    )
    top_stats = (
        OrderItem.objects.filter(order__in=active_orders)
        .values('helmet_id')
        .annotate(
            total_qty=Sum('quantity'),
            total_sales=Sum(line_total),
        )
        .order_by('-total_qty', '-total_sales')[:5]
    )
    helmet_map = {
        h.id: h for h in Helmet.objects.filter(
            id__in=[s['helmet_id'] for s in top_stats]
        ).select_related('brand').prefetch_related('images')
    }
    top_products = []
    for s in top_stats:
        h = helmet_map.get(s['helmet_id'])
        if h:
            top_products.append({
                'helmet': h,
                'total_qty': s['total_qty'] or 0,
                'total_sales': s['total_sales'] or Decimal('0.00'),
            })

    analytics_data = {
        'status_labels': [s['label'] for s in status_breakdown],
        'status_counts': [s['count'] for s in status_breakdown],
        'status_colors': [s['color'] for s in status_breakdown],
        'payment_labels': [p['label'] for p in payment_breakdown],
        'payment_counts': [p['count'] for p in payment_breakdown],
        'payment_revenue': [float(p['revenue']) for p in payment_breakdown],
        'payment_colors': [p['color'] for p in payment_breakdown],
    }

    context = {
        'total_revenue': total_revenue,
        'gross_order_value': gross_order_value,
        'avg_order_value': avg_order_value,
        'active_order_count': active_order_count,
        'units_sold': units_sold,
        'cancelled_count': cancelled_count,
        'low_stock_count': low_stock_count,
        'out_of_stock_count': out_of_stock_count,
        'low_stock_helmets': low_stock_helmets,
        'payment_breakdown': payment_breakdown,
        'status_breakdown': status_breakdown,
        'top_products': top_products,
        'analytics_data': analytics_data,

        'helmet_count': Helmet.objects.count(),
        'category_count': Category.objects.count(),
        'brand_count': Brand.objects.count(),
        'order_count': Order.objects.count(),
        'pending_orders': Order.objects.filter(status='pending').count(),
        'user_count': User.objects.count(),
        'helmets': helmets[:50],
        'recent_orders': recent_orders,
        'categories': Category.objects.all().order_by('name'),
        'brands': Brand.objects.all().order_by('name'),
        'helmet_types': Helmet.HELMET_TYPES,
        'sizes': Helmet.SIZES,
        'certifications': Helmet.CERTIFICATIONS,
        'order_status_choices': Order.STATUS_CHOICES,
    }
    return render(request, 'staff/dashboard.html', context)


@staff_member_required(login_url='accounts:staff_login')
@require_POST
def staff_order_status_update_view(request, order_id):
    order = get_object_or_404(Order, order_id=order_id)
    new_status = (request.POST.get('status') or '').strip()
    valid_statuses = dict(Order.STATUS_CHOICES)

    def fail(msg, level='error'):
        if is_ajax(request):
            return JsonResponse({'success': False, 'message': msg, 'level': level})
        if level == 'info':
            messages.info(request, msg)
        else:
            messages.error(request, msg)
        return redirect('accounts:staff_dashboard')

    if new_status not in valid_statuses:
        return fail('Invalid order status selected.')

    old_status = order.status

    if new_status == old_status:
        return fail(
            f'Order #{order.order_id} is already marked as "{order.get_status_display()}".',
            level='info'
        )

    if old_status == 'cancelled' and new_status != 'cancelled':
        return fail(f'Order #{order.order_id} is already cancelled and cannot be reactivated.')

    if old_status in ('shipped', 'delivered') and new_status == 'cancelled':
        return fail(f'Order #{order.order_id} is already {order.get_status_display().lower()} and cannot be cancelled.')

    if new_status == 'cancelled' and old_status != 'cancelled':
        order.restore_stock()

    if new_status in ('delivered', 'paid'):
        order.is_paid = True

    order.status = new_status
    order.save()

    extra = []
    if new_status == 'cancelled':
        extra.append('Stock restored')
    if new_status == 'delivered':
        extra.append('Marked Paid')
    extra_text = f" ({'; '.join(extra)})" if extra else ''
    success_msg = f'Order #{order.order_id} updated to "{order.get_status_display()}"{extra_text}.'

    if is_ajax(request):
        badge_map = {
            'pending': 'bg-warning text-dark',
            'paid': 'bg-success',
            'processing': 'bg-primary',
            'shipped': 'bg-info text-dark',
            'delivered': 'bg-success',
            'cancelled': 'bg-danger',
        }
        is_final = new_status in ('cancelled', 'delivered')
        if new_status == 'cancelled':
            final_html = '<span class="text-muted small">Cancelled (final)</span>'
        elif new_status == 'delivered':
            final_html = '<span class="text-success small fw-semibold"><i class="fas fa-check-circle me-1"></i>Completed</span>'
        else:
            final_html = ''

        return JsonResponse({
            'success': True,
            'message': success_msg,
            'order_id': order.order_id,
            'new_status': new_status,
            'status_display': order.get_status_display(),
            'status_badge_class': badge_map.get(new_status, 'bg-secondary'),
            'is_paid': bool(order.is_paid),
            'is_final': is_final,
            'final_html': final_html,
            'stats': _dashboard_stats(),
        })

    messages.success(request, success_msg)
    return redirect('accounts:staff_dashboard')


@staff_member_required(login_url='accounts:staff_login')
@require_POST
def staff_product_create_view(request):
    def fail(msg):
        if is_ajax(request):
            return JsonResponse({'success': False, 'message': msg})
        messages.error(request, msg)
        return redirect('accounts:staff_dashboard')

    name = (request.POST.get('name') or '').strip()
    brand_id = request.POST.get('brand')
    category_id = request.POST.get('category')
    description = (request.POST.get('description') or '').strip()
    price_raw = request.POST.get('price')
    discount_raw = request.POST.get('discount_price')
    stock_raw = request.POST.get('stock', 10)
    helmet_type = request.POST.get('helmet_type', 'full_face')
    size = request.POST.get('size', 'M')
    color = (request.POST.get('color') or 'Black').strip()
    material = (request.POST.get('material') or 'Polycarbonate').strip()
    certification = request.POST.get('certification', 'dot')
    slug_input = (request.POST.get('slug') or '').strip()

    if not name or not brand_id or not category_id or not description or not price_raw:
        return fail('Please fill in Name, Brand, Category, Description and Price.')

    try:
        price = float(price_raw)
        discount_price = float(discount_raw) if discount_raw not in (None, '') else None
        stock = int(stock_raw)
    except (TypeError, ValueError):
        return fail('Price, discount price and stock must be valid numbers.')

    brand = Brand.objects.filter(id=brand_id).first()
    category = Category.objects.filter(id=category_id).first()
    if not brand or not category:
        return fail('Selected brand or category does not exist.')

    base_slug = slugify(slug_input or name) or 'helmet'
    slug = base_slug
    counter = 2
    while Helmet.objects.filter(slug=slug).exists():
        slug = f'{base_slug}-{counter}'
        counter += 1

    helmet = Helmet.objects.create(
        name=name,
        slug=slug,
        brand=brand,
        category=category,
        description=description,
        price=price,
        discount_price=discount_price,
        stock=stock,
        helmet_type=helmet_type,
        size=size,
        color=color,
        material=material,
        certification=certification,
        weight=1.4,
        ventilation=bool(request.POST.get('ventilation')),
        bluetooth_ready=bool(request.POST.get('bluetooth_ready')),
        sun_visor=bool(request.POST.get('sun_visor')),
        is_available=bool(request.POST.get('is_available', True)),
        is_featured=bool(request.POST.get('is_featured')),
        is_coming_soon=bool(request.POST.get('is_coming_soon')),
    )

    image = request.FILES.get('image')
    if image:
        helmet.image = image
        helmet.save(update_fields=['image', 'updated_at'])

    for gfile in request.FILES.getlist('gallery_images'):
        HelmetImage.objects.create(helmet=helmet, image=gfile)

    success_msg = f'Product "{helmet.name}" added successfully.'

    if is_ajax(request):
        if helmet.is_coming_soon:
            status_text, status_cls = 'Coming Soon', 'bg-warning text-dark'
        elif helmet.stock == 0:
            status_text, status_cls = 'Out of Stock', 'bg-danger'
        else:
            status_text, status_cls = 'Available', 'bg-success'

        return JsonResponse({
            'success': True,
            'message': success_msg,
            'helmet': {
                'id': helmet.id,
                'name': helmet.name,
                'slug': helmet.slug,
                'brand': helmet.brand.name,
                'category': helmet.category.name,
                'price': str(helmet.get_price()),
                'raw_price': str(helmet.price),
                'has_discount': bool(helmet.discount_price),
                'stock': helmet.stock,
                'size': helmet.get_size_display(),
                'type': helmet.get_helmet_type_display(),
                'status_text': status_text,
                'status_class': status_cls,
                'image_url': helmet.image.url + f'?v={int(helmet.updated_at.timestamp())}' if helmet.image else '',
                'edit_url': reverse('accounts:staff_product_edit', args=[helmet.id]),
                'view_url': reverse('store:helmet_detail', args=[helmet.slug]),
            },
            'stats': _dashboard_stats(),
        })

    messages.success(request, success_msg)
    return redirect('accounts:staff_dashboard')


@staff_member_required(login_url='accounts:staff_login')
def staff_product_edit_view(request, helmet_id):
    helmet = get_object_or_404(Helmet, id=helmet_id)

    def fail(msg):
        if is_ajax(request):
            return JsonResponse({'success': False, 'message': msg})
        messages.error(request, msg)
        return redirect('accounts:staff_product_edit', helmet_id=helmet.id)

    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip()
        brand_id = request.POST.get('brand')
        category_id = request.POST.get('category')
        description = (request.POST.get('description') or '').strip()
        price_raw = request.POST.get('price')
        discount_raw = request.POST.get('discount_price')
        stock_raw = request.POST.get('stock', 0)
        helmet_type = request.POST.get('helmet_type', helmet.helmet_type)
        size = request.POST.get('size', helmet.size)
        color = (request.POST.get('color') or helmet.color).strip()
        material = (request.POST.get('material') or helmet.material).strip()
        certification = request.POST.get('certification', helmet.certification)
        slug_input = (request.POST.get('slug') or '').strip()

        if not name or not brand_id or not category_id or not description or not price_raw:
            return fail('Please fill in Name, Brand, Category, Description and Price.')

        try:
            price = float(price_raw)
            discount_price = float(discount_raw) if discount_raw not in (None, '') else None
            stock = int(stock_raw)
        except (TypeError, ValueError):
            return fail('Price, discount price and stock must be valid numbers.')

        brand = Brand.objects.filter(id=brand_id).first()
        category = Category.objects.filter(id=category_id).first()
        if not brand or not category:
            return fail('Selected brand or category does not exist.')

        new_slug = slugify(slug_input or name) or helmet.slug
        if new_slug != helmet.slug and Helmet.objects.filter(slug=new_slug).exclude(id=helmet.id).exists():
            counter = 2
            base = new_slug
            while Helmet.objects.filter(slug=new_slug).exclude(id=helmet.id).exists():
                new_slug = f'{base}-{counter}'
                counter += 1

        helmet.name = name
        helmet.slug = new_slug
        helmet.brand = brand
        helmet.category = category
        helmet.description = description
        helmet.price = price
        helmet.discount_price = discount_price
        helmet.stock = stock
        helmet.helmet_type = helmet_type
        helmet.size = size
        helmet.color = color
        helmet.material = material
        helmet.certification = certification
        helmet.ventilation = bool(request.POST.get('ventilation'))
        helmet.bluetooth_ready = bool(request.POST.get('bluetooth_ready'))
        helmet.sun_visor = bool(request.POST.get('sun_visor'))
        helmet.is_available = bool(request.POST.get('is_available'))
        helmet.is_featured = bool(request.POST.get('is_featured'))
        helmet.is_coming_soon = bool(request.POST.get('is_coming_soon'))

        image = request.FILES.get('image')
        if image:
            helmet.image = image

        helmet.save()

        delete_ids = request.POST.getlist('delete_gallery_ids')
        if delete_ids:
            HelmetImage.objects.filter(helmet=helmet, id__in=delete_ids).delete()

        for gfile in request.FILES.getlist('gallery_images'):
            HelmetImage.objects.create(helmet=helmet, image=gfile)

        success_msg = f'Product "{helmet.name}" updated. Storefront now shows the new details.'

        if is_ajax(request):
            ts = int(helmet.updated_at.timestamp())
            gallery = []
            for g in helmet.images.all():
                gallery.append({
                    'id': g.id,
                    'url': g.image.url + f'?v={ts}',
                })
            return JsonResponse({
                'success': True,
                'message': success_msg,
                'helmet': {
                    'id': helmet.id,
                    'name': helmet.name,
                    'slug': helmet.slug,
                    'updated_at_display': helmet.updated_at.strftime('%b %d, %Y %H:%M'),
                    'main_image_url': (helmet.image.url + f'?v={ts}') if helmet.image else (gallery[0]['url'] if gallery else ''),
                    'gallery': gallery,
                    'gallery_count': len(gallery),
                    'view_url': reverse('store:helmet_detail', args=[helmet.slug]),
                },
            })

        messages.success(request, success_msg)
        return redirect('accounts:staff_dashboard')

    context = {
        'helmet': helmet,
        'categories': Category.objects.all().order_by('name'),
        'brands': Brand.objects.all().order_by('name'),
        'helmet_types': Helmet.HELMET_TYPES,
        'sizes': Helmet.SIZES,
        'certifications': Helmet.CERTIFICATIONS,
    }
    return render(request, 'staff/edit_product.html', context)