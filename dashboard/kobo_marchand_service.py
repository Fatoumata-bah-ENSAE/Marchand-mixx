"""
Service KoBoToolbox — Formulaire 1 : Enregistrement Marchands
Récupère et agrège les données du formulaire Marchands.

NOTE : Si les noms de champs dans votre formulaire KoboToolbox diffèrent,
ajustez le dictionnaire FIELD ci-dessous (ajoutez vos variantes de noms).
"""
import logging
import requests
from django.conf import settings

logger = logging.getLogger('dashboard')

HEADERS = lambda: {
    'Authorization': f"Token {settings.KOBO_API_TOKEN}",
    'Accept': 'application/json',
}

# Mapping : clé simple → variantes de noms KoBoToolbox (groupe/champ ou champ seul)
FIELD = {
    'num_marchand_pull':       ['grp_info/num_marchand_pull',       'num_marchand_pull'],
    'equipe':                  ['grp_info/equipe',                   'equipe'],
    'num_opener':              ['grp_info/num_opener',               'num_opener'],
    'nom_structure_marchand':  ['grp_info/nom_structure_marchand',   'nom_structure_marchand'],
    'type_structure_marchand': ['grp_info/type_structure_marchand',  'type_structure_marchand'],
    'profil_marchand':         ['grp_info/profil_marchand',          'profil_marchand'],
    'region':                  ['grp_localisation/region',           'region'],
    'departement':             ['grp_localisation/departement',      'departement'],
    'adresse':                 ['grp_localisation/adresse',          'adresse'],
    'cni_passeport':           ['grp_identification/cni_passeport',  'cni_passeport'],
    'date_remontee_marchand':  ['grp_info/date_remontee_marchand',   'date_remontee_marchand'],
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


def _get(key, row):
    for k in FIELD.get(key, [key]):
        if k in row:
            val = row[k]
            return val if val is not None else ''
    return ''


def fetch_submissions(limit=10000):
    base = settings.KOBO_BASE_URL.rstrip('/')
    uid  = settings.KOBO_MARCHAND_ASSET_UID
    url  = f"{base}/api/v2/assets/{uid}/data/?format=json&limit={limit}"

    if not settings.KOBO_API_TOKEN:
        logger.error("Marchand : KOBO_API_TOKEN vide.")
        return []
    if not uid:
        logger.error("Marchand : KOBO_MARCHAND_ASSET_UID vide.")
        return []
    try:
        resp = requests.get(url, headers=HEADERS(), timeout=30)
        if resp.status_code == 401:
            logger.error("Marchand : Token invalide (HTTP 401).")
            return []
        if resp.status_code == 404:
            logger.error("Marchand : Formulaire introuvable (HTTP 404) — UID=%s.", uid)
            return []
        resp.raise_for_status()
        results = resp.json().get('results', [])
        logger.info("Marchand : %d soumissions récupérées.", len(results))
        return results
    except requests.exceptions.ConnectionError:
        logger.error("Marchand : Impossible de joindre KoBoToolbox.")
        return []
    except Exception as e:
        logger.error("Marchand : Erreur inattendue — %s", e)
        return []


def normalize(submissions):
    """Normalise les soumissions en liste de dicts plats."""
    rows = []
    for sub in submissions:
        row = {key: _get(key, sub) for key in FIELD}
        # GPS : priorité aux champs explicites, sinon _geolocation
        lat = _get('latitude', sub) if 'latitude' in FIELD else ''
        lng = _get('longitude', sub) if 'longitude' in FIELD else ''
        if not lat or not lng:
            geo = sub.get('_geolocation')
            if geo and len(geo) == 2:
                try:
                    lat, lng = float(geo[0]), float(geo[1])
                except (TypeError, ValueError):
                    lat, lng = '', ''
        row['latitude']  = lat
        row['longitude'] = lng
        row['_id']       = sub.get('_id', '')
        row['_submission_time'] = sub.get('_submission_time', '')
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
        reg = (r.get('region') or 'Non renseigné').strip()
        regions[reg] = regions.get(reg, 0) + 1
    top_regions = sorted(regions.items(), key=lambda x: x[1], reverse=True)

    # Par type de structure
    types = {}
    for r in rows:
        t = (r.get('type_structure_marchand') or 'Non renseigné').strip()
        types[t] = types.get(t, 0) + 1

    # Par profil
    profils = {}
    for r in rows:
        p = (r.get('profil_marchand') or 'Non renseigné').strip()
        profils[p] = profils.get(p, 0) + 1

    # Par équipe
    equipes = {}
    for r in rows:
        e = (r.get('equipe') or 'Non renseigné').strip()
        equipes[e] = equipes.get(e, 0) + 1

    # Évolution mensuelle (par date_remontee_marchand ou _submission_time)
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
