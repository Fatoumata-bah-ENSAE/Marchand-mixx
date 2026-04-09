"""
Service KoBoToolbox — Formulaire 2 : SUIVI CREATION MARCHAND
Champs réels confirmés par introspection API le 2026-04-09.

Ce formulaire permet aux openers de vérifier la création d'un marchand
sur le terrain. Les champs var_* proviennent du pulldata() depuis pull_marchand.csv.
"""
import logging
import requests
from datetime import datetime
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger('dashboard')

# ── Clés de cache ──────────────────────────────────────────────
_CACHE_DATA    = 'kobo_opener_submissions'
_CACHE_TIME    = 'kobo_opener_cached_at'
_CACHE_WARMING = 'kobo_opener_warming'

HEADERS = lambda: {
    'Authorization': f"Token {settings.KOBO_API_TOKEN}",
    'Accept': 'application/json',
}

LABELS = {
    'num_marchand_pull':       'N° Marchand',
    'nom_structure_marchand':  'Nom structure',
    'type_structure_marchand': 'Type structure',
    'profil_marchand':         'Profil',
    'region':                  'Région',
    'departement':             'Département',
    'adresse':                 'Adresse',
    'cni_passeport':           'CNI / Passeport',
    'latitude_marchand':       'Lat. Marchand',
    'longitude_marchand':      'Long. Marchand',
    'latitude_opener':         'Lat. Opener',
    'longitude_opener':        'Long. Opener',
    'distance_m':              'Distance (m)',
    'date_suivi':              'Date suivi',
}


def _decode_gps_field(raw):
    """Parse 'lat lng alt acc' → (lat, lng)."""
    if raw:
        parts = str(raw).split()
        if len(parts) >= 2:
            try:
                return float(parts[0]), float(parts[1])
            except (ValueError, TypeError):
                pass
    return None, None


def is_cache_ready():
    """Vrai si les données openers sont disponibles dans le cache."""
    try:
        return cache.get(_CACHE_DATA) is not None
    except Exception:
        return False


def start_background_fetch():
    """Lance fetch_submissions() en arrière-plan si cache vide et pas en cours."""
    import threading
    try:
        if cache.get(_CACHE_DATA) is not None:
            return
        if cache.get(_CACHE_WARMING):
            return
        cache.set(_CACHE_WARMING, True, timeout=300)
    except Exception:
        pass

    def _worker():
        try:
            fetch_submissions()
        except Exception as e:
            logger.error("Opener : erreur fetch arrière-plan : %s", e)
        finally:
            try:
                cache.delete(_CACHE_WARMING)
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()
    logger.info("Opener : fetch en arrière-plan démarré.")


def fetch_submissions(limit=15000):
    # ── Retourner depuis le cache si disponible ────────────────
    try:
        cached = cache.get(_CACHE_DATA)
        if cached is not None:
            logger.info("Opener : %d soumissions depuis le cache.", len(cached))
            return cached
    except Exception as e:
        logger.warning("Opener : cache indisponible (%s) — appel API direct.", e)

    # ── Appel API KoBoToolbox ──────────────────────────────────
    logger.info("Opener : appel API KoBoToolbox en cours…")
    base = settings.KOBO_BASE_URL.rstrip('/')
    uid  = settings.KOBO_OPENER_ASSET_UID
    if not settings.KOBO_API_TOKEN:
        logger.error("Opener : KOBO_API_TOKEN vide.")
        return []
    if not uid:
        logger.error("Opener : KOBO_OPENER_ASSET_UID vide.")
        return []

    results = []
    url = f"{base}/api/v2/assets/{uid}/data/?format=json&limit=1000"
    while url:
        try:
            resp = requests.get(url, headers=HEADERS(), timeout=30)
            if resp.status_code == 401:
                logger.error("Opener : Token invalide (HTTP 401).")
                return []
            if resp.status_code == 404:
                logger.error("Opener : UID introuvable (HTTP 404) — %s.", uid)
                return []
            resp.raise_for_status()
            data = resp.json()
            results.extend(data.get('results', []))
            url = data.get('next')
            if len(results) >= limit:
                break
        except requests.exceptions.ConnectionError:
            logger.error("Opener : Impossible de joindre KoBoToolbox.")
            return results
        except Exception as e:
            logger.error("Opener : Erreur — %s", e)
            return results

    logger.info("Opener : %d soumissions récupérées depuis KoBoToolbox.", len(results))

    # ── Mettre en cache ────────────────────────────────────────
    if results:
        try:
            timeout = getattr(settings, 'KOBO_CACHE_TIMEOUT', 1800)
            now_str = datetime.now().strftime('%d/%m/%Y à %H:%M')
            cache.set(_CACHE_DATA, results, timeout=timeout)
            cache.set(_CACHE_TIME, now_str,  timeout=timeout + 86400)
        except Exception as e:
            logger.warning("Opener : impossible de mettre en cache : %s", e)

    return results


def get_cache_timestamp():
    """Retourne l'horodatage de la dernière mise en cache (str ou None)."""
    try:
        return cache.get(_CACHE_TIME)
    except Exception:
        return None


def invalidate_cache():
    """Supprime les données openers du cache (appelé après chaque sync)."""
    try:
        cache.delete(_CACHE_DATA)
        cache.delete(_CACHE_TIME)
        cache.delete(_CACHE_WARMING)
        logger.info("Cache opener invalidé.")
    except Exception as e:
        logger.warning("Cache opener : erreur invalidation : %s", e)


def normalize(submissions):
    rows = []
    for sub in submissions:
        # GPS opener (position terrain)
        lat_op = sub.get('user_latitude')
        lng_op = sub.get('user_longitude')
        if lat_op is None or lng_op is None:
            lat_op, lng_op = _decode_gps_field(sub.get('coordonnee_gps', ''))

        # Durée de visite (end - start) en minutes
        duree_min = None
        try:
            from datetime import datetime
            fmt = '%Y-%m-%dT%H:%M:%S.%f'
            t_start = sub.get('start', '')[:19]
            t_end   = sub.get('end', '')[:19]
            if t_start and t_end:
                ds = datetime.fromisoformat(t_start)
                de = datetime.fromisoformat(t_end)
                duree_min = round((de - ds).total_seconds() / 60, 1)
        except Exception:
            pass

        row = {
            # Données marchand (issues du pulldata)
            'num_marchand_pull':       str(sub.get('numero_marchand', '') or ''),
            'nom_structure_marchand':  str(sub.get('var_nom_structure', '') or ''),
            'type_structure_marchand': str(sub.get('var_type_structure', '') or ''),
            'profil_marchand':         str(sub.get('var_profil_marchand', '') or ''),
            'region':                  str(sub.get('var_region', '') or ''),
            'departement':             str(sub.get('var_departement', '') or ''),
            'adresse':                 str(sub.get('var_adresse', '') or ''),
            'cni_passeport':           str(sub.get('var_cni_passeport', '') or ''),
            # GPS marchand (enregistré dans pull_marchand.csv)
            'latitude_marchand':       sub.get('var_latitude', '') or '',
            'longitude_marchand':      sub.get('var_longitude', '') or '',
            # GPS opener (position lors du suivi terrain)
            'latitude_opener':         lat_op if lat_op is not None else '',
            'longitude_opener':        lng_op if lng_op is not None else '',
            # Distance opener ↔ marchand
            'distance_m':              sub.get('distance_m', '') or '',
            # Dates
            'date_suivi':              (sub.get('start', '') or '')[:10],
            'duree_visite_min':        duree_min if duree_min is not None else '',
            '_id':                     sub.get('_id', ''),
            '_submission_time':        sub.get('_submission_time', ''),
        }
        rows.append(row)
    return rows


def compute_kpis(rows):
    if not rows:
        return _empty_kpis()

    total = len(rows)

    # Marchands uniques visités
    marchands_uniques = len(set(r['num_marchand_pull'] for r in rows if r['num_marchand_pull']))

    # Visites avec GPS valide
    avec_gps = sum(
        1 for r in rows
        if r.get('latitude_opener') not in ('', None)
    )

    # Distance moyenne opener ↔ marchand
    distances = []
    for r in rows:
        try:
            d = float(r.get('distance_m') or 0)
            if 0 < d < 100000:
                distances.append(d)
        except (ValueError, TypeError):
            pass
    dist_moy = round(sum(distances) / len(distances), 1) if distances else 0

    # Durée moyenne de visite
    durees = [r['duree_visite_min'] for r in rows if r.get('duree_visite_min') not in ('', None)]
    duree_moy = round(sum(durees) / len(durees), 1) if durees else 0

    # Par région
    regions = {}
    for r in rows:
        reg = r.get('region') or 'Non renseigné'
        regions[reg] = regions.get(reg, 0) + 1
    top_regions = sorted(regions.items(), key=lambda x: x[1], reverse=True)

    # Par type de structure
    types = {}
    for r in rows:
        t = r.get('type_structure_marchand') or 'Non renseigné'
        types[t] = types.get(t, 0) + 1

    # Par profil
    profils = {}
    for r in rows:
        p = r.get('profil_marchand') or 'Non renseigné'
        profils[p] = profils.get(p, 0) + 1

    # Évolution mensuelle
    mois_counts = {}
    for r in rows:
        d = (r.get('date_suivi') or r.get('_submission_time') or '')[:7]
        if d and len(d) == 7:
            mois_counts[d] = mois_counts.get(d, 0) + 1
    mois_sorted = sorted(mois_counts.items())

    # Top marchands les plus visités
    visites_par_marchand = {}
    for r in rows:
        m = r.get('num_marchand_pull') or 'Inconnu'
        nom = r.get('nom_structure_marchand') or m
        key = f"{nom} ({m})"
        visites_par_marchand[key] = visites_par_marchand.get(key, 0) + 1
    top_marchands = sorted(visites_par_marchand.items(), key=lambda x: x[1], reverse=True)[:8]

    return {
        'total':             total,
        'marchands_uniques': marchands_uniques,
        'avec_gps':          avec_gps,
        'taux_gps':          round(avec_gps / total * 100, 1) if total else 0,
        'dist_moy':          dist_moy,
        'duree_moy':         duree_moy,
        'nb_regions':        len(regions),
        'top_regions':       top_regions[:10],
        'types':             types,
        'profils':           profils,
        'top_marchands':     top_marchands,
        'mois_labels':       [m[0] for m in mois_sorted],
        'mois_values':       [m[1] for m in mois_sorted],
        'region_labels':     [r[0] for r in top_regions[:10]],
        'region_values':     [r[1] for r in top_regions[:10]],
    }


def _empty_kpis():
    return {
        'total': 0, 'marchands_uniques': 0, 'avec_gps': 0,
        'taux_gps': 0, 'dist_moy': 0, 'duree_moy': 0, 'nb_regions': 0,
        'top_regions': [], 'types': {}, 'profils': {}, 'top_marchands': [],
        'mois_labels': [], 'mois_values': [],
        'region_labels': [], 'region_values': [],
    }
