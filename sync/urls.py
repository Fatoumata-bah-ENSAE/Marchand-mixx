from django.urls import path
from . import views

urlpatterns = [
    path('statut/',        views.sync_status,      name='sync_status'),
    path('lancer/',        views.trigger_sync,      name='sync_trigger'),
    path('telecharger/',   views.download_pull_csv, name='download_pull_csv'),
    # ── Webhook KoBoToolbox (appelé par Kobo REST Services) ──────
    path('webhook/',       views.kobo_webhook,      name='kobo_webhook'),
]
