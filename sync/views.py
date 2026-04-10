import hashlib
import hmac
import json
import logging

from django.conf import settings
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .csv_sync import sync_pull_marchand_csv, fetch_marchand_rows, build_csv_content, save_csv_locally
from .scheduler import get_scheduler
from dashboard.kobo_marchand_service import invalidate_cache as _invalidate_marchand
from dashboard.kobo_opener_service   import invalidate_cache as _invalidate_opener

logger = logging.getLogger('sync')


def admin_required(view_func):
    decorated = user_passes_test(
        lambda u: u.is_active and u.is_staff,
        login_url='login'
    )(view_func)
    return login_required(decorated)


@admin_required
def sync_status(request):
    """Page d'état du scheduler et historique des syncs."""
    scheduler = get_scheduler()
    job_info  = None
    if scheduler and scheduler.running:
        jobs = scheduler.get_jobs()
        for j in jobs:
            if j.id == 'sync_pull_marchand':
                job_info = {
                    'name':     j.name,
                    'next_run': j.next_run_time.strftime('%Y-%m-%d %H:%M:%S') if j.next_run_time else '—',
                }

    from django.conf import settings
    import os
    csv_path   = settings.PULL_MARCHAND_CSV_PATH
    csv_exists = os.path.exists(csv_path)
    csv_mtime  = None
    csv_lines  = 0
    if csv_exists:
        import datetime
        csv_mtime = datetime.datetime.fromtimestamp(os.path.getmtime(csv_path)).strftime('%Y-%m-%d %H:%M:%S')
        with open(csv_path, encoding='utf-8') as f:
            csv_lines = sum(1 for _ in f) - 1  # minus header

    # Tokens de sécurité
    csv_token    = getattr(settings, 'CSV_API_TOKEN',      '')
    webhook_sec  = getattr(settings, 'KOBO_WEBHOOK_SECRET', '')
    interval_min = getattr(settings, 'PULL_CSV_SYNC_INTERVAL_MIN', 30)

    # Aperçu masqué du token pour l'affichage dans l'URL (sécurité)
    csv_token_preview = csv_token  # on l'affiche complet dans l'URL (côté admin seulement)

    return render(request, 'dashboard/sync/sync_status.html', {
        'scheduler_running':  scheduler.running if scheduler else False,
        'job_info':           job_info,
        'csv_exists':         csv_exists,
        'csv_mtime':          csv_mtime,
        'csv_lines':          csv_lines,
        'csv_path':           csv_path,
        'interval_min':       interval_min,
        'webhook_ok':         bool(webhook_sec),
        'csv_token_ok':       bool(csv_token),
        'csv_token_preview':  csv_token,
        'kobo_opener_uid':    getattr(settings, 'KOBO_OPENER_ASSET_UID', ''),
    })


@admin_required
def trigger_sync(request):
    """Déclenche un sync immédiat via bouton (AJAX POST)."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Méthode non autorisée.'}, status=405)
    result = sync_pull_marchand_csv()
    # Invalider le cache dashboard pour que les données soient rechargées
    _invalidate_marchand()
    _invalidate_opener()
    return JsonResponse(result)


# ══════════════════════════════════════════════════════════════
#  TÉLÉCHARGEMENT CSV — mise à jour manuelle dans Kobo
# ══════════════════════════════════════════════════════════════

@admin_required
def download_pull_csv(request):
    """
    Génère pull_marchand.csv à la volée depuis KoboToolbox et le
    retourne en téléchargement direct (pas d'upload API).
    L'utilisateur l'uploade ensuite manuellement dans les médias Kobo.
    """
    try:
        submissions  = fetch_marchand_rows()
        if not submissions:
            return HttpResponse(
                "Aucune donnée trouvée dans KoboToolbox.",
                status=502, content_type='text/plain'
            )
        csv_content  = build_csv_content(submissions)
        save_csv_locally(csv_content)          # sauvegarde locale aussi

        response = HttpResponse(
            csv_content.encode('utf-8'),   # sans BOM — KoboToolbox lit UTF-8 natif
            content_type='text/csv; charset=utf-8'
        )
        response['Content-Disposition'] = 'attachment; filename="pull_marchand.csv"'
        logger.info("CSV pull_marchand généré et téléchargé (%d lignes).", len(submissions))
        return response

    except Exception as e:
        logger.error("Erreur génération CSV : %s", e)
        return HttpResponse(f"Erreur : {e}", status=500, content_type='text/plain')


# ══════════════════════════════════════════════════════════════
#  WEBHOOK KOBOTOOLBOX — déclenchement instantané
# ══════════════════════════════════════════════════════════════

@csrf_exempt
@require_POST
def kobo_webhook(request):
    """
    Endpoint appelé par KoBoToolbox REST Services à chaque nouvelle
    soumission du formulaire Marchands (Formulaire 1).

    ► Configuration dans KoBoToolbox :
      Formulaire 1 → SETTINGS → REST Services → + Nouvel endpoint
        URL     : https://votre-domaine.com/sync/webhook/
        Type    : JSON
        En-têtes personnalisés :
          Nom    : X-Webhook-Secret
          Valeur : (valeur de KOBO_WEBHOOK_SECRET dans .env)

    ► Sécurité : le header X-Webhook-Secret est comparé au secret configuré.
      Si KOBO_WEBHOOK_SECRET est vide, la vérification est ignorée (dev).
    """
    # ── Vérification du secret ──────────────────────────────────
    expected_secret = getattr(settings, 'KOBO_WEBHOOK_SECRET', '')
    if expected_secret:
        received_secret = request.headers.get('X-Webhook-Secret', '')
        if not hmac.compare_digest(received_secret, expected_secret):
            logger.warning("Webhook : secret invalide reçu (%s…)", received_secret[:8])
            return JsonResponse({'error': 'Unauthorized'}, status=401)

    # ── Log de la soumission reçue ──────────────────────────────
    try:
        payload = json.loads(request.body.decode('utf-8'))
        submission_id = payload.get('_id') or payload.get('id') or '?'
        logger.info("Webhook reçu : nouvelle soumission Marchand id=%s → sync lancé.", submission_id)
    except Exception:
        logger.info("Webhook reçu (payload non JSON) → sync lancé.")

    # ── Sync asynchrone dans un thread (ne bloque pas la réponse) ─
    import threading
    thread = threading.Thread(target=_async_sync, daemon=True)
    thread.start()

    # KoBoToolbox attend un 200 rapidement — on répond immédiatement
    return JsonResponse({'status': 'ok', 'message': 'Sync lancé en arrière-plan.'})


def _async_sync():
    """Exécute le sync dans un thread séparé pour ne pas bloquer le webhook."""
    try:
        result = sync_pull_marchand_csv()
        # Invalider le cache pour que le dashboard recharge les nouvelles données
        _invalidate_marchand()
        _invalidate_opener()
        logger.info("Sync webhook terminé + cache invalidé : %s", result)
    except Exception as e:
        logger.error("Erreur sync webhook : %s", e)
