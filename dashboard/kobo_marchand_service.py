"""
Service KoBoToolbox — Formulaire 1 : FORMULAIRE DE DEMANDE CREATION MARCHAND

Stratégie mémoire (free tier 512 MB) :
- Normalisation en streaming : on libère chaque page brute avant la suivante
  → jamais deux copies complètes simultanément en RAM
- Verrou threading.Event natif : indépendant du cache (survit si la table
  de cache n'existe pas encore au premier démarrage)
- Cache sur rows normalisées seulement (~15 champs vs ~50 bruts)
"""
import logging
import threading
import requests
from datetime import datetime
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger('dashboard')

# ── Clés de cache ──────────────────────────────────────────────
_CACHE_ROWS = 'kobo_marchand_rows'
_CACHE_TIME = 'kobo_marchand_cached_at'

# ── Verrou natif (pas de dépendance au cache) ─────────────────
_fetch_lock  = threading.Lock()
_fetch_event = threading.Event()   # set() quand les données sont prêtes

HEADERS = lambda: {
    'Authorization': f"Token {settings.KOBO_API_TOKEN}",
    'Accept': 'application/json',
}

# ── Décodage des choix ────────────────────────────────────────
EQUIPE_MAP = {'1': 'Mixx', '2': 'Top Image'}
TYPE_STRUCTURE_MAP = {
    '1': 'SUPER MARCHE', '2': 'PHARMACIE',
    '3': 'RESTAURANT',   '4': 'COMMERCE',
}
PROFIL_MAP = {'1': 'ALLEGE', '2': 'CLASSIQUE'}
REGION_MAP = {
    'dakar': 'Dakar', 'ziguinchor': 'Ziguinchor', 'diourbel': 'Diourbel',
    'saint_louis': 'Saint-Louis', 'tambacounda': 'Tambacounda',
    'kaolack': 'Kaolack', 'thies': 'Thiès', 'louga': 'Louga',
    'fatick': 'Fatick', 'kolda': 'Kolda', 'matam': 'Matam',
    'kaffrine': 'Kaffrine', 'kedougou': 'Kédougou', 'sedhiou': 'Sédhiou',
}

LABELS = {
    'num_marchand_pull':       'N° Marchand',
    'equipe':                  'Équipe',
    'num_opener':              'N° Opener',
    'nom_structure_marchand':  'Nom structure',
    'type_structure_marchand': 'Type structure',
    'profil_marchand':         'Profil',
    'region':                  'Région',
    'departement':             'Département',
    'adresse':                 'Adresse',
    'latitude':                'Latitude',
    'longitude':               'Longitude',
    'cni_passeport':           'CNI / Passeport',
    'date_remontee_marchand':  'Date remontée',
}


def _decode_gps(sub):
    raw = sub.get('coordonnee_gps', '')
    if raw:
        parts = str(raw).split()
        if len(parts) >= 2:
            try:
                return float(parts[0]), float(parts[1])
            except (ValueError, TypeError):
                pass
    geo = sub.get('_geolocation')
    if geo and len(geo) == 2:
        try:
            return float(geo[0]), float(geo[1])
        except (TypeError, ValueError):
            pass
    return None, None


def _normalize_one(sub):
    """Normalise UNE soumission brute → dict compact (15 champs)."""
    lat, lng   = _decode_gps(sub)
    region_raw = (sub.get('filtre_regions') or '').lower()
    dept_raw   = sub.get('fitre_departs') or ''
    return {
        'num_marchand_pull':       str(sub.get('numero_marchand') or ''),
        'equipe':                  EQUIPE_MAP.get(str(sub.get('equipes') or ''), str(sub.get('equipes') or '')),
        'num_opener':              str(sub.get('numero_opener') or ''),
        'nom_structure_marchand':  str(sub.get('nom_structure') or ''),
        'type_structure_marchand': TYPE_STRUCTURE_MAP.get(str(sub.get('type_structure') or ''), str(sub.get('type_structure') or '')),
        'profil_marchand':         PROFIL_MAP.get(str(sub.get('profil_marchand') or ''), str(sub.get('profil_marchand') or '')),
        'region':                  REGION_MAP.get(region_raw, region_raw.title()),
        'departement':             dept_raw.replace('_', ' ').title(),
        'adresse':                 str(sub.get('adresse') or ''),
        'latitude':                lat if lat is not None else '',
        'longitude':               lng if lng is not None else '',
        'cni_passeport':           str(sub.get('numero_cni') or ''),
        'date_remontee_marchand':  (sub.get('_submission_time') or '')[:10],
        '_submission_time':        sub.get('_submission_time') or '',
    }


# ── API publique ──────────────────────────────────────────────

def is_cache_ready():
    """Vrai si les rows sont disponibles (cache DB ou event Python)."""
    if _fetch_event.is_set():
        return True
    try:
        if cache.get(_CACHE_ROWS) is not None:
            _fetch_event.set()
            return True
    except Exception:
        pass
    return False


def start_background_fetch():
    """
    Lance _do_fetch() dans un thread daemon si pas déjà en cours.
    Retourne immédiatement — jamais bloquant.
    """
    if is_cache_ready():
        return
    if not _fetch_lock.acquire(blocking=False):
        logger.info("Marchand : fetch déjà en cours, skip.")
        return

    def _worker():
        try:
            _do_fetch()
        except Exception as e:
            logger.error("Marchand BG fetch : %s", e)
        finally:
            _fetch_lock.release()

    threading.Thread(target=_worker, daemon=True, name='marchand-fetch').start()
    logger.info("Marchand : thread de fetch démarré.")


def _do_fetch(limit=15000):
    """
    Récupère les données KoboToolbox PAGE PAR PAGE et normalise
    à la volée — les données brutes de chaque page sont libérées
    avant de passer à la suivante → pic RAM divisé par 2.
    """
    base = settings.KOBO_BASE_URL.rstrip('/')
    uid  = settings.KOBO_MARCHAND_ASSET_UID
    if not settings.KOBO_API_TOKEN or not uid:
        logger.error("Marchand : KOBO_API_TOKEN ou UID manquant.")
        return

    rows = []
    url  = f"{base}/api/v2/assets/{uid}/data/?format=json&limit=500"
    page = 0

    while url:
        try:
            resp = requests.get(url, headers=HEADERS(), timeout=30)
            if resp.status_code in (401, 404):
                logger.error("Marchand : HTTP %s — arrêt.", resp.status_code)
                return
            resp.raise_for_status()
            data    = resp.json()
            results = data.get('results', [])

            # Normalise et ajoute — libère la page brute immédiatement
            rows.extend(_normalize_one(s) for s in results)
            del results      # libère la mémoire de la page brute
            resp.close()

            url   = data.get('next')
            page += 1
            logger.debug("Marchand : page %d — %d rows total", page, len(rows))

            if len(rows) >= limit:
                break

        except requests.exceptions.ConnectionError:
            logger.error("Marchand : connexion KoboToolbox impossible.")
            return
        except Exception as e:
            logger.error("Marchand : erreur page %d : %s", page, e)
            return

    if not rows:
        logger.warning("Marchand : aucune donnée reçue.")
        return

    logger.info("Marchand : %d rows normalisées.", len(rows))

    # Mise en cache — si la table n'existe pas encore, on la crée d'abord
    try:
        timeout = getattr(settings, 'KOBO_CACHE_TIMEOUT', 14400)
        now_str = datetime.now().strftime('%d/%m/%Y à %H:%M')
        cache.set(_CACHE_ROWS, rows,    timeout=timeout)
        cache.set(_CACHE_TIME, now_str, timeout=timeout + 86400)
        logger.info("Marchand : cache mis à jour (%d rows).", len(rows))
    except Exception as e:
        logger.warning("Marchand : 1er essai cache échoué (%s) — création table…", e)
        try:
            from django.core.management import call_command
            call_command('createcachetable', verbosity=0)
            timeout = getattr(settings, 'KOBO_CACHE_TIMEOUT', 14400)
            cache.set(_CACHE_ROWS, rows, timeout=timeout)
            cache.set(_CACHE_TIME, datetime.now().strftime('%d/%m/%Y à %H:%M'),
                      timeout=timeout + 86400)
            logger.info("Marchand : cache OK après création table (%d rows).", len(rows))
        except Exception as e2:
            logger.error("Marchand : impossible de cacher même après createcachetable : %s", e2)

    _fetch_event.set()


def fetch_rows(limit=15000):
    """Point d'entrée principal pour les views."""
    # 1. Essai cache DB
    try:
        cached = cache.get(_CACHE_ROWS)
        if cached is not None:
            _fetch_event.set()
            logger.info("Marchand : %d rows depuis le cache.", len(cached))
            return cached
    except Exception as e:
        logger.warning("Marchand : cache indisponible (%s).", e)

    # 2. Fetch synchrone (appelé depuis le thread background)
    _do_fetch(limit)

    try:
        rows = cache.get(_CACHE_ROWS) or []
    except Exception:
        rows = []
    return rows


# Alias pour compatibilité
def fetch_submissions(limit=15000):
    return fetch_rows(limit)


def normalize(submissions):
    if not submissions:
        return []
    if isinstance(submissions[0], dict) and 'num_marchand_pull' in submissions[0]:
        return submissions   # déjà normalisé
    return [_normalize_one(s) for s in submissions]


def get_cache_timestamp():
    try:
        return cache.get(_CACHE_TIME)
    except Exception:
        return None


def invalidate_cache():
    try:
        cache.delete(_CACHE_ROWS)
        cache.delete(_CACHE_TIME)
        _fetch_event.clear()
        logger.info("Cache marchand invalidé.")
    except Exception as e:
        logger.warning("Cache marchand invalidation : %s", e)


# ── KPIs ──────────────────────────────────────────────────────

def compute_kpis(rows):
    if not rows:
        return _empty_kpis()

    total    = len(rows)
    avec_gps = sum(1 for r in rows if r.get('latitude') not in ('', None))

    regions = {}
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

    equipes = {}
    for r in rows:
        e = r.get('equipe') or 'Non renseigné'
        equipes[e] = equipes.get(e, 0) + 1

    mois_counts = {}
    for r in rows:
        d = (r.get('date_remontee_marchand') or r.get('_submission_time') or '')[:7]
        if d and len(d) == 7:
            mois_counts[d] = mois_counts.get(d, 0) + 1
    mois_sorted = sorted(mois_counts.items())

    return {
        'total':         total,
        'avec_gps':      avec_gps,
        'sans_gps':      total - avec_gps,
        'taux_gps':      round(avec_gps / total * 100, 1) if total else 0,
        'nb_regions':    len(regions),
        'nb_equipes':    len(equipes),
        'top_regions':   top_regions[:10],
        'types':         types,
        'profils':       profils,
        'equipes':       equipes,
        'mois_labels':   [m[0] for m in mois_sorted],
        'mois_values':   [m[1] for m in mois_sorted],
        'region_labels': [r[0] for r in top_regions[:10]],
        'region_values': [r[1] for r in top_regions[:10]],
    }


def _empty_kpis():
    return {
        'total': 0, 'avec_gps': 0, 'sans_gps': 0, 'taux_gps': 0,
        'nb_regions': 0, 'nb_equipes': 0,
        'top_regions': [], 'types': {}, 'profils': {}, 'equipes': {},
        'mois_labels': [], 'mois_values': [],
        'region_labels': [], 'region_values': [],
    }
