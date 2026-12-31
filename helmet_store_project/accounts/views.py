from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, authenticate, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.contrib.auth.models import User
from django.utils.text import slugify
from django.views.decorators.http import require_POST
from django.contrib.admin.views.decorators import staff_member_required
from django.utils.http import url_has_allowed_host_and_scheme
from .forms import RegisterForm
from store.models import Helmet, Category, Brand
from orders.models import Order


# ==================== CUSTOMER AUTH (UNCHANGED) ====================
def register_view(request):
    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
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

        # If no username matches and the input looks like an email,
        # resolve the email to the matching user's username.
        if not User.objects.filter(username=login_input).exists() and '@' in login_input:
            user_by_email = User.objects.filter(email__iexact=login_input).first()
            if user_by_email:
                username_to_auth = user_by_email.username

        user = authenticate(request, username=username_to_auth, password=password)

        if user is not None:
            login(request, user)
            messages.success(request, 'Welcome back!')
            return redirect('store:home')
        else:
            messages.error(request, 'Invalid username/email or password.')

    return render(request, 'accounts/login.html')


def logout_view(request):
    logout(request)
    messages.info(request, 'You have been logged out.')
    return redirect('store:home')


@login_required
def profile_view(request):
    orders = request.user.order_set.all().order_by('-created_at')
    return render(request, 'accounts/profile.html', {'orders': orders})


# ==================== ADMIN / STAFF SECTION ====================
def staff_login_view(request):
    """Separate login page for administrators/shop staff (is_staff=True only)."""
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
            messages.error(
                request,
                'This account does not have administrator privileges. Use the normal customer login.'
            )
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
    recent_orders = Order.objects.select_related('user').order_by('-created_at')[:10]

    context = {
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
    }
    return render(request, 'staff/dashboard.html', context)


@staff_member_required(login_url='accounts:staff_login')
@require_POST
def staff_product_create_view(request):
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
        messages.error(request, 'Please fill in Name, Brand, Category, Description and Price.')
        return redirect('accounts:staff_dashboard')

    try:
        price = float(price_raw)
        discount_price = float(discount_raw) if discount_raw not in (None, '') else None
        stock = int(stock_raw)
    except (TypeError, ValueError):
        messages.error(request, 'Price, discount price and stock must be valid numbers.')
        return redirect('accounts:staff_dashboard')

    brand = Brand.objects.filter(id=brand_id).first()
    category = Category.objects.filter(id=category_id).first()
    if not brand or not category:
        messages.error(request, 'Selected brand or category does not exist.')
        return redirect('accounts:staff_dashboard')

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

    messages.success(request, f'Product "{helmet.name}" added successfully.')
    return redirect('accounts:staff_dashboard')


@staff_member_required(login_url='accounts:staff_login')
def staff_product_edit_view(request, helmet_id):
    """Edit an existing product directly inside the custom AdminPanel."""
    helmet = get_object_or_404(Helmet, id=helmet_id)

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
            messages.error(request, 'Please fill in Name, Brand, Category, Description and Price.')
            return render(request, 'staff/edit_product.html', {
                'helmet': helmet,
                'categories': Category.objects.all().order_by('name'),
                'brands': Brand.objects.all().order_by('name'),
                'helmet_types': Helmet.HELMET_TYPES,
                'sizes': Helmet.SIZES,
                'certifications': Helmet.CERTIFICATIONS,
            })

        try:
            price = float(price_raw)
            discount_price = float(discount_raw) if discount_raw not in (None, '') else None
            stock = int(stock_raw)
        except (TypeError, ValueError):
            messages.error(request, 'Price, discount price and stock must be valid numbers.')
            return redirect('accounts:staff_product_edit', helmet_id=helmet.id)

        brand = Brand.objects.filter(id=brand_id).first()
        category = Category.objects.filter(id=category_id).first()
        if not brand or not category:
            messages.error(request, 'Selected brand or category does not exist.')
            return redirect('accounts:staff_product_edit', helmet_id=helmet.id)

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

        messages.success(request, f'Product "{helmet.name}" updated. Storefront now shows the new details.')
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