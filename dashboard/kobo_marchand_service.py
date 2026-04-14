"""
Service KoBoToolbox — Formulaire 1 : FORMULAIRE DE DEMANDE CREATION MARCHAND

Architecture cache :
- Primaire  : DatabaseCache Neon PostgreSQL (persistant entre redémarrages)
- Fallback  : _mem_rows (variable module, vit tant que le process vit)
- fetch_rows() ne déclenche JAMAIS de requête API — réservé à _do_fetch()
- _do_fetch() est appelé UNIQUEMENT via start_background_fetch() (lock)
"""
import logging
import threading
import requests
from datetime import datetime
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger('dashboard')

# ── Clés de cache DB ──────────────────────────────────────────
_CACHE_ROWS = 'kobo_marchand_rows'
_CACHE_TIME = 'kobo_marchand_cached_at'

# ── État en mémoire (fallback si DB cache indisponible) ───────
_mem_rows: list | None = None          # données en mémoire
_mem_time: str  | None = None
_fetch_lock  = threading.Lock()        # un seul fetch à la fois
_fetch_event = threading.Event()       # signale que les données sont prêtes

HEADERS = lambda: {
    'Authorization': f"Token {settings.KOBO_API_TOKEN}",
    'Accept': 'application/json',
}

# ── Tables de correspondance ──────────────────────────────────
TYPE_STRUCTURE_MAP = {
    '1': 'SUPER MARCHE', '2': 'PHARMACIE',
    '3': 'RESTAURANT',   '4': 'COMMERCE',
}
PROFIL_MAP    = {'1': 'ALLEGE', '2': 'CLASSIQUE'}
PIECES_MAP    = {'1': 'NINEA seul', '2': 'RCCM seul', '3': 'NINEA + RCCM'}
REGION_MAP    = {
    'dakar': 'Dakar', 'ziguinchor': 'Ziguinchor', 'diourbel': 'Diourbel',
    'saint_louis': 'Saint-Louis', 'tambacounda': 'Tambacounda',
    'kaolack': 'Kaolack', 'thies': 'Thiès', 'louga': 'Louga',
    'fatick': 'Fatick', 'kolda': 'Kolda', 'matam': 'Matam',
    'kaffrine': 'Kaffrine', 'kedougou': 'Kédougou', 'sedhiou': 'Sédhiou',
}

# Champs images nommés du formulaire (ordre d'affichage)
IMAGE_FIELDS = {
    'pieces_jointes_1': 'Contrat',
    'pieces_jointes_2': 'Recto CNI',
    'pieces_jointes_3': 'Verso CNI',
    'pieces_jointes_4': 'NINEA',
    'pieces_jointes_5': 'RCCM',
    'pieces_jointes_6': "Justificatif d'adresse",
    'photo':            'Photo établissement',
}

# Labels pour export Excel (clés = noms de champs normalisés)
LABELS = {
    'num_marchand_pull':       'N° Marchand (Tél)',
    'num_agent':               'N° Agent',
    'agent_id':                'ID Agent',
    'agent_nom_prenom':        'Agent (Nom & Prénom)',
    'equipe':                  'Équipe',
    'team':                    'Team',
    'nom_structure_marchand':  'Nom structure',
    'type_structure_marchand': 'Type structure',
    'profil_marchand':         'Profil',
    'nom_prenom_cni':          'Nom/Prénom (CNI)',
    'cni_passeport':           'CNI / Passeport',
    'pieces_dispos':           'Pièces disponibles',
    'ninea':                   'NINEA',
    'rccm':                    'RCCM',
    'numero_gerant':           'Contact gérant',
    'email_gerant':            'Email gérant',
    'region':                  'Région',
    'departement':             'Département',
    'adresse':                 'Adresse',
    'latitude':                'Latitude',
    'longitude':               'Longitude',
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


def _build_att_index(sub):
    """Construit un index { basename_fichier → attachment_dict } depuis _attachments."""
    idx = {}
    for att in (sub.get('_attachments') or []):
        fname = att.get('filename', '') or ''
        basename = fname.rsplit('/', 1)[-1]   # keep only the file part
        if basename:
            idx[basename] = att
    return idx


def _extract_named_images(sub):
    """
    Extrait les images nommées du formulaire (pieces_jointes_1..6, photo).
    Chaque entrée contient : field, label, filename, download_url, id.
    L'index _attachments est utilisé pour retrouver l'URL de téléchargement.
    """
    att_idx = _build_att_index(sub)
    images  = []
    for field, label in IMAGE_FIELDS.items():
        raw = (sub.get(field) or '').strip()
        if not raw:
            continue
        basename = raw.rsplit('/', 1)[-1]
        att      = att_idx.get(basename, {})
        images.append({
            'field':        field,
            'label':        label,
            'filename':     basename,
            'download_url': att.get('download_url', ''),
            'id':           att.get('id'),
        })
    return images


def _get_ninea(sub):
    """Retourne le NINEA quelle que soit la variante de champ remplie."""
    return str(
        sub.get('ninea_classique') or
        sub.get('ninea_allege') or
        sub.get('ninea_rccm_classique_1') or
        ''
    )


def _get_rccm(sub):
    """Retourne le RCCM quelle que soit la variante de champ remplie."""
    return str(
        sub.get('rccm_classique') or
        sub.get('rccm_allege') or
        sub.get('ninea_rccm_classique_2') or
        ''
    )


def _normalize_one(sub):
    lat, lng   = _decode_gps(sub)
    region_raw = (sub.get('filtre_regions') or '').lower()
    dept_raw   = sub.get('fitre_departs') or ''
    profil_raw = str(sub.get('profil_marchand') or '')
    pieces_raw = str(sub.get('pieces_dispos') or '')

    # ── Infos agent (pulldata calculées par KoboToolbox) ─────────
    # numero_marchand = téléphone du marchand (9 chiffres 71/76/77/78…)
    # utilisé comme identifiant unique de la demande
    return {
        # Identifiant demande
        'num_marchand_pull':       str(sub.get('numero_marchand') or ''),

        # Agent collecteur
        'num_agent':               str(sub.get('numero_agent') or ''),
        'agent_id':                str(sub.get('agent_id_synthetique') or ''),
        'agent_nom_prenom':        str(sub.get('agent_nom_prenom') or ''),
        'equipe':                  str(sub.get('agent_equipe') or ''),
        'team':                    str(sub.get('agent_team') or ''),

        # Structure marchande
        'nom_structure_marchand':  str(sub.get('nom_structure') or ''),
        'type_structure_marchand': TYPE_STRUCTURE_MAP.get(str(sub.get('type_structure') or ''),
                                                          str(sub.get('type_structure') or '')),
        'profil_marchand':         PROFIL_MAP.get(profil_raw, profil_raw),

        # Identité
        'nom_prenom_cni':          str(sub.get('nom_prenom_cni') or ''),
        'cni_passeport':           str(sub.get('numero_cni') or ''),
        'pieces_dispos':           PIECES_MAP.get(pieces_raw, pieces_raw),
        'ninea':                   _get_ninea(sub),
        'rccm':                    _get_rccm(sub),

        # Contact
        'numero_gerant':           str(sub.get('numero_gerant') or ''),
        'email_gerant':            str(sub.get('email_gerant') or ''),

        # Localisation
        'region':                  REGION_MAP.get(region_raw, region_raw.title()),
        'departement':             dept_raw.replace('_', ' ').title(),
        'adresse':                 str(sub.get('adresse') or ''),
        'latitude':                lat if lat is not None else '',
        'longitude':               lng if lng is not None else '',

        # Méta
        'date_remontee_marchand':  (sub.get('_submission_time') or '')[:10],
        '_submission_time':        sub.get('_submission_time') or '',
        '_id':                     str(sub.get('_id') or ''),

        # Pièces jointes images (nommées + labellisées)
        'images':                  _extract_named_images(sub),
    }


# ── API publique ──────────────────────────────────────────────

def is_cache_ready() -> bool:
    """Vrai si des données sont disponibles (mémoire OU base de cache)."""
    global _mem_rows
    if _mem_rows is not None:
        return True
    try:
        data = cache.get(_CACHE_ROWS)
        if data is not None:
            _mem_rows = data          # copie locale pour éviter le prochain appel DB
            _fetch_event.set()
            return True
    except Exception:
        pass
    return False


def fetch_rows() -> list:
    """
    Retourne les rows depuis la mémoire ou le cache DB.
    NE DÉCLENCHE JAMAIS de fetch API — utiliser start_background_fetch().
    """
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
    """Lance _do_fetch() dans un thread daemon si cache vide et pas déjà en cours."""
    if is_cache_ready():
        return
    if not _fetch_lock.acquire(blocking=False):
        logger.info("Marchand : fetch déjà en cours.")
        return

    def _worker():
        try:
            _do_fetch()
        except Exception as e:
            logger.error("Marchand BG fetch : %s", e)
        finally:
            _fetch_lock.release()

    threading.Thread(target=_worker, daemon=True, name='marchand-fetch').start()
    logger.info("Marchand : thread fetch démarré.")


def _do_fetch(limit=15000):
    """Fetch KoboToolbox page par page, normalise, stocke en mémoire ET en cache DB."""
    global _mem_rows, _mem_time

    base = settings.KOBO_BASE_URL.rstrip('/')
    uid  = settings.KOBO_MARCHAND_ASSET_UID
    if not settings.KOBO_API_TOKEN or not uid:
        logger.error("Marchand : token ou UID manquant.")
        return

    rows = []
    url  = f"{base}/api/v2/assets/{uid}/data/?format=json&limit=500"
    page = 0

    while url:
        try:
            resp    = requests.get(url, headers=HEADERS(), timeout=30)
            if resp.status_code in (401, 404):
                logger.error("Marchand : HTTP %s.", resp.status_code)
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
            logger.error("Marchand : connexion impossible.")
            return
        except Exception as e:
            logger.error("Marchand : erreur page %d : %s", page, e)
            return

    if not rows:
        logger.warning("Marchand : aucune donnée reçue.")
        return

    logger.info("Marchand : %d rows normalisées.", len(rows))
    now_str = datetime.now().strftime('%d/%m/%Y à %H:%M')

    # 1. Mémoire (toujours disponible, instantané)
    _mem_rows = rows
    _mem_time = now_str
    _fetch_event.set()
    logger.info("Marchand : données disponibles en mémoire.")

    # 2. Cache DB (optionnel — persistant entre redémarrages)
    _try_store_cache(rows, now_str)


def _try_store_cache(rows, now_str):
    """Stocke en cache DB avec createcachetable automatique si nécessaire."""
    timeout = getattr(settings, 'KOBO_CACHE_TIMEOUT', 14400)
    for attempt in range(2):
        try:
            cache.set(_CACHE_ROWS, rows,    timeout=timeout)
            cache.set(_CACHE_TIME, now_str, timeout=timeout + 86400)
            logger.info("Marchand : %d rows en cache DB.", len(rows))
            return
        except Exception as e:
            if attempt == 0:
                logger.warning("Marchand : cache DB raté (%s) — createcachetable…", e)
                try:
                    from django.core.management import call_command
                    call_command('createcachetable', verbosity=0)
                except Exception:
                    pass
            else:
                logger.warning("Marchand : cache DB indisponible, mémoire seule utilisée.")


# Alias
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
    logger.info("Cache marchand invalidé.")


def compute_kpis(rows):
    if not rows:
        return _empty_kpis()
    total    = len(rows)
    avec_gps = sum(1 for r in rows if r.get('latitude') not in ('', None))
    regions  = {}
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
        'total': total, 'avec_gps': avec_gps, 'sans_gps': total - avec_gps,
        'taux_gps': round(avec_gps / total * 100, 1) if total else 0,
        'nb_regions': len(regions), 'nb_equipes': len(equipes),
        'top_regions': top_regions[:10], 'types': types, 'profils': profils, 'equipes': equipes,
        'mois_labels': [m[0] for m in mois_sorted], 'mois_values': [m[1] for m in mois_sorted],
        'region_labels': [r[0] for r in top_regions[:10]], 'region_values': [r[1] for r in top_regions[:10]],
    }


def _empty_kpis():
    return {
        'total': 0, 'avec_gps': 0, 'sans_gps': 0, 'taux_gps': 0,
        'nb_regions': 0, 'nb_equipes': 0, 'top_regions': [],
        'types': {}, 'profils': {}, 'equipes': {},
        'mois_labels': [], 'mois_values': [], 'region_labels': [], 'region_values': [],
    }
