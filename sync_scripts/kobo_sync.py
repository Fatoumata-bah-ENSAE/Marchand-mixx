"""
Synchronisation KoboToolbox → SQL Server FREEMONEY.

Form 1 (awzGmhy3jLKx8VQuWZs4CL) → marchand_complet
  Regle : INSERT si numero_marchand absent.
          UPDATE colonnes NULL si numero_marchand present (enrichissement uniquement).
          Ne jamais ecraser traitement/raison_echec/statut_qr si modifie_par IS NOT NULL.

Form 2 (ayh8HRC2qo2u3yLnBrQBU7) → kobo_pose_qr
  Regle : UPSERT sur numero_marchand (on conserve la derniere soumission).
"""
import logging
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation

import requests

from .config import KOBO_CONFIG
from .db_utils import get_connection, execute_many, get_existing_set, BATCH_SIZE

logger = logging.getLogger('sync')

# ── Decodages metier ────────────────────────────────────────────

EQUIPE_MAP = {'1': 'Mixx', '2': 'Top Image'}
TYPE_MAP   = {'1': 'SUPER MARCHE', '2': 'PHARMACIE', '3': 'RESTAURANT', '4': 'COMMERCE'}
PROFIL_MAP = {'1': 'ALLEGE', '2': 'CLASSIQUE'}

REGION_MAP = {
    'dakar': 'Dakar', 'ziguinchor': 'Ziguinchor', 'diourbel': 'Diourbel',
    'saint_louis': 'Saint-Louis', 'tambacounda': 'Tambacounda',
    'kaolack': 'Kaolack', 'thies': 'Thiès', 'louga': 'Louga',
    'fatick': 'Fatick', 'kolda': 'Kolda', 'matam': 'Matam',
    'kaffrine': 'Kaffrine', 'kedougou': 'Kédougou', 'sedhiou': 'Sédhiou',
}

EQUIPE_NORM = {
    'mixx': 'Mixx', 'MIXX': 'Mixx', 'Mixx': 'Mixx',
    'top image': 'Top Image', 'TOP IMAGE': 'Top Image', 'Top Image': 'Top Image',
}

# ── Helpers ─────────────────────────────────────────────────────

def _s(val, max_len=None):
    """Convertit en chaine propre, None si vide."""
    if val is None:
        return None
    v = str(val).strip()
    if not v:
        return None
    if max_len and len(v) > max_len:
        v = v[:max_len]
    return v


def _dec(val):
    """Convertit en Decimal, None si invalide."""
    if val is None:
        return None
    try:
        v = str(val).strip().replace(',', '.')
        d = Decimal(v)
        if abs(d) > 999:
            return None
        return d
    except (InvalidOperation, ValueError):
        return None


def _parse_dt(val):
    """Parse une date ISO 8601 en datetime, None si invalide."""
    if not val:
        return None
    s = str(val).strip()[:26]
    for fmt in ('%Y-%m-%dT%H:%M:%S.%f', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S'):
        try:
            return datetime.strptime(s[:len(fmt) - 2], fmt[:len(fmt) - 2])
        except ValueError:
            pass
    return None


def _parse_gps(raw):
    """Parse 'lat lng alt acc' en (Decimal, Decimal)."""
    if not raw:
        return None, None
    parts = str(raw).strip().split()
    if len(parts) >= 2:
        return _dec(parts[0]), _dec(parts[1])
    return None, None


def _kobo_headers():
    return {
        'Authorization': f"Token {KOBO_CONFIG['token']}",
        'Accept': 'application/json',
    }


def _fetch_all_submissions(uid):
    """Recupere toutes les soumissions d'un formulaire Kobo (pagination)."""
    base  = KOBO_CONFIG['base_url'].rstrip('/')
    url   = f"{base}/api/v2/assets/{uid}/data/?format=json&limit={KOBO_CONFIG['page_size']}"
    rows  = []
    page  = 0
    while url:
        try:
            resp = requests.get(url, headers=_kobo_headers(), timeout=60)
            if resp.status_code in (401, 404):
                logger.error("Kobo HTTP %d pour UID %s. Verifier token et UID.", resp.status_code, uid)
                return []
            resp.raise_for_status()
            data    = resp.json()
            results = data.get('results', [])
            rows.extend(results)
            url  = data.get('next')
            page += 1
            logger.debug("Kobo UID %s — page %d : %d soumissions.", uid, page, len(results))
            time.sleep(0.3)
        except requests.RequestException as exc:
            logger.error("Erreur reseau Kobo page %d : %s", page, exc)
            break
    logger.info("Kobo UID %s — total : %d soumissions.", uid, len(rows))
    return rows


def _get_attachment_url(sub, field_name):
    """Extrait l'URL de telechargement d'un fichier attache."""
    raw = sub.get(field_name) or sub.get(f'pieces_jointes/{field_name}') or ''
    if not raw:
        return None
    basename = str(raw).rsplit('/', 1)[-1]
    for att in (sub.get('_attachments') or []):
        fname = (att.get('filename') or '').rsplit('/', 1)[-1]
        if fname == basename:
            return att.get('download_url') or None
    return None


# ── Form 1 : marchand_complet ───────────────────────────────────

def _normalize_marchand(sub):
    """Transforme une soumission Kobo Form 1 en dict SQL."""
    def pick(*keys):
        for k in keys:
            v = sub.get(k)
            if v not in (None, ''):
                return v
        return None

    equipe_raw = _s(pick('agent_equipe', 'identification_agent/agent_equipe'))
    if equipe_raw:
        equipe = EQUIPE_NORM.get(equipe_raw, EQUIPE_NORM.get(equipe_raw.lower(), equipe_raw))
    else:
        code = _s(pick('equipes', 'infos_marchand/equipes')) or ''
        equipe = EQUIPE_MAP.get(code, code or None)

    region_raw = _s(pick('filtre_regions', 'contact_localisation/filtre_regions')) or ''
    dept_raw   = _s(pick('fitre_departs',  'contact_localisation/fitre_departs'))  or ''
    type_raw   = _s(pick('type_structure',  'infos_marchand/type_structure'))       or ''
    profil_raw = _s(pick('profil_marchand', 'infos_marchand/profil_marchand'))      or ''

    lat, lng = _parse_gps(pick('coordonnee_gps', 'contact_localisation/coordonnee_gps'))
    if lat is None:
        geo = sub.get('_geolocation') or []
        if len(geo) == 2:
            lat, lng = _dec(geo[0]), _dec(geo[1])

    return {
        'numero_marchand':         _s(pick('numero_marchand', 'infos_marchand/numero_marchand')),
        'kobo_id':                 sub.get('_id'),
        'kobo_uuid':               _s(sub.get('_uuid')),
        'start_time':              _parse_dt(sub.get('start')),
        'end_time':                _parse_dt(sub.get('end')),
        'equipe':                  equipe,
        'numero_opener':           _s(pick('numero_opener', 'identification_agent/numero_opener')),
        'nom_structure':           _s(pick('nom_structure', 'infos_marchand/nom_structure')),
        'type_structure':          TYPE_MAP.get(type_raw, type_raw or None),
        'profil_marchand':         PROFIL_MAP.get(profil_raw, profil_raw or None),
        'numero_cni':              _s(pick('numero_cni', 'infos_marchand/numero_cni')),
        'numero_gerant':           _s(pick('numero_gerant', 'contact_localisation/numero_gerant')),
        'email_gerant':            _s(pick('email_gerant',  'contact_localisation/email_gerant')),
        'region':                  REGION_MAP.get(region_raw.lower(), region_raw.title() or None),
        'departement':             dept_raw.replace('_', ' ').title() or None,
        'adresse':                 _s(pick('adresse', 'contact_localisation/adresse')),
        'latitude':                lat,
        'longitude':               lng,
        'contrat_url':             _get_attachment_url(sub, 'pieces_jointes_1'),
        'recto_cni_url':           _get_attachment_url(sub, 'pieces_jointes_2'),
        'verso_cni_url':           _get_attachment_url(sub, 'pieces_jointes_3'),
        'ninea_url':               _get_attachment_url(sub, 'pieces_jointes_4'),
        'rccm_url':                _get_attachment_url(sub, 'pieces_jointes_5'),
        'justif_adresse_url':      _get_attachment_url(sub, 'pieces_jointes_6'),
        'photo_etablissement_url': _get_attachment_url(sub, 'photo'),
        'submission_time':         _parse_dt(sub.get('_submission_time')),
    }


def sync_form1(conn):
    """
    Synchronise Form 1 → marchand_complet.
    - Nouvelle soumission : INSERT avec traitement='en_attente'
    - Soumission existante : UPDATE uniquement les colonnes NULL (enrichissement)
    - Ne touche jamais traitement/raison_echec/statut_qr si modifie_par IS NOT NULL
    """
    logger.info("=== Sync Form 1 (creation marchand) ===")
    submissions = _fetch_all_submissions(KOBO_CONFIG['marchand_uid'])
    if not submissions:
        logger.warning("Aucune soumission recue de Form 1.")
        return 0, 0

    # Deduplication : on garde la premiere soumission par numero_marchand
    seen = {}
    for sub in sorted(submissions, key=lambda s: s.get('_submission_time') or ''):
        num = str(sub.get('numero_marchand') or '').strip()
        if num and num not in seen:
            seen[num] = sub

    normalized = []
    for sub in seen.values():
        row = _normalize_marchand(sub)
        if row['numero_marchand']:
            normalized.append(row)

    existing = get_existing_set(conn, 'marchand_complet', 'numero_marchand')

    new_rows    = [r for r in normalized if r['numero_marchand'] not in existing]
    update_rows = [r for r in normalized if r['numero_marchand'] in existing]

    inserted = _insert_new_marchands(conn, new_rows)
    updated  = _enrich_existing_marchands(conn, update_rows)

    logger.info("Form 1 termine — inseres : %d, enrichis : %d.", inserted, updated)
    return inserted, updated


def _insert_new_marchands(conn, rows):
    if not rows:
        return 0
    sql = """
    INSERT INTO dbo.marchand_complet (
        numero_marchand, kobo_id, kobo_uuid, start_time, end_time,
        equipe, numero_opener, nom_structure, type_structure, profil_marchand,
        numero_cni, numero_gerant, email_gerant, region, departement, adresse,
        latitude, longitude,
        contrat_url, recto_cni_url, verso_cni_url, ninea_url, rccm_url,
        justif_adresse_url, photo_etablissement_url, submission_time,
        traitement
    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'en_attente')
    """
    params = [
        (
            r['numero_marchand'],   r['kobo_id'],        r['kobo_uuid'],
            r['start_time'],        r['end_time'],
            r['equipe'],            r['numero_opener'],   r['nom_structure'],
            r['type_structure'],    r['profil_marchand'], r['numero_cni'],
            r['numero_gerant'],     r['email_gerant'],
            r['region'],            r['departement'],     r['adresse'],
            r['latitude'],          r['longitude'],
            r['contrat_url'],       r['recto_cni_url'],   r['verso_cni_url'],
            r['ninea_url'],         r['rccm_url'],
            r['justif_adresse_url'],r['photo_etablissement_url'],
            r['submission_time'],
        )
        for r in rows
    ]
    count = execute_many(conn, sql, params)
    logger.info("Inseres dans marchand_complet : %d.", count)
    return count


def _enrich_existing_marchands(conn, rows):
    """Met a jour uniquement les colonnes NULL pour les marchands existants."""
    if not rows:
        return 0
    # Colonnes enrichissables (jamais ecraser si deja renseigne)
    enrichable = [
        'kobo_id', 'kobo_uuid', 'start_time', 'end_time', 'equipe',
        'numero_opener', 'nom_structure', 'type_structure', 'profil_marchand',
        'numero_cni', 'numero_gerant', 'email_gerant', 'region', 'departement',
        'adresse', 'latitude', 'longitude',
        'contrat_url', 'recto_cni_url', 'verso_cni_url', 'ninea_url', 'rccm_url',
        'justif_adresse_url', 'photo_etablissement_url', 'submission_time',
    ]
    updated = 0
    cursor = conn.cursor()
    for r in rows:
        set_parts  = [f"{c} = COALESCE({c}, ?)" for c in enrichable]
        set_clause = ', '.join(set_parts)
        sql = f"UPDATE dbo.marchand_complet SET {set_clause} WHERE numero_marchand = ?"
        params = [r.get(c) for c in enrichable] + [r['numero_marchand']]
        try:
            cursor.execute(sql, params)
            updated += cursor.rowcount
        except Exception as exc:
            logger.warning("Enrichissement %s echoue : %s", r['numero_marchand'], exc)
    conn.commit()
    cursor.close()
    logger.info("Enrichis dans marchand_complet : %d.", updated)
    return updated


# ── Form 2 : kobo_pose_qr ────────────────────────────────────────

OPENER_EQUIPE_NORM = {
    'mixx': 'Mixx', 'MIXX': 'Mixx', 'Mixx': 'Mixx',
    'top image': 'Top Image', 'TOP IMAGE': 'Top Image', 'Top Image': 'Top Image',
}
OPENER_TYPE_NORM = {
    'COMMERCE': 'COMMERCE', 'COMMEERCE': 'COMMERCE',
    'SUPER MARCHE': 'SUPER MARCHE', 'SUPERMARCHE': 'SUPER MARCHE',
    'RESTAURANT': 'RESTAURANT', 'PHARMACIE': 'PHARMACIE', 'AUTRE': 'AUTRE',
}
OPENER_PROFIL_NORM = {
    'ALLEGE': 'ALLEGE', 'Allege': 'ALLEGE', 'allege': 'ALLEGE', 'ALLÉGÉ': 'ALLEGE',
    'CLASSIQUE': 'CLASSIQUE', 'Classique': 'CLASSIQUE', 'classique': 'CLASSIQUE',
}


def _fix_encoding(text):
    """Repare les artefacts d'encodage latin-1 interpreted as utf-8."""
    if not text:
        return text
    try:
        return text.encode('latin-1').decode('utf-8')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def _normalize_opener(sub):
    """Transforme une soumission Kobo Form 2 en dict SQL."""
    eq_raw = _fix_encoding(_s(sub.get('var_equipe')) or '')
    equipe = OPENER_EQUIPE_NORM.get(eq_raw, OPENER_EQUIPE_NORM.get(eq_raw.lower(), eq_raw or None))

    type_raw   = (_s(sub.get('var_type_structure')) or '').upper().strip()
    type_struct = OPENER_TYPE_NORM.get(type_raw, type_raw or None)

    profil_raw = _s(sub.get('var_profil_marchand')) or ''
    profil     = OPENER_PROFIL_NORM.get(profil_raw, profil_raw.upper() or None)

    lat_m = _dec(sub.get('var_latitude'))
    lng_m = _dec(sub.get('var_longitude'))
    lat_o = _dec(sub.get('user_latitude'))
    lng_o = _dec(sub.get('user_longitude'))
    if lat_o is None or lng_o is None:
        lat_o, lng_o = _parse_gps(sub.get('coordonnee_gps'))

    dist_raw = sub.get('distance_m')
    try:
        dist = float(dist_raw) if dist_raw else None
        if dist is not None and (dist <= 0 or dist > 100000):
            dist = None
    except (ValueError, TypeError):
        dist = None

    photo_url = None
    fname = _s(sub.get('photo'))
    if fname:
        basename = fname.rsplit('/', 1)[-1]
        for att in (sub.get('_attachments') or []):
            if (att.get('filename') or '').rsplit('/', 1)[-1] == basename:
                photo_url = att.get('download_url')
                break

    region = _fix_encoding(_s(sub.get('var_region')) or '')
    dept   = _fix_encoding(_s(sub.get('var_departement')) or '')

    date_pose = (_s(sub.get('start')) or '')[:10] or None

    return {
        'kobo_id':            sub.get('_id'),
        'kobo_uuid':          _s(sub.get('_uuid')),
        'numero_marchand':    _s(sub.get('numero_marchand')),
        'nom_structure':      _s(sub.get('var_nom_structure')),
        'type_structure':     type_struct,
        'profil_marchand':    profil,
        'cni_passeport':      _s(sub.get('var_cni_passeport')),
        'region':             region or None,
        'departement':        dept or None,
        'adresse':            _s(sub.get('var_adresse')),
        'latitude_marchand':  lat_m,
        'longitude_marchand': lng_m,
        'latitude_opener':    lat_o,
        'longitude_opener':   lng_o,
        'distance_m':         Decimal(str(round(dist, 2))) if dist else None,
        'photo_qr_url':       photo_url,
        'date_pose':          date_pose,
        'submission_time':    _parse_dt(sub.get('_submission_time')),
    }


def sync_form2(conn):
    """
    Synchronise Form 2 → kobo_pose_qr.
    Garde la DERNIERE soumission par numero_marchand (UPSERT).
    """
    logger.info("=== Sync Form 2 (pose QR) ===")
    submissions = _fetch_all_submissions(KOBO_CONFIG['opener_uid'])
    if not submissions:
        logger.warning("Aucune soumission recue de Form 2.")
        return 0

    # Deduplication : on garde la derniere soumission par numero_marchand
    latest = {}
    for sub in submissions:
        num = str(sub.get('numero_marchand') or '').strip()
        if not num:
            continue
        ts = sub.get('_submission_time') or ''
        if num not in latest or ts > (latest[num].get('_submission_time') or ''):
            latest[num] = sub

    normalized = []
    for sub in latest.values():
        row = _normalize_opener(sub)
        if row['numero_marchand']:
            normalized.append(row)

    if not normalized:
        logger.warning("Aucune soumission valide Form 2.")
        return 0

    # UPSERT via MERGE T-SQL
    sql_merge = """
    MERGE dbo.kobo_pose_qr AS tgt
    USING (SELECT ? AS numero_marchand) AS src ON tgt.numero_marchand = src.numero_marchand
    WHEN MATCHED THEN UPDATE SET
        kobo_id = ?, kobo_uuid = ?, nom_structure = ?, type_structure = ?,
        profil_marchand = ?, cni_passeport = ?, region = ?, departement = ?,
        adresse = ?, latitude_marchand = ?, longitude_marchand = ?,
        latitude_opener = ?, longitude_opener = ?, distance_m = ?,
        photo_qr_url = ?, date_pose = ?, submission_time = ?, date_import = GETDATE()
    WHEN NOT MATCHED THEN INSERT (
        numero_marchand, kobo_id, kobo_uuid, nom_structure, type_structure,
        profil_marchand, cni_passeport, region, departement, adresse,
        latitude_marchand, longitude_marchand, latitude_opener, longitude_opener,
        distance_m, photo_qr_url, date_pose, submission_time
    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?);
    """
    params = [
        (
            r['numero_marchand'],
            # WHEN MATCHED SET
            r['kobo_id'], r['kobo_uuid'], r['nom_structure'], r['type_structure'],
            r['profil_marchand'], r['cni_passeport'], r['region'], r['departement'],
            r['adresse'], r['latitude_marchand'], r['longitude_marchand'],
            r['latitude_opener'], r['longitude_opener'], r['distance_m'],
            r['photo_qr_url'], r['date_pose'], r['submission_time'],
            # WHEN NOT MATCHED INSERT
            r['numero_marchand'], r['kobo_id'], r['kobo_uuid'],
            r['nom_structure'], r['type_structure'], r['profil_marchand'],
            r['cni_passeport'], r['region'], r['departement'], r['adresse'],
            r['latitude_marchand'], r['longitude_marchand'],
            r['latitude_opener'], r['longitude_opener'], r['distance_m'],
            r['photo_qr_url'], r['date_pose'], r['submission_time'],
        )
        for r in normalized
    ]
    count = execute_many(conn, sql_merge, params)
    logger.info("Form 2 termine — upserts : %d.", count)
    return count
