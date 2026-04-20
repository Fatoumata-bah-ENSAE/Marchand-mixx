"""
Service KoBoToolbox — Formulaire 2 : SUIVI MARCHAND (pose QR / activité opener)

Le formulaire réel a pour schéma (vérifié 2026-04-20) :
    numero_opener
    section_marchand/numero_marchand, profil_marchand, type_structure
    section_clients/numero_clients, montant, application_paiements

Le formulaire ne contient PAS : équipe, région, adresse, nom structure, CNI,
photo, coordonnées. On enrichit donc chaque ligne via un LOOKUP sur le cache
Marchand (kobo_marchand_service) par numéro de marchand.

Règle de comptage : on garde la DERNIÈRE transaction par numero_marchand
(dedup avant cache) → un marchand = une ligne "Pose QR".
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
_mem_time: str | None = None
_last_error: str | None = None
_fetch_lock = threading.Lock()
_fetch_event = threading.Event()

HEADERS = lambda: {
    'Authorization': f"Token {settings.KOBO_API_TOKEN}",
    'Accept': 'application/json',
}

# ── Codes Kobo → libellés (identiques au formulaire Marchand) ───
TYPE_STRUCTURE_MAP = {
    '1': 'SUPER MARCHE', '2': 'PHARMACIE',
    '3': 'RESTAURANT',   '4': 'COMMERCE',
    '5': 'AUTRE',
}
PROFIL_MAP = {'1': 'ALLEGE', '2': 'CLASSIQUE'}

LABELS = {
    'date_remontee_marchand': 'Date',
    'num_marchand_pull':      'Numéro marchand',
    'equipe':                 'Équipe',
    'num_opener':             'Numéro opener',
    'nom_structure_marchand': 'Nom structure',
    'type_structure_marchand': 'Type structure',
    'profil_marchand':        'Profil',
    'cni_passeport':          'CNI / Passeport',
    'region':                 'Région',
    'departement':            'Département',
    'adresse':                'Adresse',
    'date_depose':            'Date pose QR',
    'distance_m':             'Distance (m)',
    'photo_qr_url':           'Photo QR marchand',
}


# ── Helpers ──────────────────────────────────────────────────────

def _pick(sub, *keys):
    """Première valeur non vide parmi les clés (flat ou group-prefixed)."""
    for k in keys:
        v = sub.get(k)
        if v not in (None, ''):
            return v
    return ''


def _normalize_one(sub):
    """
    Extrait les champs réellement présents dans le formulaire Opener.
    Les champs structurels (équipe, région, adresse…) sont laissés vides
    ici ; ils sont ajoutés au merge via _enrich_from_marchand().
    """
    num = str(_pick(sub, 'section_marchand/numero_marchand', 'numero_marchand') or '').strip()
    num_opener = str(_pick(sub, 'numero_opener') or '').strip()
    profil_raw = str(_pick(sub, 'section_marchand/profil_marchand', 'profil_marchand') or '')
    type_raw = str(_pick(sub, 'section_marchand/type_structure', 'type_structure') or '')

    submitted = str(sub.get('_submission_time') or '')
    start_raw = str(sub.get('start') or '')[:10]
    date_iso = submitted[:10] or start_raw

    return {
        'num_marchand_pull':       num,
        'num_opener':              num_opener,
        'profil_marchand':         PROFIL_MAP.get(profil_raw, profil_raw),
        'type_structure_marchand': TYPE_STRUCTURE_MAP.get(type_raw, type_raw),

        # Champs enrichis plus bas via lookup Marchand :
        'equipe':                  '',
        'nom_structure_marchand':  '',
        'cni_passeport':           '',
        'region':                  '',
        'departement':             '',
        'adresse':                 '',
        'photo_qr_url':            '',
        'distance_m':              '',

        'date_remontee_marchand':  date_iso,
        'date_depose':             start_raw or date_iso,
        '_submission_time':        submitted,
        '_id':                     str(sub.get('_id') or ''),
    }


def _enrich_from_marchand(rows: list) -> list:
    """
    Joint chaque ligne Opener à sa fiche Marchand correspondante
    (via num_marchand_pull) pour ajouter équipe, région, département,
    adresse, nom structure, CNI, photo établissement.
    """
    try:
        from . import kobo_marchand_service as km
        marchand_rows = km.fetch_rows() or []
    except Exception as e:
        logger.warning("Opener : lookup marchand indisponible (%s)", e)
        return rows

    if not marchand_rows:
        logger.warning("Opener : cache marchand vide, pas d'enrichissement.")
        return rows

    # Index : numéro marchand → dernière fiche connue (par _submission_time)
    idx: dict = {}
    for m in marchand_rows:
        n = (m.get('num_marchand_pull') or '').strip()
        if not n:
            continue
        prev = idx.get(n)
        if prev is None or (m.get('_submission_time') or '') > (prev.get('_submission_time') or ''):
            idx[n] = m

    enriched = 0
    for r in rows:
        m = idx.get(r['num_marchand_pull'])
        if not m:
            continue
        enriched += 1
        r['equipe']                  = m.get('equipe') or ''
        r['nom_structure_marchand']  = m.get('nom_structure_marchand') or ''
        r['cni_passeport']           = m.get('cni_passeport') or ''
        r['region']                  = m.get('region') or ''
        r['departement']             = m.get('departement') or ''
        r['adresse']                 = m.get('adresse') or ''
        r['photo_qr_url']            = m.get('photo_etablissement_url') or ''
        # Si profil/type sont vides dans Opener, hériter de Marchand
        if not r.get('profil_marchand'):
            r['profil_marchand'] = m.get('profil_marchand') or ''
        if not r.get('type_structure_marchand'):
            r['type_structure_marchand'] = m.get('type_structure_marchand') or ''

    logger.info("Opener : %d / %d lignes enrichies via cache Marchand.", enriched, len(rows))
    return rows


def deduplicate_last(rows: list) -> list:
    """Garde la dernière visite par num_marchand_pull (par _submission_time)."""
    latest: dict = {}
    for r in rows:
        num = (r.get('num_marchand_pull') or '').strip()
        if not num:
            continue
        prev = latest.get(num)
        if prev is None or (r.get('_submission_time') or '') > (prev.get('_submission_time') or ''):
            latest[num] = r
    return list(latest.values())


# ── Cache ────────────────────────────────────────────────────────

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


def _do_fetch(limit=30000):
    global _mem_rows, _mem_time, _last_error
    _last_error = None

    base = settings.KOBO_BASE_URL.rstrip('/')
    uid = settings.KOBO_OPENER_ASSET_UID
    if not settings.KOBO_API_TOKEN or not uid:
        _last_error = "Token ou UID KoboToolbox manquant dans .env"
        logger.error("Opener : %s", _last_error)
        _fetch_event.set()
        return []

    rows = []
    url = f"{base}/api/v2/assets/{uid}/data/?format=json&limit=500"
    page = 0

    while url:
        try:
            resp = requests.get(url, headers=HEADERS(), timeout=30)
            if resp.status_code in (401, 404):
                _last_error = (
                    f"Kobo a répondu HTTP {resp.status_code} "
                    f"(vérifier KOBO_API_TOKEN et KOBO_OPENER_ASSET_UID)"
                )
                logger.error("Opener : %s", _last_error)
                _fetch_event.set()
                return []
            resp.raise_for_status()
            data = resp.json()
            results = data.get('results', [])
            rows.extend(_normalize_one(s) for s in results)
            del results
            resp.close()
            url = data.get('next')
            page += 1
            if len(rows) >= limit:
                break
        except requests.exceptions.ConnectionError:
            _last_error = "Connexion à KoboToolbox impossible"
            logger.error("Opener : %s", _last_error)
            _fetch_event.set()
            return []
        except Exception as e:
            _last_error = f"Erreur page {page} : {e}"
            logger.error("Opener : %s", _last_error)
            _fetch_event.set()
            return []

    if not rows:
        _last_error = "Aucune donnée reçue de Kobo"
        logger.warning("Opener : %s", _last_error)
        _fetch_event.set()
        return []

    raw_count = len(rows)
    rows = deduplicate_last(rows)
    rows = _enrich_from_marchand(rows)

    logger.info(
        "Opener : %d transactions brutes → %d marchands uniques (dedup + enrichissement).",
        raw_count, len(rows),
    )
    now_str = datetime.now().strftime('%d/%m/%Y à %H:%M')

    _mem_rows = rows
    _mem_time = now_str
    _fetch_event.set()
    _try_store_cache(rows, now_str)
    return rows


def _try_store_cache(rows, now_str):
    timeout = getattr(settings, 'KOBO_CACHE_TIMEOUT', 14400)
    for attempt in range(2):
        try:
            cache.set(_CACHE_ROWS, rows, timeout=timeout)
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


def get_last_error() -> str | None:
    return _last_error


def is_fetch_running() -> bool:
    return _fetch_lock.locked()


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
