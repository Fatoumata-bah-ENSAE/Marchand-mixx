"""
Service KoBoToolbox — Formulaire 2 : SUIVI CREATION MARCHAND

Même architecture que kobo_marchand_service :
- _mem_rows fallback mémoire garantit qu'il n'y a jamais deux fetches simultanés
- fetch_rows() ne déclenche JAMAIS de fetch API
"""
import logging
import threading
import requests
from datetime import datetime
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger('dashboard')

_CACHE_ROWS = 'kobo_opener_rows'
_CACHE_TIME = 'kobo_opener_cached_at'

_mem_rows: list | None = None
_mem_time: str  | None = None
_fetch_lock  = threading.Lock()
_fetch_event = threading.Event()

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
    'duree_visite_min':        'Durée (min)',
    'date_suivi':              'Date suivi',
}


def _fix_mojibake(text: str) -> str:
    """
    Répare les caractères corrompus causés par une lecture Latin-1 d'un fichier UTF-8.
    Ex : 'ThiÃ¨s' → 'Thiès',  'gÃ©nÃ©rale' → 'générale'
    Si le texte est déjà correct ou irrécupérable, le retourne tel quel.
    """
    if not text:
        return text
    try:
        return text.encode('latin-1').decode('utf-8')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def _decode_gps_field(raw):
    if raw:
        parts = str(raw).split()
        if len(parts) >= 2:
            try:
                return float(parts[0]), float(parts[1])
            except (ValueError, TypeError):
                pass
    return None, None


def _normalize_one(sub):
    lat_op = sub.get('user_latitude')
    lng_op = sub.get('user_longitude')
    if lat_op is None or lng_op is None:
        lat_op, lng_op = _decode_gps_field(sub.get('coordonnee_gps', ''))
    duree_min = None
    try:
        t_start = (sub.get('start') or '')[:19]
        t_end   = (sub.get('end')   or '')[:19]
        if t_start and t_end:
            ds = datetime.fromisoformat(t_start)
            de = datetime.fromisoformat(t_end)
            duree_min = round((de - ds).total_seconds() / 60, 1)
    except Exception:
        pass
    return {
        'num_marchand_pull':       str(sub.get('numero_marchand') or ''),
        'nom_structure_marchand':  _fix_mojibake(str(sub.get('var_nom_structure') or '')),
        'type_structure_marchand': _fix_mojibake(str(sub.get('var_type_structure') or '')),
        'profil_marchand':         _fix_mojibake(str(sub.get('var_profil_marchand') or '')),
        'region':                  _fix_mojibake(str(sub.get('var_region') or '')),
        'departement':             _fix_mojibake(str(sub.get('var_departement') or '')),
        'adresse':                 _fix_mojibake(str(sub.get('var_adresse') or '')),
        'cni_passeport':           _fix_mojibake(str(sub.get('var_cni_passeport') or '')),
        'latitude_marchand':       sub.get('var_latitude') or '',
        'longitude_marchand':      sub.get('var_longitude') or '',
        'latitude_opener':         lat_op if lat_op is not None else '',
        'longitude_opener':        lng_op if lng_op is not None else '',
        'distance_m':              sub.get('distance_m') or '',
        'duree_visite_min':        duree_min if duree_min is not None else '',
        'date_suivi':              (sub.get('start') or '')[:10],
        '_submission_time':        sub.get('_submission_time') or '',
    }


def is_cache_ready() -> bool:
    global _mem_rows
    if _mem_rows is not None:
        return True
    try:
        data = cache.get(_CACHE_ROWS)
        if data is not None:
            _mem_rows = data
            _fetch_event.set()
            return True
    except Exception:
        pass
    return False


def fetch_rows() -> list:
    """Retourne les rows depuis mémoire ou cache DB. Ne fait jamais de fetch API."""
    global _mem_rows
    if _mem_rows is not None:
        return _mem_rows
    try:
        data = cache.get(_CACHE_ROWS)
        if data is not None:
            _mem_rows = data
            _fetch_event.set()
            return data
    except Exception:
        pass
    return []


def start_background_fetch():
    if is_cache_ready():
        return
    if not _fetch_lock.acquire(blocking=False):
        logger.info("Opener : fetch déjà en cours.")
        return

    def _worker():
        try:
            _do_fetch()
        except Exception as e:
            logger.error("Opener BG fetch : %s", e)
        finally:
            _fetch_lock.release()

    threading.Thread(target=_worker, daemon=True, name='opener-fetch').start()
    logger.info("Opener : thread fetch démarré.")


def _do_fetch(limit=15000):
    global _mem_rows, _mem_time

    base = settings.KOBO_BASE_URL.rstrip('/')
    uid  = settings.KOBO_OPENER_ASSET_UID
    if not settings.KOBO_API_TOKEN or not uid:
        logger.error("Opener : token ou UID manquant.")
        return

    rows = []
    url  = f"{base}/api/v2/assets/{uid}/data/?format=json&limit=500"
    page = 0

    while url:
        try:
            resp    = requests.get(url, headers=HEADERS(), timeout=30)
            if resp.status_code in (401, 404):
                logger.error("Opener : HTTP %s.", resp.status_code)
                return
            resp.raise_for_status()
            data    = resp.json()
            results = data.get('results', [])
            rows.extend(_normalize_one(s) for s in results)
            del results
            resp.close()
            url   = data.get('next')
            page += 1
            if len(rows) >= limit:
                break
        except requests.exceptions.ConnectionError:
            logger.error("Opener : connexion impossible.")
            return
        except Exception as e:
            logger.error("Opener : erreur page %d : %s", page, e)
            return

    if not rows:
        logger.warning("Opener : aucune donnée reçue.")
        return

    logger.info("Opener : %d rows normalisées.", len(rows))
    now_str = datetime.now().strftime('%d/%m/%Y à %H:%M')

    # Mémoire en premier (toujours disponible)
    _mem_rows = rows
    _mem_time = now_str
    _fetch_event.set()
    logger.info("Opener : données disponibles en mémoire.")

    # Cache DB (optionnel)
    _try_store_cache(rows, now_str)


def _try_store_cache(rows, now_str):
    timeout = getattr(settings, 'KOBO_CACHE_TIMEOUT', 14400)
    for attempt in range(2):
        try:
            cache.set(_CACHE_ROWS, rows,    timeout=timeout)
            cache.set(_CACHE_TIME, now_str, timeout=timeout + 86400)
            logger.info("Opener : %d rows en cache DB.", len(rows))
            return
        except Exception as e:
            if attempt == 0:
                logger.warning("Opener : cache DB raté (%s) — createcachetable…", e)
                try:
                    from django.core.management import call_command
                    call_command('createcachetable', verbosity=0)
                except Exception:
                    pass
            else:
                logger.warning("Opener : cache DB indisponible, mémoire seule.")


def fetch_submissions():
    return fetch_rows()


def normalize(submissions):
    if not submissions:
        return []
    if isinstance(submissions[0], dict) and 'num_marchand_pull' in submissions[0]:
        return submissions
    return [_normalize_one(s) for s in submissions]


def get_cache_timestamp():
    if _mem_time:
        return _mem_time
    try:
        return cache.get(_CACHE_TIME)
    except Exception:
        return None


def invalidate_cache():
    global _mem_rows, _mem_time
    _mem_rows = None
    _mem_time = None
    _fetch_event.clear()
    try:
        cache.delete(_CACHE_ROWS)
        cache.delete(_CACHE_TIME)
    except Exception:
        pass
    logger.info("Cache opener invalidé.")


def compute_kpis(rows):
    if not rows:
        return _empty_kpis()
    total             = len(rows)
    marchands_uniques = len(set(r['num_marchand_pull'] for r in rows if r['num_marchand_pull']))
    avec_gps          = sum(1 for r in rows if r.get('latitude_opener') not in ('', None))
    distances = []
    for r in rows:
        try:
            d = float(r.get('distance_m') or 0)
            if 0 < d < 100000:
                distances.append(d)
        except (ValueError, TypeError):
            pass
    dist_moy  = round(sum(distances) / len(distances), 1) if distances else 0
    durees    = [r['duree_visite_min'] for r in rows if r.get('duree_visite_min') not in ('', None)]
    duree_moy = round(sum(durees) / len(durees), 1) if durees else 0
    regions   = {}
    for r in rows:
        reg = r.get('region') or 'Non renseigné'
        regions[reg] = regions.get(reg, 0) + 1
    top_regions = sorted(regions.items(), key=lambda x: x[1], reverse=True)
    types = {}
    for r in rows:
        t = r.get('type_structure_marchand') or 'Non renseigné'
        types[t] = types.get(t, 0) + 1
    profils = {}
    for r in rows:
        p = r.get('profil_marchand') or 'Non renseigné'
        profils[p] = profils.get(p, 0) + 1
    mois_counts = {}
    for r in rows:
        d = (r.get('date_suivi') or r.get('_submission_time') or '')[:7]
        if d and len(d) == 7:
            mois_counts[d] = mois_counts.get(d, 0) + 1
    mois_sorted = sorted(mois_counts.items())
    visites_par_marchand = {}
    for r in rows:
        m   = r.get('num_marchand_pull') or 'Inconnu'
        nom = r.get('nom_structure_marchand') or m
        key = f"{nom} ({m})"
        visites_par_marchand[key] = visites_par_marchand.get(key, 0) + 1
    top_marchands = sorted(visites_par_marchand.items(), key=lambda x: x[1], reverse=True)[:8]
    return {
        'total': total, 'marchands_uniques': marchands_uniques, 'avec_gps': avec_gps,
        'taux_gps': round(avec_gps / total * 100, 1) if total else 0,
        'dist_moy': dist_moy, 'duree_moy': duree_moy, 'nb_regions': len(regions),
        'top_regions': top_regions[:10], 'types': types, 'profils': profils,
        'top_marchands': top_marchands,
        'mois_labels': [m[0] for m in mois_sorted], 'mois_values': [m[1] for m in mois_sorted],
        'region_labels': [r[0] for r in top_regions[:10]], 'region_values': [r[1] for r in top_regions[:10]],
    }


def _empty_kpis():
    return {
        'total': 0, 'marchands_uniques': 0, 'avec_gps': 0, 'taux_gps': 0,
        'dist_moy': 0, 'duree_moy': 0, 'nb_regions': 0, 'top_regions': [],
        'types': {}, 'profils': {}, 'top_marchands': [],
        'mois_labels': [], 'mois_values': [], 'region_labels': [], 'region_values': [],
    }
