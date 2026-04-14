import io
import json
import zipfile

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import User
from django.http import HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import UserCreateForm, UserEditForm
from .kobo_marchand_service import (
    fetch_submissions as fetch_marchands,
    normalize as normalize_marchands,
    compute_kpis as kpis_marchands,
    get_cache_timestamp as marchand_cache_ts,
    is_cache_ready as marchand_cache_ready,
    start_background_fetch as marchand_bg_fetch,
    LABELS as LABELS_MARCHAND,
)
from .kobo_opener_service import (
    fetch_submissions as fetch_openers,
    normalize as normalize_openers,
    compute_kpis as kpis_openers,
    get_cache_timestamp as opener_cache_ts,
    is_cache_ready as opener_cache_ready,
    start_background_fetch as opener_bg_fetch,
    LABELS as LABELS_OPENER,
)
# Colonnes export Excel Opener (correspond aux clés de normalize_openers)
OPENER_EXPORT_COLS = [
    'num_marchand_pull', 'nom_structure_marchand', 'type_structure_marchand',
    'profil_marchand', 'region', 'departement', 'adresse', 'cni_passeport',
    'latitude_marchand', 'longitude_marchand', 'latitude_opener', 'longitude_opener',
    'distance_m', 'duree_visite_min', 'date_suivi',
]

BLUE = '1B1464'
YELL = 'FFC000'


# ── Utilitaires données ────────────────────────────────────────

def _deduplicate_by_marchand(rows: list) -> list:
    """
    Garde la première soumission par numéro marchand.
    KoboToolbox renvoie les résultats dans l'ordre chronologique
    (plus ancienne en premier), donc « première » = soumission originale.
    Les lignes sans numéro marchand sont conservées telles quelles.
    """
    seen: set = set()
    result: list = []
    for row in rows:
        num = (row.get('num_marchand_pull') or '').strip()
        if num:
            if num in seen:
                continue
            seen.add(num)
        result.append(row)
    return result


# ── Décorateurs ────────────────────────────────────────────────
def admin_required(view_func):
    decorated = user_passes_test(
        lambda u: u.is_active and u.is_staff,
        login_url='login'
    )(view_func)
    return login_required(decorated)


def custom_logout(request):
    logout(request)
    return redirect('login')


# ══════════════════════════════════════════════════════════════
#  DASHBOARD MARCHANDS (Formulaire 1)
# ══════════════════════════════════════════════════════════════

@login_required
def dashboard_marchand(request):
    # Cache vide → lancer le fetch en arrière-plan + afficher page d'attente
    if not marchand_cache_ready():
        marchand_bg_fetch()
        return render(request, 'dashboard/loading.html', {
            'page_title':  'Marchands',
            'poll_url':    '/api/cache-status/?type=marchand',
            'redirect_url': request.path,
        })

    submissions = fetch_marchands()
    rows        = normalize_marchands(submissions)
    kpis        = kpis_marchands(rows)

    rows_dedup = _deduplicate_by_marchand(rows)

    context = {
        'kpis':            kpis,
        'nb_rows':         len(rows_dedup),
        'cache_at':        marchand_cache_ts(),
        'rows_json':       json.dumps(rows_dedup, ensure_ascii=False, default=str),
        'region_labels_j': json.dumps(kpis['region_labels']),
        'region_values_j': json.dumps(kpis['region_values']),
        'type_labels_j':   json.dumps(list(kpis['types'].keys())),
        'type_values_j':   json.dumps(list(kpis['types'].values())),
        'profil_labels_j': json.dumps(list(kpis['profils'].keys())),
        'profil_values_j': json.dumps(list(kpis['profils'].values())),
        'mois_labels_j':   json.dumps(kpis['mois_labels']),
        'mois_values_j':   json.dumps(kpis['mois_values']),
        'equipe_labels_j': json.dumps(list(kpis['equipes'].keys())),
        'equipe_values_j': json.dumps(list(kpis['equipes'].values())),
    }
    return render(request, 'dashboard/dashboard_marchand.html', context)


@login_required
def api_marchand_data(request):
    """Endpoint JSON pour DataTable AJAX (formulaire Marchands)."""
    if not marchand_cache_ready():
        # Cache pas encore prêt — retourner vide sans déclencher un fetch
        # (le fetch tourne déjà en arrière-plan via la page de chargement)
        return JsonResponse({'data': [], 'total': 0, 'loading': True})
    submissions = fetch_marchands()
    rows        = normalize_marchands(submissions)
    return JsonResponse({'data': rows, 'total': len(rows)})


@login_required
def export_marchand_xlsx(request):
    """Exporte les données Marchands en .xlsx."""
    if not marchand_cache_ready():
        return HttpResponse("Données en cours de chargement. Réessayez dans 1-2 minutes.",
                            status=503, content_type='text/plain')
    submissions = fetch_marchands()
    rows        = normalize_marchands(submissions)
    # Exclure les champs internes non destinés à l'export
    EXCLUDE = {'_submission_time', '_id', 'images'}
    COLS = [k for k in LABELS_MARCHAND.keys() if k not in EXCLUDE]
    return _build_xlsx(
        rows, COLS, LABELS_MARCHAND,
        title='Demandes Création Marchand – Mixx by YAS',
        filename='demandes_creation_marchand.xlsx',
        sheet='Demandes QR',
    )


# ══════════════════════════════════════════════════════════════
#  DASHBOARD OPENER (Formulaire 2)
# ══════════════════════════════════════════════════════════════

@login_required
def dashboard_opener(request):
    # Cache vide → lancer le fetch en arrière-plan + afficher page d'attente
    if not opener_cache_ready():
        opener_bg_fetch()
        return render(request, 'dashboard/loading.html', {
            'page_title':   'Suivi Opener',
            'poll_url':     '/api/cache-status/?type=opener',
            'redirect_url':  request.path,
        })

    submissions = fetch_openers()
    rows        = normalize_openers(submissions)
    kpis        = kpis_openers(rows)

    rows_dedup = _deduplicate_by_marchand(rows)

    context = {
        'kpis':              kpis,
        'nb_rows':           len(rows_dedup),
        'cache_at':          opener_cache_ts(),
        'rows_json':         json.dumps(rows_dedup, ensure_ascii=False, default=str),
        'region_labels_j':   json.dumps(kpis['region_labels']),
        'region_values_j':   json.dumps(kpis['region_values']),
        'type_labels_j':     json.dumps(list(kpis['types'].keys())),
        'type_values_j':     json.dumps(list(kpis['types'].values())),
        'profil_labels_j':   json.dumps(list(kpis['profils'].keys())),
        'profil_values_j':   json.dumps(list(kpis['profils'].values())),
        'mois_labels_j':     json.dumps(kpis['mois_labels']),
        'mois_values_j':     json.dumps(kpis['mois_values']),
        'marchand_labels_j': json.dumps([m[0] for m in kpis['top_marchands']]),
        'marchand_values_j': json.dumps([m[1] for m in kpis['top_marchands']]),
    }
    return render(request, 'dashboard/dashboard_opener.html', context)


@login_required
def api_opener_data(request):
    """Endpoint JSON pour DataTable AJAX (formulaire Opener)."""
    if not opener_cache_ready():
        return JsonResponse({'data': [], 'total': 0, 'loading': True})
    submissions = fetch_openers()
    rows        = normalize_openers(submissions)
    return JsonResponse({'data': rows, 'total': len(rows)})


@login_required
def export_opener_xlsx(request):
    """Exporte les données Opener en .xlsx."""
    if not opener_cache_ready():
        return HttpResponse("Données en cours de chargement. Réessayez dans 1-2 minutes.",
                            status=503, content_type='text/plain')
    submissions = fetch_openers()
    rows        = normalize_openers(submissions)
    return _build_xlsx(
        rows, OPENER_EXPORT_COLS, LABELS_OPENER,
        title='Suivi Création Marchand – Mixx by YAS',
        filename='suivi_opener_mixx.xlsx',
        sheet='Suivi Opener',
    )


# ══════════════════════════════════════════════════════════════
#  CARTOGRAPHIE MARCHANDS
# ══════════════════════════════════════════════════════════════

@login_required
def carto_marchand(request):
    """Carte Leaflet : points GPS individuels de chaque marchand."""
    if not marchand_cache_ready():
        marchand_bg_fetch()
        return render(request, 'dashboard/loading.html', {
            'page_title':   'Carte Marchands',
            'poll_url':     '/api/cache-status/?type=marchand',
            'redirect_url':  request.path,
        })

    submissions = fetch_marchands()
    rows        = normalize_marchands(submissions)

    points = []
    for r in rows:
        lat = r.get('latitude')
        lng = r.get('longitude')
        if lat in ('', None) or lng in ('', None):
            continue
        try:
            lat_f, lng_f = float(lat), float(lng)
            if abs(lat_f) > 90 or abs(lng_f) > 180:
                continue
        except (TypeError, ValueError):
            continue
        points.append({
            'lat':              lat_f,
            'lng':              lng_f,
            'nom':              r.get('nom_structure_marchand', ''),
            'type':             r.get('type_structure_marchand', ''),
            'profil':           r.get('profil_marchand', ''),
            'region':           r.get('region', ''),
            'departement':      r.get('departement', ''),
            'adresse':          r.get('adresse', ''),
            'num_marchand':     r.get('num_marchand_pull', ''),
            'equipe':           r.get('equipe', ''),
        })

    # Stats par région pour le panneau latéral
    regions = {}
    for p in points:
        reg = p['region'] or 'Non renseigné'
        regions[reg] = regions.get(reg, 0) + 1
    regions_sorted = sorted(regions.items(), key=lambda x: x[1], reverse=True)

    return render(request, 'dashboard/carto_marchand.html', {
        'points_json':   json.dumps(points, ensure_ascii=False),
        'nb_points':     len(points),
        'nb_total':      len(rows),
        'regions_json':  json.dumps([{'region': r, 'count': c} for r, c in regions_sorted],
                                    ensure_ascii=False),
        'nb_regions':    len(regions),
    })


# ══════════════════════════════════════════════════════════════
#  DIAGNOSTICS API
# ══════════════════════════════════════════════════════════════

def serve_pull_csv(request):
    """
    ── Endpoint public sécurisé par token ──────────────────────────
    Sert pull_marchand.csv en direct pour que KoboToolbox puisse le
    télécharger automatiquement via l'URL dans les médias du formulaire.

    URL à configurer dans KoboToolbox médias (Formulaire 2) :
      https://votre-domaine.com/api/pull-marchand-csv/?token=VOTRE_TOKEN

    ► Si CSV_API_TOKEN est vide dans .env, l'endpoint est ouvert (dev).
    ► En prod, définissez CSV_API_TOKEN avec une valeur aléatoire forte.
    """
    from django.conf import settings as djset
    import os

    # Vérification du token
    expected = getattr(djset, 'CSV_API_TOKEN', '')
    if expected:
        received = request.GET.get('token', '')
        if received != expected:
            return HttpResponse('Accès refusé : token invalide.', status=403,
                                content_type='text/plain')

    csv_path = djset.PULL_MARCHAND_CSV_PATH

    # Si le fichier n'existe pas encore, on le génère à la volée
    if not os.path.exists(csv_path):
        from sync.csv_sync import fetch_marchand_rows, build_csv_content, save_csv_locally
        submissions  = fetch_marchand_rows()
        csv_content  = build_csv_content(submissions)
        save_csv_locally(csv_content)

    if not os.path.exists(csv_path):
        return HttpResponse('CSV non disponible — aucune donnée.', status=503,
                            content_type='text/plain')

    with open(csv_path, 'rb') as f:
        content = f.read()

    response = HttpResponse(content, content_type='text/csv')
    response['Content-Disposition'] = 'inline; filename="pull_marchand.csv"'
    response['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@login_required
def cache_status(request):
    """
    Polling endpoint utilisé par la page de chargement.
    GET /api/cache-status/?type=marchand|opener
    Retourne {"ready": true} quand le cache est disponible.
    """
    cache_type = request.GET.get('type', 'marchand')
    if cache_type == 'opener':
        ready = opener_cache_ready()
    else:
        ready = marchand_cache_ready()
    return JsonResponse({'ready': ready})


@login_required
def kobo_diagnostic(request):
    import requests as http_req
    from django.conf import settings as djset
    token = djset.KOBO_API_TOKEN
    base  = djset.KOBO_BASE_URL
    uid_m = djset.KOBO_MARCHAND_ASSET_UID
    uid_o = djset.KOBO_OPENER_ASSET_UID

    result = {'steps': []}
    hdrs   = {'Authorization': f"Token {token}"}

    # Auth
    try:
        r = http_req.get(f"{base}/api/v2/me/", headers=hdrs, timeout=10)
        result['steps'].append({
            'test': 'Authentification', 'ok': r.ok, 'status': r.status_code,
            'detail': r.json().get('username', '') if r.ok else r.text[:120],
        })
    except Exception as e:
        result['steps'].append({'test': 'Authentification', 'ok': False, 'detail': str(e)})

    for label, uid in [('Formulaire Marchands', uid_m), ('Formulaire Opener', uid_o)]:
        if not uid:
            result['steps'].append({'test': label, 'ok': False, 'detail': 'UID non configuré'})
            continue
        try:
            r = http_req.get(f"{base}/api/v2/assets/{uid}/?format=json", headers=hdrs, timeout=10)
            result['steps'].append({
                'test': label, 'ok': r.ok, 'status': r.status_code,
                'detail': r.json().get('name', '') if r.ok else r.text[:120],
            })
        except Exception as e:
            result['steps'].append({'test': label, 'ok': False, 'detail': str(e)})

    result['all_ok'] = all(s['ok'] for s in result['steps'])
    return JsonResponse(result, json_dumps_params={'ensure_ascii': False})


# ══════════════════════════════════════════════════════════════
#  UTILITAIRE EXPORT XLSX
# ══════════════════════════════════════════════════════════════

def _build_xlsx(rows, cols, labels, title, filename, sheet):
    thin = Side(style='thin', color='CCCCCC')
    brd  = Border(left=thin, right=thin, top=thin, bottom=thin)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet

    nb_cols = len(cols)
    last_col = openpyxl.utils.get_column_letter(nb_cols)

    # Titre
    ws.merge_cells(f"A1:{last_col}1")
    tc = ws['A1']
    tc.value     = title
    tc.font      = Font(name='Arial', bold=True, color='FFFFFF', size=13)
    tc.fill      = PatternFill('solid', start_color=BLUE)
    tc.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    ws.row_dimensions[1].height = 32

    # En-têtes
    for ci, col in enumerate(cols, 1):
        c = ws.cell(row=2, column=ci, value=labels.get(col, col))
        c.font      = Font(name='Arial', bold=True, color='FFFFFF', size=10)
        c.fill      = PatternFill('solid', start_color=BLUE)
        c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        c.border    = brd
    ws.row_dimensions[2].height = 22

    # Données
    body_font = Font(name='Arial', size=10)
    left_aln  = Alignment(vertical='center', wrap_text=True)
    for ri, row in enumerate(rows, 3):
        for ci, col in enumerate(cols, 1):
            val  = row.get(col, '') or ''
            cell = ws.cell(row=ri, column=ci, value=str(val))
            cell.font      = body_font
            cell.alignment = left_aln
            cell.border    = brd
            if ri % 2 == 0:
                cell.fill = PatternFill('solid', start_color='EEF2FB')
        ws.row_dimensions[ri].height = 18

    # Largeurs auto
    for ci, col in enumerate(cols, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(ci)].width = 20

    ws.freeze_panes = 'A3'

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    resp = HttpResponse(
        buf.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    resp['Content-Disposition'] = f'attachment; filename="{filename}"'
    return resp


# ══════════════════════════════════════════════════════════════
#  ADMINISTRATION UTILISATEURS
# ══════════════════════════════════════════════════════════════

@admin_required
def admin_users(request):
    q     = request.GET.get('q', '').strip()
    users = User.objects.all().order_by('-date_joined')
    if q:
        users = (
            users.filter(username__icontains=q) |
            users.filter(first_name__icontains=q) |
            users.filter(last_name__icontains=q) |
            users.filter(email__icontains=q)
        ).distinct()
    stats = {
        'total':    User.objects.count(),
        'actifs':   User.objects.filter(is_active=True).count(),
        'admins':   User.objects.filter(is_staff=True).count(),
        'inactifs': User.objects.filter(is_active=False).count(),
    }
    return render(request, 'dashboard/admin/users_list.html', {
        'users': users, 'stats': stats, 'q': q,
    })


@admin_required
def admin_user_create(request):
    if request.method == 'POST':
        form = UserCreateForm(request.POST)
        if form.is_valid():
            user = form.save()
            messages.success(request, f"Utilisateur « {user.get_full_name() or user.username} » créé.")
            return redirect('admin_users')
    else:
        form = UserCreateForm()
    return render(request, 'dashboard/admin/user_form.html', {
        'form': form, 'action': 'Créer', 'is_create': True,
    })


@admin_required
def admin_user_edit(request, user_id):
    user = get_object_or_404(User, pk=user_id)
    if request.method == 'POST':
        form = UserEditForm(request.POST, instance=user)
        if form.is_valid():
            form.save()
            messages.success(request, f"Utilisateur « {user.get_full_name() or user.username} » mis à jour.")
            return redirect('admin_users')
    else:
        form = UserEditForm(instance=user)
    return render(request, 'dashboard/admin/user_form.html', {
        'form': form, 'action': 'Modifier', 'edited_user': user, 'is_create': False,
    })


@admin_required
def admin_user_toggle(request, user_id):
    user = get_object_or_404(User, pk=user_id)
    if user == request.user:
        messages.error(request, "Vous ne pouvez pas désactiver votre propre compte.")
        return redirect('admin_users')
    user.is_active = not user.is_active
    user.save()
    etat = "activé" if user.is_active else "désactivé"
    messages.success(request, f"Compte de « {user.username} » {etat}.")
    return redirect('admin_users')


@admin_required
def admin_user_delete(request, user_id):
    user = get_object_or_404(User, pk=user_id)
    if user == request.user:
        messages.error(request, "Vous ne pouvez pas supprimer votre propre compte.")
        return redirect('admin_users')
    if request.method == 'POST':
        nom = user.get_full_name() or user.username
        user.delete()
        messages.success(request, f"Utilisateur « {nom} » supprimé.")
        return redirect('admin_users')
    return render(request, 'dashboard/admin/user_confirm_delete.html', {'edited_user': user})


# ══════════════════════════════════════════════════════════════
#  DASHBOARD CRÉATION QR
# ══════════════════════════════════════════════════════════════

@login_required
def dashboard_qr(request):
    """Dashboard de traitement des demandes de création QR marchand."""
    from .models import TraitementQR

    if not marchand_cache_ready():
        marchand_bg_fetch()
        return render(request, 'dashboard/loading.html', {
            'page_title':   'Création QR',
            'poll_url':     '/api/cache-status/?type=marchand',
            'redirect_url':  request.path,
        })

    submissions  = fetch_marchands()
    rows         = normalize_marchands(submissions)
    rows_dedup   = _deduplicate_by_marchand(rows)

    # Récupérer tous les traitements stockés en base
    traitements = {t.num_marchand: t for t in TraitementQR.objects.all()}

    # Fusionner données Kobo + traitements DB
    for row in rows_dedup:
        num = row.get('num_marchand_pull', '')
        t   = traitements.get(num)
        if t:
            row['traitement']  = t.traitement
            row['raison_rejet'] = t.raison_rejet
            row['qr_genere']   = t.qr_genere
            row['updated_at']  = t.updated_at.strftime('%d/%m/%Y %H:%M') if t.updated_at else ''
        else:
            row['traitement']  = 'non_traite'
            row['raison_rejet'] = ''
            row['qr_genere']   = False
            row['updated_at']  = ''

    # ── KPIs QR ──────────────────────────────────────────────────
    total        = len(rows_dedup)
    valides      = sum(1 for r in rows_dedup if r['traitement'] == 'valide')
    rejetes      = sum(1 for r in rows_dedup if r['traitement'] == 'rejete')
    non_traites  = sum(1 for r in rows_dedup if r['traitement'] == 'non_traite')
    qr_generes   = sum(1 for r in rows_dedup if r['qr_genere'])
    traites      = valides + rejetes

    kpis = {
        'total':           total,
        'valides':         valides,
        'rejetes':         rejetes,
        'non_traites':     non_traites,
        'qr_generes':      qr_generes,
        'qr_restants':     max(valides - qr_generes, 0),
        'taux_validation': round(valides  / total   * 100, 1) if total  else 0,
        'taux_traitement': round(traites  / total   * 100, 1) if total  else 0,
    }

    # Séries pour graphiques
    traitement_labels = ['Validé', 'Rejeté', 'Non traité']
    traitement_values = [valides, rejetes, non_traites]
    qr_labels  = ['QR générés', 'En attente']
    qr_values  = [qr_generes, max(valides - qr_generes, 0)]

    context = {
        'kpis':                  kpis,
        'nb_rows':               total,
        'cache_at':              marchand_cache_ts(),
        'rows_json':             json.dumps(rows_dedup, ensure_ascii=False, default=str),
        'traitement_labels_j':   json.dumps(traitement_labels),
        'traitement_values_j':   json.dumps(traitement_values),
        'qr_labels_j':           json.dumps(qr_labels),
        'qr_values_j':           json.dumps(qr_values),
    }
    return render(request, 'dashboard/qr_creation.html', context)


@login_required
def api_qr_update(request, num_marchand):
    """
    AJAX POST — met à jour le traitement d'un dossier marchand.
    Body JSON : { traitement?, raison_rejet?, qr_genere? }
    """
    if request.method != 'POST':
        return JsonResponse({'error': 'Méthode non autorisée'}, status=405)

    from .models import TraitementQR
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'JSON invalide'}, status=400)

    obj, _ = TraitementQR.objects.get_or_create(
        num_marchand=num_marchand,
        defaults={'updated_by': request.user},
    )

    if 'traitement' in data:
        val = data['traitement']
        if val in ('non_traite', 'valide', 'rejete'):
            obj.traitement = val
            # Réinitialiser la raison si le statut n'est plus "rejeté"
            if val != 'rejete':
                obj.raison_rejet = ''

    if 'raison_rejet' in data:
        obj.raison_rejet = str(data['raison_rejet'])

    if 'qr_genere' in data:
        obj.qr_genere = bool(data['qr_genere'])

    obj.updated_by = request.user
    obj.save()

    return JsonResponse({
        'success':      True,
        'traitement':   obj.traitement,
        'raison_rejet': obj.raison_rejet,
        'qr_genere':    obj.qr_genere,
    })


@login_required
def api_image_proxy(request):
    """
    Proxy authentifié pour les images KoboToolbox.
    GET /api/kobo-image/?url=<download_url>
    Vérifie que l'URL pointe vers KOBO_BASE_URL avant de transférer.
    """
    import requests as http_req
    from django.conf import settings as djset

    url = request.GET.get('url', '').strip()
    if not url:
        return HttpResponse('Paramètre url manquant.', status=400)

    # Sécurité : uniquement les URLs KoboToolbox configurées
    kobo_base = djset.KOBO_BASE_URL.rstrip('/')
    if not url.startswith(kobo_base):
        return HttpResponse('URL non autorisée.', status=403)

    try:
        resp = http_req.get(
            url,
            headers={'Authorization': f"Token {djset.KOBO_API_TOKEN}"},
            timeout=20,
            stream=True,
        )
        if not resp.ok:
            return HttpResponse(f'Image non disponible (HTTP {resp.status_code}).', status=502)
        content_type = resp.headers.get('Content-Type', 'image/jpeg')
        return HttpResponse(resp.content, content_type=content_type)
    except Exception as exc:
        return HttpResponse(f'Erreur proxy : {exc}', status=502)


@login_required
def qr_generer_dossiers(request):
    """
    Génère un fichier ZIP contenant un sous-dossier par marchand.
    Chaque sous-dossier est nommé d'après le numéro de téléphone du marchand
    (ou le numéro marchand si le téléphone est absent).
    """
    if not marchand_cache_ready():
        return HttpResponse(
            "Données en cours de chargement. Réessayez dans 1-2 minutes.",
            status=503, content_type='text/plain',
        )

    from .models import TraitementQR

    submissions  = fetch_marchands()
    rows         = normalize_marchands(submissions)
    rows_dedup   = _deduplicate_by_marchand(rows)
    traitements  = {t.num_marchand: t for t in TraitementQR.objects.all()}

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for row in rows_dedup:
            # num_marchand_pull = numéro de téléphone du marchand (identifiant unique)
            num = row.get('num_marchand_pull', '') or ''
            safe_name = num.replace('/', '_').replace('\\', '_').replace(':', '_').strip()
            if not safe_name:
                safe_name = 'inconnu'

            t = traitements.get(num)
            traitement_label = t.get_traitement_display() if t else 'Non traité'
            raison           = (t.raison_rejet or '') if t else ''
            qr_genere_label  = 'Oui' if (t and t.qr_genere) else 'Non'
            updated_at_str   = t.updated_at.strftime('%d/%m/%Y %H:%M') if (t and t.updated_at) else ''

            sep = '=' * 54
            raison_line = f"Raison du rejet   : {raison}\n" if raison else ''

            fiche = (
                f"DOSSIER MARCHAND — Mixx by YAS\n"
                f"{sep}\n"
                f"\nAGENT COLLECTEUR\n"
                f"N° Agent          : {row.get('num_agent', '')}\n"
                f"ID Agent          : {row.get('agent_id', '')}\n"
                f"Nom & Prénom      : {row.get('agent_nom_prenom', '')}\n"
                f"Équipe            : {row.get('equipe', '')}\n"
                f"Team              : {row.get('team', '')}\n"
                f"\nSTRUCTURE MARCHANDE\n"
                f"N° Tél Marchand   : {num}\n"
                f"Nom               : {row.get('nom_structure_marchand', '')}\n"
                f"Type              : {row.get('type_structure_marchand', '')}\n"
                f"Profil            : {row.get('profil_marchand', '')}\n"
                f"\nIDENTITÉ\n"
                f"Nom/Prénom CNI    : {row.get('nom_prenom_cni', '')}\n"
                f"CNI / Passeport   : {row.get('cni_passeport', '')}\n"
                f"Pièces disponibles: {row.get('pieces_dispos', '')}\n"
                f"NINEA             : {row.get('ninea', '')}\n"
                f"RCCM              : {row.get('rccm', '')}\n"
                f"\nCONTACT\n"
                f"Contact gérant    : {row.get('numero_gerant', '')}\n"
                f"Email gérant      : {row.get('email_gerant', '')}\n"
                f"\nLOCALISATION\n"
                f"Région            : {row.get('region', '')}\n"
                f"Département       : {row.get('departement', '')}\n"
                f"Adresse           : {row.get('adresse', '')}\n"
                f"Latitude          : {row.get('latitude', '')}\n"
                f"Longitude         : {row.get('longitude', '')}\n"
                f"\nTRAITEMENT QR\n"
                f"Statut            : {traitement_label}\n"
                f"QR généré         : {qr_genere_label}\n"
                f"{raison_line}"
                f"\nDate remontée     : {row.get('date_remontee_marchand', '')}\n"
                f"Dernière MàJ      : {updated_at_str}\n"
                f"{sep}\n"
            )

            filepath = f"Dossiers_Marchands/{safe_name}/fiche_marchand.txt"
            zf.writestr(filepath, fiche.encode('utf-8'))

    buf.seek(0)
    resp = HttpResponse(buf.read(), content_type='application/zip')
    resp['Content-Disposition'] = 'attachment; filename="dossiers_marchands_mixx.zip"'
    return resp
