import io
import json
import logging
from collections import Counter
from datetime import date, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import User
from django.core.cache import cache
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .forms import UserCreateForm, UserEditForm
from .models import ImpressionQR
from . import sql_service

logger = logging.getLogger('dashboard')

# ── Helpers auth ─────────────────────────────────────────────────

def admin_required(view_func):
    decorated = user_passes_test(
        lambda u: u.is_active and u.is_staff,
        login_url='login',
    )(view_func)
    return login_required(decorated)


def _can_edit(user):
    try:
        return user.profile.can_edit
    except Exception:
        return False


def custom_logout(request):
    logout(request)
    return redirect('login')


# ── Helpers données ───────────────────────────────────────────────

def _apply_filters(rows, request, fields):
    """
    Filtre rows selon les parametres GET.
    fields : { 'nom_get': 'cle_dans_row' }
    """
    filtered = rows
    applied  = {}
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


def _counts_by(rows, key):
    c = Counter()
    for r in rows:
        v = (r.get(key) or '').strip() or 'Non renseigné'
        c[v] += 1
    return dict(sorted(c.items(), key=lambda x: -x[1]))


def _count_date(rows, key, target_iso):
    return sum(1 for r in rows if (r.get(key) or '')[:10] == target_iso)


def _parse_iso(d):
    try:
        return date.fromisoformat(d)
    except Exception:
        return None


def _last_sync():
    """Retourne la date de derniere sync (cache 5 min)."""
    val = cache.get('last_sync_at')
    if val:
        return val
    val = sql_service.get_last_sync_date()
    if val:
        cache.set('last_sync_at', val, 300)
    return val


# ══════════════════════════════════════════════════════════════
#  ONGLET 1 — DASHBOARD MARCHANDS
# ══════════════════════════════════════════════════════════════

@login_required
def dashboard_marchand(request):
    try:
        rows = sql_service.get_marchands()
    except Exception as exc:
        logger.error("Erreur lecture marchand_complet : %s", exc)
        rows = []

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

    dates_iso = [r.get('date_remontee_marchand') or '' for r in filtered]
    dates_iso = [d[:10] for d in dates_iso if d and len(d) >= 10]
    if dates_iso:
        d_min = min(dates_iso)
        try:
            duree_jours = (today - date.fromisoformat(d_min)).days + 1
        except ValueError:
            duree_jours = 0
    else:
        duree_jours = 0

    nb_total      = len(filtered)
    nb_valides    = sum(1 for r in filtered if r.get('traitement') == 'valide')
    nb_rejetes    = sum(1 for r in filtered if r.get('traitement') == 'rejete')
    nb_non_traites = nb_total - nb_valides - nb_rejetes

    kpis = {
        'duree_jours':  duree_jours,
        'total':        nb_total,
        'nb_j0':        _count_date(filtered, 'date_remontee_marchand', j0),
        'nb_j1':        _count_date(filtered, 'date_remontee_marchand', j1),
        'nb_j7':        _count_date(filtered, 'date_remontee_marchand', j7),
        'valides':      nb_valides,
        'rejetes':      nb_rejetes,
        'non_traites':  nb_non_traites,
    }

    profils = _counts_by(filtered, 'profil_marchand')
    types   = _counts_by(filtered, 'type_structure_marchand')
    equipes = _counts_by(filtered, 'equipe')
    regions = _counts_by(filtered, 'region')

    profil_set     = sorted(profils.keys())
    profil_valides = [
        sum(1 for r in filtered
            if (r.get('profil_marchand') or 'Non renseigné') == p
            and r.get('traitement') == 'valide')
        for p in profil_set
    ]
    profil_rejetes = [
        sum(1 for r in filtered
            if (r.get('profil_marchand') or 'Non renseigné') == p
            and r.get('traitement') == 'rejete')
        for p in profil_set
    ]

    context = {
        'kpis':        kpis,
        'nb_rows':     nb_total,
        'cache_at':    _last_sync(),
        'can_edit':    _can_edit(request.user),
        'rows_json':   json.dumps(filtered, ensure_ascii=False, default=str),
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
        'profils_labels_j': json.dumps(list(profils.keys())),
        'profils_values_j': json.dumps(list(profils.values())),
        'types_labels_j':   json.dumps(list(types.keys())),
        'types_values_j':   json.dumps(list(types.values())),
        'equipes_labels_j': json.dumps(list(equipes.keys())),
        'equipes_values_j': json.dumps(list(equipes.values())),
        'regions_labels_j': json.dumps(list(regions.keys())),
        'regions_values_j': json.dumps(list(regions.values())),
        'profil_set_j':     json.dumps(profil_set),
        'profil_valides_j': json.dumps(profil_valides),
        'profil_rejetes_j': json.dumps(profil_rejetes),
    }
    return render(request, 'dashboard/dashboard_marchand.html', context)


@login_required
@require_POST
def api_traitement_update(request, num_marchand):
    """AJAX — mise a jour traitement / raison_rejet depuis la DataTable."""
    if not _can_edit(request.user) and not request.user.is_staff:
        return JsonResponse({'error': 'Permission refusee'}, status=403)
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'JSON invalide'}, status=400)

    traitement   = data.get('traitement')
    raison_rejet = data.get('raison_rejet', '')

    if traitement is not None:
        if traitement not in ('en_attente', 'valide', 'rejete'):
            return JsonResponse({'error': 'Valeur traitement invalide'}, status=400)
        if traitement != 'rejete':
            raison_rejet = ''
        sql_service.update_traitement(
            num_marchand, traitement, raison_rejet, request.user.username
        )
    elif 'raison_rejet' in data:
        # Mise a jour raison seule sans changer traitement
        # On relit le traitement courant pour ne pas l'ecraser
        sql_service.update_traitement(
            num_marchand, None, str(data['raison_rejet']), request.user.username
        )

    return JsonResponse({'success': True, 'traitement': traitement, 'raison_rejet': raison_rejet})


# ══════════════════════════════════════════════════════════════
#  ONGLET 2 — SUIVI OPENER (pose QR)
# ══════════════════════════════════════════════════════════════

@login_required
def dashboard_opener(request):
    try:
        rows = sql_service.get_openers()
    except Exception as exc:
        logger.error("Erreur lecture kobo_pose_qr : %s", exc)
        rows = []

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
    dates_iso = [d[:10] for d in dates_iso if d and len(d) >= 10]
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
        'cache_at':  _last_sync(),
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
#  ONGLET 3 — CREATION QR (2 sous-onglets)
# ══════════════════════════════════════════════════════════════

@login_required
def qr_creation(request):
    try:
        rows = sql_service.get_marchands()
    except Exception as exc:
        logger.error("Erreur lecture marchands pour QR : %s", exc)
        rows = []

    valides = [r for r in rows if r.get('traitement') == 'valide']

    opts_profil = _distinct_sorted(valides, 'profil_marchand')
    opts_type   = _distinct_sorted(valides, 'type_structure_marchand')
    opts_region = _distinct_sorted(valides, 'region')

    filtered, applied = _apply_filters(valides, request, {
        'profil': 'profil_marchand',
        'type':   'type_structure_marchand',
        'region': 'region',
    })

    nb_valides = len(filtered)
    nb_generes = sum(1 for r in filtered if r.get('statut_qr') == 'généré')
    nb_erreurs = sum(1 for r in filtered if r.get('statut_qr') == 'Aucun QR associé')
    ratio      = round(nb_generes / nb_valides * 100, 1) if nb_valides else 0

    kpis = {
        'valides': nb_valides,
        'generes': nb_generes,
        'erreurs': nb_erreurs,
        'ratio':   ratio,
    }

    gen        = [r for r in filtered if r.get('statut_qr') == 'généré']
    gen_profil = _counts_by(gen, 'profil_marchand')
    gen_type   = _counts_by(gen, 'type_structure_marchand')
    gen_region = _counts_by(gen, 'region')

    # Sous-onglet B : impressions
    impressions = list(ImpressionQR.objects.all().order_by('-date_impression'))
    total_imprimes = sum(i.nombre_qr for i in impressions)
    impressions_rows = [
        {'id': i.pk, 'date': i.date_impression.isoformat(), 'nombre': i.nombre_qr}
        for i in impressions
    ]

    context = {
        'kpis':      kpis,
        'cache_at':  _last_sync(),
        'can_edit':  _can_edit(request.user),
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
    """AJAX — mise a jour statut_qr depuis la DataTable."""
    if not _can_edit(request.user) and not request.user.is_staff:
        return JsonResponse({'error': 'Permission refusee'}, status=403)
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'JSON invalide'}, status=400)

    val = (data.get('statut_qr') or '').strip()
    if val not in ('', 'généré', 'Aucun QR associé'):
        return JsonResponse({'error': 'Valeur invalide'}, status=400)

    sql_service.update_statut_qr(num_marchand, val or None, request.user.username)
    return JsonResponse({'success': True, 'statut_qr': val})


@login_required
@require_POST
def api_impression_create(request):
    """AJAX — creer une entree ImpressionQR."""
    if not _can_edit(request.user) and not request.user.is_staff:
        return JsonResponse({'error': 'Permission refusee'}, status=403)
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
        return JsonResponse({'error': 'Nombre negatif interdit'}, status=400)

    obj = ImpressionQR.objects.create(
        date_impression=d,
        nombre_qr=nombre,
        cree_par=request.user.username,
    )
    return JsonResponse({
        'success': True,
        'id':     obj.pk,
        'date':   obj.date_impression.isoformat(),
        'nombre': obj.nombre_qr,
    })


@login_required
@require_POST
def api_impression_update(request, pk):
    """AJAX — modifier une entree ImpressionQR."""
    if not _can_edit(request.user) and not request.user.is_staff:
        return JsonResponse({'error': 'Permission refusee'}, status=403)
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'JSON invalide'}, status=400)

    obj = get_object_or_404(ImpressionQR, pk=pk)
    if 'date' in data:
        d = _parse_iso(str(data['date']))
        if not d:
            return JsonResponse({'error': 'Date invalide'}, status=400)
        obj.date_impression = d
    if 'nombre' in data:
        try:
            n = int(data['nombre'])
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Nombre invalide'}, status=400)
        if n < 0:
            return JsonResponse({'error': 'Nombre negatif interdit'}, status=400)
        obj.nombre_qr = n
    obj.save()
    return JsonResponse({
        'success': True,
        'id':     obj.pk,
        'date':   obj.date_impression.isoformat(),
        'nombre': obj.nombre_qr,
    })


@login_required
@require_POST
def api_impression_delete(request, pk):
    """AJAX — supprimer une entree ImpressionQR."""
    if not _can_edit(request.user) and not request.user.is_staff:
        return JsonResponse({'error': 'Permission refusee'}, status=403)
    obj = get_object_or_404(ImpressionQR, pk=pk)
    obj.delete()
    return JsonResponse({'success': True})


# ══════════════════════════════════════════════════════════════
#  TELECHARGEMENT PDF (dossier marchand complet)
# ══════════════════════════════════════════════════════════════

@login_required
def download_pdf_marchand(request, num_marchand):
    """
    Genere un PDF en fusionnant tous les documents Kobo d'un marchand.
    Chaque image est convertie en page PDF via img2pdf, puis mergee avec pypdf.
    """
    import requests as http_req

    info = sql_service.get_marchand_doc_urls(num_marchand)
    if not info or not info['urls']:
        return HttpResponse('Aucun document disponible pour ce marchand.', status=404)

    kobo_base = getattr(settings, 'KOBO_BASE_URL', '').rstrip('/')
    token     = getattr(settings, 'KOBO_API_TOKEN', '')
    headers   = {'Authorization': f'Token {token}'}

    try:
        from pypdf import PdfWriter, PdfReader
        import img2pdf
    except ImportError:
        return HttpResponse('Librairies PDF non installees (pypdf, img2pdf).', status=500)

    writer = PdfWriter()

    for url in info['urls']:
        if not url:
            continue
        try:
            resp = http_req.get(url, headers=headers, timeout=30)
            if not resp.ok:
                logger.warning("Doc non accessible (%d) : %s", resp.status_code, url)
                continue
            content_type = resp.headers.get('Content-Type', '')
            data = resp.content

            if 'pdf' in content_type.lower():
                reader = PdfReader(io.BytesIO(data))
                for page in reader.pages:
                    writer.add_page(page)
            else:
                # Image → conversion en PDF via img2pdf
                try:
                    pdf_bytes = img2pdf.convert(data)
                    reader = PdfReader(io.BytesIO(pdf_bytes))
                    for page in reader.pages:
                        writer.add_page(page)
                except Exception as img_exc:
                    logger.warning("Conversion image echouee pour %s : %s", url, img_exc)
        except Exception as exc:
            logger.warning("Erreur telechargement %s : %s", url, exc)
            continue

    if len(writer.pages) == 0:
        return HttpResponse('Impossible de recuperer les documents.', status=502)

    buf = io.BytesIO()
    writer.write(buf)
    buf.seek(0)

    nom_fichier = f"dossier_{num_marchand}.pdf".replace(' ', '_')
    resp = HttpResponse(buf.read(), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="{nom_fichier}"'
    return resp


# ══════════════════════════════════════════════════════════════
#  ENDPOINT SIGNAL SYNC (appele par local_sync.py apres sync)
# ══════════════════════════════════════════════════════════════

@csrf_exempt
@require_POST
def api_sync_complete(request):
    """
    Endpoint appele par local_sync.py apres chaque synchronisation.
    Verifie le token SYNC_SECRET, invalide le cache last_sync_at.
    """
    expected = getattr(settings, 'SYNC_SECRET', '')
    if expected:
        token = request.headers.get('X-Sync-Token', '')
        if token != expected:
            return JsonResponse({'error': 'Token invalide'}, status=403)

    try:
        payload = json.loads(request.body or '{}')
    except (json.JSONDecodeError, ValueError):
        payload = {}

    # Invalider le cache pour forcer une relecture de la date de sync
    cache.delete('last_sync_at')

    sync_date = payload.get('sync_date', '')
    logger.info(
        "Sync complete recue — date: %s, inseres: %s, upserts: %s",
        sync_date,
        payload.get('marchand_inseres', '?'),
        payload.get('pose_qr_upserts', '?'),
    )
    return JsonResponse({'status': 'ok', 'sync_date': sync_date})


# ══════════════════════════════════════════════════════════════
#  CARTOGRAPHIE
# ══════════════════════════════════════════════════════════════

@login_required
def carto_marchand(request):
    try:
        rows = sql_service.get_marchands()
    except Exception as exc:
        logger.error("Erreur lecture marchands pour carto : %s", exc)
        rows = []

    points = []
    for r in rows:
        lat = r.get('latitude')
        lng = r.get('longitude')
        if not lat or not lng:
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
        'cache_at':     _last_sync(),
    })


# ══════════════════════════════════════════════════════════════
#  PROXY IMAGE KOBOTOOLBOX
# ══════════════════════════════════════════════════════════════

@login_required
def api_image_proxy(request):
    import requests as http_req

    url = request.GET.get('url', '').strip()
    if not url:
        return HttpResponse('Parametre url manquant.', status=400)
    kobo_base = getattr(settings, 'KOBO_BASE_URL', '').rstrip('/')
    if not url.startswith(kobo_base):
        return HttpResponse('URL non autorisee.', status=403)
    try:
        resp = http_req.get(
            url,
            headers={'Authorization': f"Token {settings.KOBO_API_TOKEN}"},
            timeout=20, stream=True,
        )
        if not resp.ok:
            return HttpResponse(f'Image non disponible (HTTP {resp.status_code}).', status=502)
        return HttpResponse(
            resp.content,
            content_type=resp.headers.get('Content-Type', 'image/jpeg'),
        )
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
