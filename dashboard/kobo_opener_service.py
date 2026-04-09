"""
Service KoBoToolbox — Formulaire 2 : Suivi Opener
Récupère et agrège les données du formulaire SUIVI OPENER.

NOTE : Adaptez le dictionnaire FIELD selon les noms exacts de vos champs
dans le formulaire KoboToolbox (XLSFORM SUIVI OPENER.xlsx).
"""
import logging
import requests
from django.conf import settings

logger = logging.getLogger('dashboard')

HEADERS = lambda: {
    'Authorization': f"Token {settings.KOBO_API_TOKEN}",
    'Accept': 'application/json',
}

# ── À ADAPTER selon les champs réels du formulaire SUIVI OPENER ──
FIELD = {
    'num_opener':              ['grp_opener/num_opener',          'num_opener'],
    'nom_opener':              ['grp_opener/nom_opener',          'nom_opener'],
    'equipe':                  ['grp_opener/equipe',              'equipe'],
    # Données tirées du pull_data (pulldata depuis pull_marchand.csv)
    'num_marchand_pull':       ['grp_marchand/num_marchand_pull', 'num_marchand_pull'],
    'nom_structure_marchand':  ['grp_marchand/nom_structure_marchand', 'nom_structure_marchand'],
    'region_marchand':         ['grp_marchand/region',            'region_marchand', 'region'],
    # Suivi / activation
    'statut_activation':       ['grp_suivi/statut_activation',   'statut_activation'],
    'date_activation':         ['grp_suivi/date_activation',     'date_activation'],
    'montant_transaction':     ['grp_suivi/montant_transaction',  'montant_transaction'],
    'type_transaction':        ['grp_suivi/type_transaction',     'type_transaction'],
    'canal':                   ['grp_suivi/canal',                'canal'],
    'commentaire':             ['grp_suivi/commentaire',          'commentaire'],
    'date_suivi':              ['grp_suivi/date_suivi',           'date_suivi'],
}

LABELS = {
    'num_opener':             'N° Opener',
    'nom_opener':             'Nom Opener',
    'equipe':                 'Équipe',
    'num_marchand_pull':      'N° Marchand',
    'nom_structure_marchand': 'Nom structure',
    'region_marchand':        'Région',
    'statut_activation':      'Statut activation',
    'date_activation':        'Date activation',
    'montant_transaction':    'Montant (FCFA)',
    'type_transaction':       'Type transaction',
    'canal':                  'Canal',
    'commentaire':            'Commentaire',
    'date_suivi':             'Date suivi',
}

STATUT_LABELS = {
    'active':     'Activé',
    'en_cours':   'En cours',
    'non_active': 'Non activé',
    'suspendu':   'Suspendu',
}


def _get(key, row):
    for k in FIELD.get(key, [key]):
        if k in row:
            val = row[k]
            return val if val is not None else ''
    return ''


def fetch_submissions(limit=10000):
    base = settings.KOBO_BASE_URL.rstrip('/')
    uid  = settings.KOBO_OPENER_ASSET_UID
    url  = f"{base}/api/v2/assets/{uid}/data/?format=json&limit={limit}"

    if not settings.KOBO_API_TOKEN:
        logger.error("Opener : KOBO_API_TOKEN vide.")
        return []
    if not uid:
        logger.error("Opener : KOBO_OPENER_ASSET_UID vide.")
        return []
    try:
        resp = requests.get(url, headers=HEADERS(), timeout=30)
        if resp.status_code == 401:
            logger.error("Opener : Token invalide (HTTP 401).")
            return []
        if resp.status_code == 404:
            logger.error("Opener : Formulaire introuvable (HTTP 404) — UID=%s.", uid)
            return []
        resp.raise_for_status()
        results = resp.json().get('results', [])
        logger.info("Opener : %d soumissions récupérées.", len(results))
        return results
    except requests.exceptions.ConnectionError:
        logger.error("Opener : Impossible de joindre KoBoToolbox.")
        return []
    except Exception as e:
        logger.error("Opener : Erreur inattendue — %s", e)
        return []


def normalize(submissions):
    rows = []
    for sub in submissions:
        row = {key: _get(key, sub) for key in FIELD}
        row['_id']              = sub.get('_id', '')
        row['_submission_time'] = sub.get('_submission_time', '')
        rows.append(row)
    return rows


def compute_kpis(rows):
    if not rows:
        return _empty_kpis()

    total = len(rows)

    # Activations
    actives = sum(
        1 for r in rows
        if (r.get('statut_activation') or '').lower() in ('active', 'oui', 'yes', '1')
    )

    # Montant total
    montants = []
    for r in rows:
        try:
            v = float(r.get('montant_transaction') or 0)
            if v > 0:
                montants.append(v)
        except (ValueError, TypeError):
            pass
    montant_total = sum(montants)
    montant_moy   = montant_total / len(montants) if montants else 0

    # Par statut
    statuts = {}
    for r in rows:
        s = (r.get('statut_activation') or 'Non renseigné').strip()
        statuts[s] = statuts.get(s, 0) + 1

    # Par équipe
    equipes = {}
    for r in rows:
        e = (r.get('equipe') or 'Non renseigné').strip()
        equipes[e] = equipes.get(e, 0) + 1

    # Par région
    regions = {}
    for r in rows:
        reg = (r.get('region_marchand') or 'Non renseigné').strip()
        regions[reg] = regions.get(reg, 0) + 1
    top_regions = sorted(regions.items(), key=lambda x: x[1], reverse=True)

    # Par type transaction
    types = {}
    for r in rows:
        t = (r.get('type_transaction') or 'Non renseigné').strip()
        types[t] = types.get(t, 0) + 1

    # Évolution mensuelle
    mois_counts = {}
    for r in rows:
        d = (r.get('date_suivi') or r.get('date_activation') or r.get('_submission_time') or '')[:7]
        if d and len(d) == 7:
            mois_counts[d] = mois_counts.get(d, 0) + 1
    mois_sorted = sorted(mois_counts.items())

    # Top openers
    openers = {}
    for r in rows:
        op = (r.get('num_opener') or r.get('nom_opener') or 'Inconnu').strip()
        openers[op] = openers.get(op, 0) + 1
    top_openers = sorted(openers.items(), key=lambda x: x[1], reverse=True)[:8]

    return {
        'total':          total,
        'actives':        actives,
        'non_actives':    total - actives,
        'taux_activation':round(actives / total * 100, 1) if total else 0,
        'montant_total':  int(montant_total),
        'montant_moy':    int(montant_moy),
        'nb_equipes':     len(equipes),
        'nb_regions':     len(regions),
        'statuts':        statuts,
        'equipes':        equipes,
        'top_regions':    top_regions[:10],
        'types':          types,
        'top_openers':    top_openers,
        'mois_labels':    [m[0] for m in mois_sorted],
        'mois_values':    [m[1] for m in mois_sorted],
        'region_labels':  [r[0] for r in top_regions[:10]],
        'region_values':  [r[1] for r in top_regions[:10]],
    }


def _empty_kpis():
    return {
        'total': 0, 'actives': 0, 'non_actives': 0, 'taux_activation': 0,
        'montant_total': 0, 'montant_moy': 0, 'nb_equipes': 0, 'nb_regions': 0,
        'statuts': {}, 'equipes': {}, 'top_regions': [], 'types': {},
        'top_openers': [], 'mois_labels': [], 'mois_values': [],
        'region_labels': [], 'region_values': [],
    }
