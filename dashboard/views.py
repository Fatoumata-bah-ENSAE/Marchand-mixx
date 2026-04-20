import json
from collections import Counter
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import User
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import UserCreateForm, UserEditForm
from .models import TraitementQR, ImpressionQR
from .kobo_marchand_service import (
    fetch_submissions as fetch_marchands,
    normalize as normalize_marchands,
    get_cache_timestamp as marchand_cache_ts,
    is_cache_ready as marchand_cache_ready,
    start_background_fetch as marchand_bg_fetch,
    get_last_error as marchand_last_error,
    is_fetch_running as marchand_fetch_running,
    deduplicate_first,
    LABELS as LABELS_MARCHAND,
)
from .kobo_opener_service import (
    fetch_submissions as fetch_openers,
    normalize as normalize_openers,
    get_cache_timestamp as opener_cache_ts,
    is_cache_ready as opener_cache_ready,
    start_background_fetch as opener_bg_fetch,
    get_last_error as opener_last_error,
    is_fetch_running as opener_fetch_running,
    deduplicate_last,
    LABELS as LABELS_OPENER,
)

# ══════════════════════════════════════════════════════════════
#  Helpers
# ══════════════════════════════════════════════════════════════

def admin_required(view_func):
    decorated = user_passes_test(
        lambda u: u.is_active and u.is_staff,
        login_url='login',
    )(view_func)
    return login_required(decorated)


def custom_logout(request):
    logout(request)
    return redirect('login')


def _apply_filters(rows, request, fields):
    """
    Applique les filtres GET aux lignes. `fields` est un dict :
        { 'nom_get': 'clé_dans_row' }
    Une valeur vide ou 'tous' ne filtre pas.
    """
    filtered = rows
    applied = {}
    for get_name, row_key in fields.items():
        val = (request.GET.get(get_name) or '').strip()
        if val and val.lower() != 'tous':
            applied[get_name] = val
            filtered = [r for r in filtered if (r.get(row_key) or '') == val]
    return filtered, applied


def _distinct_sorted(rows, key):
    vals = {(r.get(key) or '').strip() for r in rows}
    vals.discard('')
    return sorted(vals)


def _merge_traitements(rows):
    """Ajoute traitement / raison_rejet / statut_qr à chaque row."""
    traitements = {
        t.num_marchand: t
        for t in TraitementQR.objects.all()
    }
    for row in rows:
        num = row.get('num_marchand_pull', '')
        t = traitements.get(num)
        if t:
            row['traitement']   = t.traitement
            row['raison_rejet'] = t.raison_rejet
            row['statut_qr']    = t.statut_qr
        else:
            row['traitement']   = 'en_attente'
            row['raison_rejet'] = ''
            row['statut_qr']    = ''
    return rows


def _counts_by(rows, key):
    c = Counter()
    for r in rows:
        v = (r.get(key) or '').strip() or 'Non renseigné'
        c[v] += 1
    return dict(sorted(c.items(), key=lambda x: -x[1]))


def _count_date(rows, key, target_iso):
    return sum(1 for r in rows if (r.get(key) or '')[:10] == target_iso)


def _parse_iso(d: str):
    try:
        return date.fromisoformat(d)
    except Exception:
        return None


# ══════════════════════════════════════════════════════════════
#  ONGLET 1 — DASHBOARD MARCHANDS
# ══════════════════════════════════════════════════════════════

@login_required
def dashboard_marchand(request):
    if not marchand_cache_ready():
        marchand_bg_fetch()
        return render(request, 'dashboard/loading.html', {
            'page_title':   'Marchands',
            'poll_url':     '/api/cache-status/?type=marchand',
            'redirect_url':  request.path,
        })

    rows = normalize_marchands(fetch_marchands())
    rows = deduplicate_first(rows)
    rows = _merge_traitements(rows)

    # Options de filtre (avant filtrage, pour voir toutes les valeurs)
    opts_equipe  = _distinct_sorted(rows, 'equipe')
    opts_profil  = _distinct_sorted(rows, 'profil_marchand')
    opts_type    = _distinct_sorted(rows, 'type_structure_marchand')
    opts_region  = _distinct_sorted(rows, 'region')

    # Application des filtres
    filtered, applied = _apply_filters(rows, request, {
        'equipe': 'equipe',
        'profil': 'profil_marchand',
        'type':   'type_structure_marchand',
        'region': 'region',
    })

    # ── KPIs ────────────────────────────────────────────────────
    today = date.today()
    j0 = today.isoformat()
    j1 = (today - timedelta(days=1)).isoformat()
    j7 = (today - timedelta(days=7)).isoformat()

    # Durée collectée : min(date_remontee) → today
    dates_iso = [r.get('date_remontee_marchand') or '' for r in filtered]
    dates_iso = [d for d in dates_iso if d and len(d) == 10]
    if dates_iso:
        d_min = min(dates_iso)
        try:
            duree_jours = (today - date.fromisoformat(d_min)).days + 1
        except ValueError:
            duree_jours = 0
    else:
        duree_jours = 0

    nb_total = len(filtered)
    nb_j0 = _count_date(filtered, 'date_remontee_marchand', j0)
    nb_j1 = _count_date(filtered, 'date_remontee_marchand', j1)
    nb_j7 = _count_date(filtered, 'date_remontee_marchand', j7)
    nb_valides = sum(1 for r in filtered if r['traitement'] == 'valide')
    nb_rejetes = sum(1 for r in filtered if r['traitement'] == 'rejete')
    nb_non_traites = nb_total - nb_valides - nb_rejetes

    kpis = {
        'duree_jours':    duree_jours,
        'total':          nb_total,
        'nb_j0':          nb_j0,
        'nb_j1':          nb_j1,
        'nb_j7':          nb_j7,
        'valides':        nb_valides,
        'rejetes':        nb_rejetes,
        'non_traites':    nb_non_traites,
    }

    # ── Graphiques ──────────────────────────────────────────────
    profils = _counts_by(filtered, 'profil_marchand')
    types   = _counts_by(filtered, 'type_structure_marchand')
    equipes = _counts_by(filtered, 'equipe')
    regions = _counts_by(filtered, 'region')

    # Validées / Rejetées par profil
    profil_set = sorted(profils.keys())
    profil_valides = [
        sum(1 for r in filtered
            if (r.get('profil_marchand') or 'Non renseigné') == p
            and r['traitement'] == 'valide')
        for p in profil_set
    ]
    profil_rejetes = [
        sum(1 for r in filtered
            if (r.get('profil_marchand') or 'Non renseigné') == p
            and r['traitement'] == 'rejete')
        for p in profil_set
    ]

    context = {
        'kpis':        kpis,
        'nb_rows':     nb_total,
        'cache_at':    marchand_cache_ts(),
        'rows_json':   json.dumps(filtered, ensure_ascii=False, default=str),
        'filters': {
            'equipe':  applied.get('equipe', ''),
            'profil':  applied.get('profil', ''),
            'type':    applied.get('type', ''),
            'region':  applied.get('region', ''),
        },
        'opts_equipe': opts_equipe,
        'opts_profil': opts_profil,
        'opts_type':   opts_type,
        'opts_region': opts_region,

        'profils_labels_j': json.dumps(list(profils.keys())),
        'profils_values_j': json.dumps(list(profils.values())),
        'types_labels_j':   json.dumps(list(types.keys())),
        'types_values_j':   json.dumps(list(types.values())),
        'equipes_labels_j': json.dumps(list(equipes.keys())),
        'equipes_values_j': json.dumps(list(equipes.values())),
        'regions_labels_j': json.dumps(list(regions.keys())),
        'regions_values_j': json.dumps(list(regions.values())),

        'profil_set_j':    json.dumps(profil_set),
        'profil_valides_j': json.dumps(profil_valides),
        'profil_rejetes_j': json.dumps(profil_rejetes),
    }
    return render(request, 'dashboard/dashboard_marchand.html', context)


@login_required
@require_POST
def api_traitement_update(request, num_marchand):
    """
    AJAX — mise à jour de traitement / raison_rejet depuis la DataTable.
    Body JSON : { traitement?, raison_rejet? }
    """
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
        if val in ('en_attente', 'valide', 'rejete'):
            obj.traitement = val
            if val != 'rejete':
                obj.raison_rejet = ''
    if 'raison_rejet' in data:
        obj.raison_rejet = str(data['raison_rejet'])
    obj.updated_by = request.user
    obj.save()
    return JsonResponse({
        'success':      True,
        'traitement':   obj.traitement,
        'raison_rejet': obj.raison_rejet,
    })


# ══════════════════════════════════════════════════════════════
#  ONGLET 2 — DASHBOARD OPENER (pose QR)
# ══════════════════════════════════════════════════════════════

@login_required
def dashboard_opener(request):
    if not opener_cache_ready():
        opener_bg_fetch()
        return render(request, 'dashboard/loading.html', {
            'page_title':   'Suivi Opener',
            'poll_url':     '/api/cache-status/?type=opener',
            'redirect_url':  request.path,
        })

    # Le cache contient déjà les rows dédoublonnées (dernière visite par
    # num_marchand_pull) — dedup appliquée dans kobo_opener_service._do_fetch.
    rows = normalize_openers(fetch_openers())

    opts_equipe = _distinct_sorted(rows, 'equipe')
    opts_profil = _distinct_sorted(rows, 'profil_marchand')
    opts_type   = _distinct_sorted(rows, 'type_structure_marchand')
    opts_region = _distinct_sorted(rows, 'region')

    filtered, applied = _apply_filters(rows, request, {
        'equipe': 'equipe',
        'profil': 'profil_marchand',
        'type':   'type_structure_marchand',
        'region': 'region',
    })

    today = date.today()
    j0 = today.isoformat()
    j1 = (today - timedelta(days=1)).isoformat()
    j7 = (today - timedelta(days=7)).isoformat()

    dates_iso = [r.get('date_depose') or '' for r in filtered]
    dates_iso = [d for d in dates_iso if d and len(d) == 10]
    if dates_iso:
        d_min = min(dates_iso)
        try:
            duree_jours = (today - date.fromisoformat(d_min)).days + 1
        except ValueError:
            duree_jours = 0
    else:
        duree_jours = 0

    kpis = {
        'duree_jours': duree_jours,
        'total':       len(filtered),
        'nb_j0':       _count_date(filtered, 'date_depose', j0),
        'nb_j1':       _count_date(filtered, 'date_depose', j1),
        'nb_j7':       _count_date(filtered, 'date_depose', j7),
    }

    equipes = _counts_by(filtered, 'equipe')
    profils = _counts_by(filtered, 'profil_marchand')
    types   = _counts_by(filtered, 'type_structure_marchand')
    regions = _counts_by(filtered, 'region')

    context = {
        'kpis':      kpis,
        'nb_rows':   len(filtered),
        'cache_at':  opener_cache_ts(),
        'rows_json': json.dumps(filtered, ensure_ascii=False, default=str),
        'filters': {
            'equipe': applied.get('equipe', ''),
            'profil': applied.get('profil', ''),
            'type':   applied.get('type', ''),
            'region': applied.get('region', ''),
        },
        'opts_equipe': opts_equipe,
        'opts_profil': opts_profil,
        'opts_type':   opts_type,
        'opts_region': opts_region,

        'equipes_labels_j': json.dumps(list(equipes.keys())),
        'equipes_values_j': json.dumps(list(equipes.values())),
        'profils_labels_j': json.dumps(list(profils.keys())),
        'profils_values_j': json.dumps(list(profils.values())),
        'types_labels_j':   json.dumps(list(types.keys())),
        'types_values_j':   json.dumps(list(types.values())),
        'regions_labels_j': json.dumps(list(regions.keys())),
        'regions_values_j': json.dumps(list(regions.values())),
    }
    return render(request, 'dashboard/dashboard_opener.html', context)


# ══════════════════════════════════════════════════════════════
#  ONGLET 3 — CRÉATION QR (2 sous-onglets)
# ══════════════════════════════════════════════════════════════

@login_required
def qr_creation(request):
    if not marchand_cache_ready():
        marchand_bg_fetch()
        return render(request, 'dashboard/loading.html', {
            'page_title':   'Création QR',
            'poll_url':     '/api/cache-status/?type=marchand',
            'redirect_url':  request.path,
        })

    rows = normalize_marchands(fetch_marchands())
    rows = deduplicate_first(rows)
    rows = _merge_traitements(rows)

    # Sous-onglet A : marchands validés uniquement
    valides = [r for r in rows if r['traitement'] == 'valide']

    opts_profil = _distinct_sorted(valides, 'profil_marchand')
    opts_type   = _distinct_sorted(valides, 'type_structure_marchand')
    opts_region = _distinct_sorted(valides, 'region')

    filtered, applied = _apply_filters(valides, request, {
        'profil': 'profil_marchand',
        'type':   'type_structure_marchand',
        'region': 'region',
    })

    nb_valides = len(filtered)
    nb_generes = sum(1 for r in filtered if r['statut_qr'] == 'généré')
    nb_erreurs = sum(1 for r in filtered if r['statut_qr'] == 'Aucun QR associé')
    ratio = round(nb_generes / nb_valides * 100, 1) if nb_valides else 0

    kpis = {
        'valides':     nb_valides,
        'generes':     nb_generes,
        'erreurs':     nb_erreurs,
        'ratio':       ratio,
    }

    # Graphs : QR générés par… parmi les validées filtrées
    gen = [r for r in filtered if r['statut_qr'] == 'généré']
    gen_profil = _counts_by(gen, 'profil_marchand')
    gen_type   = _counts_by(gen, 'type_structure_marchand')
    gen_region = _counts_by(gen, 'region')

    # Sous-onglet B : suivi impressions
    impressions = list(ImpressionQR.objects.all().order_by('-date'))
    total_imprimes = sum(i.nombre for i in impressions)

    impressions_rows = [{
        'id':      i.pk,
        'date':    i.date.isoformat(),
        'nombre':  i.nombre,
    } for i in impressions]

    context = {
        'kpis':      kpis,
        'cache_at':  marchand_cache_ts(),
        'rows_json': json.dumps(filtered, ensure_ascii=False, default=str),

        'filters': {
            'profil': applied.get('profil', ''),
            'type':   applied.get('type', ''),
            'region': applied.get('region', ''),
        },
        'opts_profil': opts_profil,
        'opts_type':   opts_type,
        'opts_region': opts_region,

        'gen_profil_labels_j': json.dumps(list(gen_profil.keys())),
        'gen_profil_values_j': json.dumps(list(gen_profil.values())),
        'gen_type_labels_j':   json.dumps(list(gen_type.keys())),
        'gen_type_values_j':   json.dumps(list(gen_type.values())),
        'gen_region_labels_j': json.dumps(list(gen_region.keys())),
        'gen_region_values_j': json.dumps(list(gen_region.values())),

        'total_imprimes':   total_imprimes,
        'impressions_json': json.dumps(impressions_rows, ensure_ascii=False),
    }
    return render(request, 'dashboard/qr_creation.html', context)


@login_required
@require_POST
def api_statut_qr_update(request, num_marchand):
    """
    AJAX — mise à jour de statut_qr depuis la DataTable.
    Body JSON : { statut_qr }   valeurs : '', 'généré', 'Aucun QR associé'
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'JSON invalide'}, status=400)

    val = (data.get('statut_qr') or '').strip()
    if val not in ('', 'généré', 'Aucun QR associé'):
        return JsonResponse({'error': 'Valeur invalide'}, status=400)

    obj, _ = TraitementQR.objects.get_or_create(
        num_marchand=num_marchand,
        defaults={'updated_by': request.user},
    )
    obj.statut_qr = val
    obj.updated_by = request.user
    obj.save()
    return JsonResponse({'success': True, 'statut_qr': obj.statut_qr})


@login_required
@require_POST
def api_impression_create(request):
    """AJAX — créer une entrée ImpressionQR."""
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'JSON invalide'}, status=400)

    d = _parse_iso(str(data.get('date') or ''))
    if not d:
        return JsonResponse({'error': 'Date invalide (YYYY-MM-DD)'}, status=400)
    try:
        nombre = int(data.get('nombre') or 0)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Nombre invalide'}, status=400)
    if nombre < 0:
        return JsonResponse({'error': 'Nombre négatif interdit'}, status=400)

    obj = ImpressionQR.objects.create(date=d, nombre=nombre, created_by=request.user)
    return JsonResponse({
        'success': True,
        'id':      obj.pk,
        'date':    obj.date.isoformat(),
        'nombre':  obj.nombre,
    })


@login_required
@require_POST
def api_impression_update(request, pk):
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'JSON invalide'}, status=400)

    obj = get_object_or_404(ImpressionQR, pk=pk)
    if 'date' in data:
        d = _parse_iso(str(data['date']))
        if not d:
            return JsonResponse({'error': 'Date invalide'}, status=400)
        obj.date = d
    if 'nombre' in data:
        try:
            n = int(data['nombre'])
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Nombre invalide'}, status=400)
        if n < 0:
            return JsonResponse({'error': 'Nombre négatif interdit'}, status=400)
        obj.nombre = n
    obj.save()
    return JsonResponse({
        'success': True,
        'id':      obj.pk,
        'date':    obj.date.isoformat(),
        'nombre':  obj.nombre,
    })


@login_required
@require_POST
def api_impression_delete(request, pk):
    obj = get_object_or_404(ImpressionQR, pk=pk)
    obj.delete()
    return JsonResponse({'success': True})


# ══════════════════════════════════════════════════════════════
#  CARTOGRAPHIE (onglet intact)
# ══════════════════════════════════════════════════════════════

@login_required
def carto_marchand(request):
    if not marchand_cache_ready():
        marchand_bg_fetch()
        return render(request, 'dashboard/loading.html', {
            'page_title':   'Carte Marchands',
            'poll_url':     '/api/cache-status/?type=marchand',
            'redirect_url':  request.path,
        })

    rows = normalize_marchands(fetch_marchands())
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
            'lat':          lat_f,
            'lng':          lng_f,
            'nom':          r.get('nom_structure_marchand', ''),
            'type':         r.get('type_structure_marchand', ''),
            'profil':       r.get('profil_marchand', ''),
            'region':       r.get('region', ''),
            'departement':  r.get('departement', ''),
            'adresse':      r.get('adresse', ''),
            'num_marchand': r.get('num_marchand_pull', ''),
            'equipe':       r.get('equipe', ''),
        })
    regions = Counter(p['region'] or 'Non renseigné' for p in points)
    regions_sorted = sorted(regions.items(), key=lambda x: -x[1])
    return render(request, 'dashboard/carto_marchand.html', {
        'points_json':  json.dumps(points, ensure_ascii=False),
        'nb_points':    len(points),
        'nb_total':     len(rows),
        'regions_json': json.dumps(
            [{'region': r, 'count': c} for r, c in regions_sorted],
            ensure_ascii=False,
        ),
        'nb_regions':   len(regions),
    })


# ══════════════════════════════════════════════════════════════
#  DIAGNOSTICS
# ══════════════════════════════════════════════════════════════

def serve_pull_csv(request):
    from django.conf import settings as djset
    import os

    expected = getattr(djset, 'CSV_API_TOKEN', '')
    if expected:
        if request.GET.get('token', '') != expected:
            return HttpResponse('Accès refusé : token invalide.', status=403,
                                content_type='text/plain')
    csv_path = djset.PULL_MARCHAND_CSV_PATH
    if not os.path.exists(csv_path):
        from sync.csv_sync import fetch_marchand_rows, build_csv_content, save_csv_locally
        save_csv_locally(build_csv_content(fetch_marchand_rows()))
    if not os.path.exists(csv_path):
        return HttpResponse('CSV non disponible — aucune donnée.', status=503,
                            content_type='text/plain')
    with open(csv_path, 'rb') as f:
        content = f.read()
    resp = HttpResponse(content, content_type='text/csv')
    resp['Content-Disposition'] = 'inline; filename="pull_marchand.csv"'
    resp['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp


@login_required
def cache_status(request):
    cache_type = request.GET.get('type', 'marchand')
    if cache_type == 'opener':
        ready   = opener_cache_ready()
        error   = opener_last_error()
        running = opener_fetch_running()
    else:
        ready   = marchand_cache_ready()
        error   = marchand_last_error()
        running = marchand_fetch_running()
    payload = {'ready': ready, 'running': running}
    if not ready and error:
        payload['error'] = error
    return JsonResponse(payload)


@login_required
def kobo_diagnostic(request):
    import requests as http_req
    from django.conf import settings as djset
    token = djset.KOBO_API_TOKEN
    base = djset.KOBO_BASE_URL
    uid_m = djset.KOBO_MARCHAND_ASSET_UID
    uid_o = djset.KOBO_OPENER_ASSET_UID

    result = {'steps': []}
    hdrs = {'Authorization': f"Token {token}"}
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


@login_required
def api_image_proxy(request):
    import requests as http_req
    from django.conf import settings as djset

    url = request.GET.get('url', '').strip()
    if not url:
        return HttpResponse('Paramètre url manquant.', status=400)
    kobo_base = djset.KOBO_BASE_URL.rstrip('/')
    if not url.startswith(kobo_base):
        return HttpResponse('URL non autorisée.', status=403)
    try:
        resp = http_req.get(
            url,
            headers={'Authorization': f"Token {djset.KOBO_API_TOKEN}"},
            timeout=20, stream=True,
        )
        if not resp.ok:
            return HttpResponse(f'Image non disponible (HTTP {resp.status_code}).', status=502)
        return HttpResponse(resp.content, content_type=resp.headers.get('Content-Type', 'image/jpeg'))
    except Exception as exc:
        return HttpResponse(f'Erreur proxy : {exc}', status=502)


# ══════════════════════════════════════════════════════════════
#  ADMINISTRATION UTILISATEURS
# ══════════════════════════════════════════════════════════════

@admin_required
def admin_users(request):
    q = request.GET.get('q', '').strip()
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
