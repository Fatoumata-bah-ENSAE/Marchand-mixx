"""
Service KoBoToolbox — Formulaire 1 : FORMULAIRE DE DEMANDE CREATION MARCHAND
Champs réels confirmés par introspection API le 2026-04-09.
"""
import logging
import requests
from datetime import datetime
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger('dashboard')

# ── Clés de cache ──────────────────────────────────────────────
_CACHE_DATA = 'kobo_marchand_submissions'
_CACHE_TIME = 'kobo_marchand_cached_at'

HEADERS = lambda: {
    'Authorization': f"Token {settings.KOBO_API_TOKEN}",
    'Accept': 'application/json',
}

# ── Décodage des listes de choix ─────────────────────────────
EQUIPE_MAP = {
    '1': 'Mixx',
    '2': 'Top Image',
}
TYPE_STRUCTURE_MAP = {
    '1': 'SUPER MARCHE',
    '2': 'PHARMACIE',
    '3': 'RESTAURANT',
    '4': 'COMMERCE',
}
PROFIL_MAP = {
    '1': 'ALLEGE',
    '2': 'CLASSIQUE',
}
REGION_MAP = {
    'dakar':        'Dakar',
    'ziguinchor':   'Ziguinchor',
    'diourbel':     'Diourbel',
    'saint_louis':  'Saint-Louis',
    'tambacounda':  'Tambacounda',
    'kaolack':      'Kaolack',
    'thies':        'Thiès',
    'louga':        'Louga',
    'fatick':       'Fatick',
    'kolda':        'Kolda',
    'matam':        'Matam',
    'kaffrine':     'Kaffrine',
    'kedougou':     'Kédougou',
    'sedhiou':      'Sédhiou',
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
    """
    Extrait lat/lng depuis le champ 'coordonnee_gps' (format : 'lat lng alt acc')
    ou depuis '_geolocation' ([lat, lng]).
    """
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


_CACHE_WARMING = 'kobo_marchand_warming'  # verrou anti-doublon de fetch


def is_cache_ready():
    """Vrai si les données marchands sont disponibles dans le cache."""
    try:
        return cache.get(_CACHE_DATA) is not None
    except Exception:
        return False


def start_background_fetch():
    """
    Lance fetch_submissions() dans un thread daemon si le cache est vide
    et qu'aucun fetch n'est déjà en cours. Retourne immédiatement.
    """
    import threading
    try:
        if cache.get(_CACHE_DATA) is not None:
            return  # déjà en cache
        if cache.get(_CACHE_WARMING):
            return  # fetch déjà lancé par une autre requête
        cache.set(_CACHE_WARMING, True, timeout=300)  # verrou 5 min max
    except Exception:
        pass

    def _worker():
        try:
            fetch_submissions()
        except Exception as e:
            logger.error("Marchand : erreur fetch arrière-plan : %s", e)
        finally:
            try:
                cache.delete(_CACHE_WARMING)
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()
    logger.info("Marchand : fetch en arrière-plan démarré.")


def fetch_submissions(limit=15000):
    # ── Retourner depuis le cache si disponible ────────────────
    try:
        cached = cache.get(_CACHE_DATA)
        if cached is not None:
            logger.info("Marchand : %d soumissions depuis le cache.", len(cached))
            return cached
    except Exception as e:
        logger.warning("Marchand : cache indisponible (%s) — appel API direct.", e)

    # ── Appel API KoBoToolbox ──────────────────────────────────
    logger.info("Marchand : appel API KoBoToolbox en cours…")
    base = settings.KOBO_BASE_URL.rstrip('/')
    uid  = settings.KOBO_MARCHAND_ASSET_UID
    if not settings.KOBO_API_TOKEN:
        logger.error("Marchand : KOBO_API_TOKEN vide.")
        return []
    if not uid:
        logger.error("Marchand : KOBO_MARCHAND_ASSET_UID vide.")
        return []

    results = []
    url = f"{base}/api/v2/assets/{uid}/data/?format=json&limit=1000"
    while url:
        try:
            resp = requests.get(url, headers=HEADERS(), timeout=30)
            if resp.status_code == 401:
                logger.error("Marchand : Token invalide (HTTP 401).")
                return []
            if resp.status_code == 404:
                logger.error("Marchand : UID introuvable (HTTP 404) — %s.", uid)
                return []
            resp.raise_for_status()
            data = resp.json()
            results.extend(data.get('results', []))
            url = data.get('next')
            if len(results) >= limit:
                break
        except requests.exceptions.ConnectionError:
            logger.error("Marchand : Impossible de joindre KoBoToolbox.")
            return results
        except Exception as e:
            logger.error("Marchand : Erreur — %s", e)
            return results

    logger.info("Marchand : %d soumissions récupérées depuis KoBoToolbox.", len(results))

    # ── Mettre en cache ────────────────────────────────────────
    if results:
        try:
            timeout = getattr(settings, 'KOBO_CACHE_TIMEOUT', 1800)
            now_str = datetime.now().strftime('%d/%m/%Y à %H:%M')
            cache.set(_CACHE_DATA, results, timeout=timeout)
            cache.set(_CACHE_TIME, now_str,  timeout=timeout + 86400)
        except Exception as e:
            logger.warning("Marchand : impossible de mettre en cache : %s", e)

    return results


def get_cache_timestamp():
    """Retourne l'horodatage de la dernière mise en cache (str ou None)."""
    try:
        return cache.get(_CACHE_TIME)
    except Exception:
        return None


def invalidate_cache():
    """Supprime les données marchands du cache (appelé après chaque sync)."""
    try:
        cache.delete(_CACHE_DATA)
        cache.delete(_CACHE_TIME)
        cache.delete(_CACHE_WARMING)
        logger.info("Cache marchand invalidé.")
    except Exception as e:
        logger.warning("Cache marchand : erreur invalidation : %s", e)


def normalize(submissions):
    """Normalise les soumissions avec les vrais noms de champs."""
    rows = []
    for sub in submissions:
        lat, lng = _decode_gps(sub)

        # Région : convertir le code en label lisible
        region_raw = sub.get('filtre_regions', '') or ''
        region = REGION_MAP.get(region_raw.lower(), region_raw.title() if region_raw else '')

        # Département : même logique (le champ s'appelle 'fitre_departs' avec faute de frappe)
        dept_raw = sub.get('fitre_departs', '') or ''
        departement = dept_raw.replace('_', ' ').title() if dept_raw else ''

        row = {
            'num_marchand_pull':       str(sub.get('numero_marchand', '') or ''),
            'equipe':                  EQUIPE_MAP.get(str(sub.get('equipes', '')), str(sub.get('equipes', '') or '')),
            'num_opener':              str(sub.get('numero_opener', '') or ''),
            'nom_structure_marchand':  str(sub.get('nom_structure', '') or ''),
            'type_structure_marchand': TYPE_STRUCTURE_MAP.get(str(sub.get('type_structure', '')), str(sub.get('type_structure', '') or '')),
            'profil_marchand':         PROFIL_MAP.get(str(sub.get('profil_marchand', '')), str(sub.get('profil_marchand', '') or '')),
            'region':                  region,
            'departement':             departement,
            'adresse':                 str(sub.get('adresse', '') or ''),
            'latitude':                lat if lat is not None else '',
            'longitude':               lng if lng is not None else '',
            'cni_passeport':           str(sub.get('numero_cni', '') or ''),
            'date_remontee_marchand':  (sub.get('_submission_time', '') or '')[:10],
            '_id':                     sub.get('_id', ''),
            '_submission_time':        sub.get('_submission_time', ''),
        }
        rows.append(row)
    return rows


def compute_kpis(rows):
    if not rows:
        return _empty_kpis()

    total = len(rows)

    # GPS valides
    avec_gps = sum(
        1 for r in rows
        if r.get('latitude') not in ('', None) and r.get('longitude') not in ('', None)
    )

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

    # Par équipe
    equipes = {}
    for r in rows:
        e = r.get('equipe') or 'Non renseigné'
        equipes[e] = equipes.get(e, 0) + 1

    # Évolution mensuelle
    mois_counts = {}
    for r in rows:
        d = (r.get('date_remontee_marchand') or r.get('_submission_time') or '')[:7]
        if d and len(d) == 7:
            mois_counts[d] = mois_counts.get(d, 0) + 1
    mois_sorted = sorted(mois_counts.items())

    return {
        'total':          total,
        'avec_gps':       avec_gps,
        'sans_gps':       total - avec_gps,
        'taux_gps':       round(avec_gps / total * 100, 1) if total else 0,
        'nb_regions':     len(regions),
        'nb_equipes':     len(equipes),
        'top_regions':    top_regions[:10],
        'types':          types,
        'profils':        profils,
        'equipes':        equipes,
        'mois_labels':    [m[0] for m in mois_sorted],
        'mois_values':    [m[1] for m in mois_sorted],
        'region_labels':  [r[0] for r in top_regions[:10]],
        'region_values':  [r[1] for r in top_regions[:10]],
    }


def _empty_kpis():
    return {
        'total': 0, 'avec_gps': 0, 'sans_gps': 0, 'taux_gps': 0,
        'nb_regions': 0, 'nb_equipes': 0,
        'top_regions': [], 'types': {}, 'profils': {}, 'equipes': {},
        'mois_labels': [], 'mois_values': [],
        'region_labels': [], 'region_values': [],
    }
