from django.contrib import admin
from django.urls import path, include
from django.contrib.auth import views as auth_views
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic import RedirectView

urlpatterns = [
    path('admin/',       admin.site.urls),
    path('login/',       auth_views.LoginView.as_view(template_name='dashboard/login.html'), name='login'),
    path('favicon.ico',  RedirectView.as_view(url='/static/img/logo_mixx.png', permanent=True)),
    path('',             include('dashboard.urls')),
    path('sync/',        include('sync.urls')),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
