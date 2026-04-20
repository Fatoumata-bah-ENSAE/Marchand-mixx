from django.urls import path
from django.shortcuts import redirect

from . import views

urlpatterns = [
    # ── Redirections racine ──────────────────────────────────────
    path('', lambda req: redirect('dashboard_marchand'), name='home'),

    # ── Onglet 1 : Dashboard Marchands ────────────────────────────
    path('marchands/',                              views.dashboard_marchand,   name='dashboard_marchand'),
    path('marchands/traitement/<str:num_marchand>/', views.api_traitement_update, name='api_traitement_update'),

    # ── Onglet 2 : Dashboard Opener (pose QR) ────────────────────
    path('openers/',                                views.dashboard_opener,     name='dashboard_opener'),

    # ── Onglet 3 : Création QR (2 sous-onglets) ──────────────────
    path('qr-creation/',                            views.qr_creation,          name='qr_creation'),
    path('qr-creation/statut/<str:num_marchand>/',  views.api_statut_qr_update, name='api_statut_qr_update'),
    path('qr-creation/impression/',                 views.api_impression_create, name='api_impression_create'),
    path('qr-creation/impression/<int:pk>/',        views.api_impression_update, name='api_impression_update'),
    path('qr-creation/impression/<int:pk>/delete/', views.api_impression_delete, name='api_impression_delete'),

    # ── Cartographie ─────────────────────────────────────────────
    path('cartographie/',                           views.carto_marchand,       name='carto_marchand'),

    # ── Auth ──────────────────────────────────────────────────────
    path('logout/',                                 views.custom_logout,        name='logout'),

    # ── Endpoint CSV public (pull_marchand.csv) ───────────────────
    path('api/pull-marchand-csv/',                  views.serve_pull_csv,       name='serve_pull_csv'),

    # ── Statut cache (polling page de chargement) ────────────────
    path('api/cache-status/',                       views.cache_status,         name='cache_status'),

    # ── Diagnostic API Kobo ───────────────────────────────────────
    path('api/diagnostic/',                         views.kobo_diagnostic,      name='kobo_diagnostic'),

    # ── Proxy image KoboToolbox ──────────────────────────────────
    path('api/kobo-image/',                         views.api_image_proxy,      name='api_image_proxy'),

    # ── Gestion utilisateurs (admin custom) ──────────────────────
    path('gestion/utilisateurs/',                         views.admin_users,        name='admin_users'),
    path('gestion/utilisateurs/creer/',                   views.admin_user_create,  name='admin_user_create'),
    path('gestion/utilisateurs/<int:user_id>/modifier/',  views.admin_user_edit,    name='admin_user_edit'),
    path('gestion/utilisateurs/<int:user_id>/statut/',    views.admin_user_toggle,  name='admin_user_toggle'),
    path('gestion/utilisateurs/<int:user_id>/supprimer/', views.admin_user_delete,  name='admin_user_delete'),
]
