from django.urls import path
from . import views

urlpatterns = [
    # ── Redirections racine ──────────────────────────────────────
    path('', lambda req: __import__('django.shortcuts', fromlist=['redirect']).redirect('dashboard_marchand'), name='home'),

    # ── Dashboard Marchands (Form 1) ─────────────────────────────
    path('marchands/',              views.dashboard_marchand,  name='dashboard_marchand'),
    path('marchands/export/',       views.export_marchand_xlsx, name='export_marchand'),
    path('marchands/api/data/',     views.api_marchand_data,   name='api_marchand_data'),

    # ── Dashboard Opener (Form 2) ────────────────────────────────
    path('openers/',                views.dashboard_opener,    name='dashboard_opener'),
    path('openers/export/',         views.export_opener_xlsx,  name='export_opener'),
    path('openers/api/data/',       views.api_opener_data,     name='api_opener_data'),

    # ── Cartographie Marchands ───────────────────────────────────
    path('cartographie/',           views.carto_marchand,      name='carto_marchand'),

    # ── Auth ──────────────────────────────────────────────────────
    path('logout/',                 views.custom_logout,       name='logout'),

    # ── Endpoint CSV public (KoboToolbox le télécharge via cette URL) ──
    # À mettre dans KoboToolbox médias : /api/pull-marchand-csv/?token=XXXXX
    path('api/pull-marchand-csv/',  views.serve_pull_csv,      name='serve_pull_csv'),

    # ── Statut cache (polling page de chargement) ─────────────────
    path('api/cache-status/',       views.cache_status,        name='cache_status'),

    # ── Diagnostic API ────────────────────────────────────────────
    path('api/diagnostic/',         views.kobo_diagnostic,     name='kobo_diagnostic'),

    # ── Gestion utilisateurs (admin custom) ──────────────────────
    path('gestion/utilisateurs/',                         views.admin_users,       name='admin_users'),
    path('gestion/utilisateurs/creer/',                   views.admin_user_create, name='admin_user_create'),
    path('gestion/utilisateurs/<int:user_id>/modifier/',  views.admin_user_edit,   name='admin_user_edit'),
    path('gestion/utilisateurs/<int:user_id>/statut/',    views.admin_user_toggle, name='admin_user_toggle'),
    path('gestion/utilisateurs/<int:user_id>/supprimer/', views.admin_user_delete, name='admin_user_delete'),
]
