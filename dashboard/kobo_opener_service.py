"""
Service KoBoToolbox — Formulaire 2 : SUIVI CREATION MARCHAND (pose QR)

Schéma réel (UID ayh8HRC2qo2u3yLnBrQBU7, vérifié 2026-04-20) : champs à plat,
alimentés par pull_marchand.csv côté Kobo. Tous les libellés viennent déjà
en clair dans les var_* ; on se contente de normaliser la casse.

Règle de comptage : plusieurs visites possibles par marchand → on garde
la DERNIÈRE (dedup par numero_marchand AVANT l'écriture en cache).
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

# ── Normalisations (casse + fautes de saisie observées) ─────────
EQUIPE_NORMALIZE = {
    'mixx': 'Mixx', 'MIXX': 'Mixx', 'Mixx': 'Mixx',
    'top image': 'Top Image', 'TOP IMAGE': 'Top Image',
    'Top image': 'Top Image', 'Top Image': 'Top Image',
}
TYPE_STRUCTURE_NORMALIZE = {
    'COMMERCE': 'COMMERCE', 'COMMEERCE': 'COMMERCE',
    'SUPER MARCHE': 'SUPER MARCHE', 'SUPERMARCHE': 'SUPER MARCHE',
    'RESTAURANT': 'RESTAURANT',
    'PHARMACIE': 'PHARMACIE',
    'AUTRE': 'AUTRE',
}
PROFIL_NORMALIZE = {
    'ALLEGE': 'ALLEGE', 'Allege': 'ALLEGE', 'allege': 'ALLEGE', 'ALLÉGÉ': 'ALLEGE',
    'CLASSIQUE': 'CLASSIQUE', 'Classique': 'CLASSIQUE', 'classique': 'CLASSIQUE',
}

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

def _fix_mojibake(text: str) -> str:
    """Répare 'ThiÃ¨s' → 'Thiès' si la chaîne a été mal décodée."""
    if not text:
        return text
    try:
        return text.encode('latin-1').decode('utf-8')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def _clean_text(s: str) -> str:
    s = _fix_mojibake(s)
    return ' '.join(s.split()).strip()


def _norm_region(s: str) -> str:
    s = _clean_text(s)
    if not s:
        return s
    t = s.title()
    fixes = {
        'St Louis':     'Saint-Louis',
        'Saint Louis':  'Saint-Louis',
        'Saint-Louis':  'Saint-Louis',
        'Saintlouis':   'Saint-Louis',
        'Thies':        'Thiès',
        'Thiès':        'Thiès',
        'Sedhiou':      'Sédhiou',
        'Sédhiou':      'Sédhiou',
        'Kedougou':     'Kédougou',
        'Kédougou':     'Kédougou',
    }
    return fixes.get(t, t)


def _norm_departement(s: str) -> str:
    s = _clean_text(s)
    if not s:
        return s
    t = s.title()
    fixes = {
        'Thies':       'Thiès',
        'Sedhiou':     'Sédhiou',
        'Kedougou':    'Kédougou',
        'Guediawaye':  'Guédiawaye',
        'Mbacke':      'Mbacké',
        'Saintlouis':  'Saint-Louis',
        'Saint Louis': 'Saint-Louis',
    }
    return fixes.get(t, t)


def _decode_gps_field(raw):
    if raw:
        parts = str(raw).split()
        if len(parts) >= 2:
            try:
                return float(parts[0]), float(parts[1])
            except (ValueError, TypeError):
                pass
    return None, None


def _photo_url(sub):
    """URL de la photo QR marchand si présente dans les _attachments."""
    fname = str(sub.get('photo') or '').rsplit('/', 1)[-1]
    if not fname:
        return ''
    for att in (sub.get('_attachments') or []):
        basename = (att.get('filename', '') or '').rsplit('/', 1)[-1]
        if basename == fname:
            return att.get('download_url', '') or ''
    return ''


def _normalize_one(sub):
    # GPS opener : champs dédiés sinon extraction depuis coordonnee_gps
    lat_op = sub.get('user_latitude')
    lng_op = sub.get('user_longitude')
    if lat_op is None or lng_op is None:
        lat_op, lng_op = _decode_gps_field(sub.get('coordonnee_gps', ''))

    # distance_m : filtrer les aberrations (GPS 0,0 ⇒ valeurs délirantes)
    try:
        d = float(sub.get('distance_m') or 0)
        dist_m = round(d, 1) if 0 < d < 100000 else ''
    except (ValueError, TypeError):
        dist_m = ''

    eq_raw = _clean_text(str(sub.get('var_equipe') or ''))
    equipe = EQUIPE_NORMALIZE.get(eq_raw, EQUIPE_NORMALIZE.get(eq_raw.lower(), eq_raw))

    type_raw = _clean_text(str(sub.get('var_type_structure') or '')).upper()
    type_struct = TYPE_STRUCTURE_NORMALIZE.get(type_raw, type_raw)

    profil_raw = _clean_text(str(sub.get('var_profil_marchand') or ''))
    profil = PROFIL_NORMALIZE.get(profil_raw, profil_raw.upper())

    date_iso = (
        _clean_text(str(sub.get('var_date_remontee_marchand') or ''))
        or (sub.get('start') or '')[:10]
        or (sub.get('_submission_time') or '')[:10]
    )

    return {
        'num_marchand_pull':       str(sub.get('numero_marchand') or '').strip(),
        'equipe':                  equipe,
        'num_opener':              str(sub.get('var_num_opener') or ''),
        'nom_structure_marchand':  _clean_text(str(sub.get('var_nom_structure') or '')),
        'type_structure_marchand': type_struct,
        'profil_marchand':         profil,
        'cni_passeport':           _clean_text(str(sub.get('var_cni_passeport') or '')),
        'region':                  _norm_region(str(sub.get('var_region') or '')),
        'departement':             _norm_departement(str(sub.get('var_departement') or '')),
        'adresse':                 _clean_text(str(sub.get('var_adresse') or '')),
        'latitude_marchand':       sub.get('var_latitude') or '',
        'longitude_marchand':      sub.get('var_longitude') or '',
        'latitude_opener':         lat_op if lat_op is not None else '',
        'longitude_opener':        lng_op if lng_op is not None else '',
        'distance_m':              dist_m,
        'date_remontee_marchand':  date_iso,
        'date_depose':             (sub.get('start') or '')[:10] or date_iso,
        'photo_qr_url':            _photo_url(sub),
        '_submission_time':        sub.get('_submission_time') or '',
        '_id':                     str(sub.get('_id') or ''),
    }


def deduplicate_last(rows: list) -> list:
    """Dernière visite par numero_marchand (par _submission_time)."""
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


def _do_fetch(limit=15000):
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

    logger.info(
        "Opener : %d soumissions brutes → %d marchands uniques (dedup par numero_marchand).",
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
