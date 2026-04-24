"""
Couche de lecture SQL Server pour le dashboard.
Toutes les requetes vers les tables non-Django (marchand_complet, kobo_pose_qr…)
passent par ce module via django.db.connection.
"""
import logging
from datetime import datetime

from django.db import connection

logger = logging.getLogger('dashboard')


# ── Helpers ──────────────────────────────────────────────────────

def _rows(cursor):
    """Convertit un curseur en liste de dicts."""
    cols = [col[0] for col in cursor.description]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def _str(val):
    """Formatte une date/datetime en chaine ISO, laisse les autres valeurs intactes."""
    if isinstance(val, datetime):
        return val.strftime('%Y-%m-%dT%H:%M:%S')
    return val


def _serialize_row(row):
    """Applique _str a toutes les valeurs d'un dict."""
    return {k: _str(v) for k, v in row.items()}


# ── Marchands ────────────────────────────────────────────────────

_SQL_MARCHANDS = """
SELECT
    numero_marchand             AS num_marchand_pull,
    CONVERT(varchar(26), submission_time, 126)
                                AS date_remontee_marchand,
    equipe,
    numero_opener               AS num_agent,
    nom_opener                  AS agent_nom_prenom,
    nom_structure               AS nom_structure_marchand,
    type_structure              AS type_structure_marchand,
    profil_marchand,
    numero_cni                  AS nom_prenom_cni,
    NULL                        AS cni_passeport,
    numero_gerant,
    email_gerant,
    region,
    departement,
    adresse,
    latitude,
    longitude,
    contrat_url,
    recto_cni_url,
    verso_cni_url,
    ninea_url,
    rccm_url,
    justif_adresse_url,
    photo_etablissement_url,
    traitement,
    raison_echec                AS raison_rejet,
    statut_qr,
    ISNULL(pieces_dispos, '')   AS pieces_dispos,
    ISNULL(ninea, '')           AS ninea,
    ISNULL(rccm, '')            AS rccm,
    modifie_par,
    date_modification   AS modifie_le
FROM dbo.marchand_complet
ORDER BY submission_time DESC
"""


def get_marchands():
    """Retourne tous les marchands depuis marchand_complet."""
    with connection.cursor() as cur:
        cur.execute(_SQL_MARCHANDS)
        rows = _rows(cur)
    return [_serialize_row(r) for r in rows]


# ── Openers (pose QR) ────────────────────────────────────────────

_SQL_OPENERS = """
SELECT
    CONVERT(varchar(26), kpq.submission_time, 126)
                                AS date_remontee_marchand,
    kpq.numero_marchand         AS num_marchand_pull,
    ISNULL(mc.equipe, '')       AS equipe,
    NULL                        AS num_opener,
    kpq.nom_structure           AS nom_structure_marchand,
    kpq.type_structure          AS type_structure_marchand,
    kpq.profil_marchand,
    kpq.cni_passeport,
    kpq.region,
    kpq.departement,
    kpq.adresse,
    kpq.date_pose               AS date_depose,
    kpq.distance_m,
    kpq.photo_qr_url
FROM dbo.kobo_pose_qr kpq
LEFT JOIN dbo.marchand_complet mc ON mc.numero_marchand = kpq.numero_marchand
ORDER BY kpq.submission_time DESC
"""


def get_openers():
    """Retourne tous les openers (pose QR) depuis kobo_pose_qr."""
    with connection.cursor() as cur:
        cur.execute(_SQL_OPENERS)
        rows = _rows(cur)
    return [_serialize_row(r) for r in rows]


# ── Derniere sync ─────────────────────────────────────────────────

def get_last_sync_date():
    """Retourne la date de la derniere soumission dans marchand_complet (ou None)."""
    with connection.cursor() as cur:
        cur.execute("SELECT MAX(submission_time) FROM dbo.marchand_complet")
        row = cur.fetchone()
    if row and row[0]:
        v = row[0]
        if isinstance(v, datetime):
            return v.strftime('%d/%m/%Y %H:%M')
        return str(v)[:16]
    return None


# ── URLs documents (pour generation PDF) ─────────────────────────

_DOC_COLS = [
    'contrat_url', 'recto_cni_url', 'verso_cni_url',
    'ninea_url', 'rccm_url', 'justif_adresse_url',
    'photo_etablissement_url',
]

_SQL_DOC_URLS = """
SELECT
    nom_structure,
    contrat_url, recto_cni_url, verso_cni_url,
    ninea_url, rccm_url, justif_adresse_url,
    photo_etablissement_url
FROM dbo.marchand_complet
WHERE numero_marchand = ?
"""


def get_marchand_doc_urls(numero_marchand):
    """
    Retourne un dict avec les URLs de documents d'un marchand.
    Retourne None si introuvable.
    """
    with connection.cursor() as cur:
        cur.execute(_SQL_DOC_URLS, [numero_marchand])
        rows = _rows(cur)
    if not rows:
        return None
    row = rows[0]
    return {
        'nom_structure': row.get('nom_structure') or numero_marchand,
        'urls': [row[c] for c in _DOC_COLS if row.get(c)],
    }


# ── Mises a jour (traitement / statut_qr) ────────────────────────

def update_traitement(numero_marchand, traitement, raison_echec, username):
    """
    Met a jour traitement et/ou raison_echec dans marchand_complet.
    Si traitement est None, seul raison_echec est mis a jour.
    Enregistre modifie_par et modifie_le pour proteger contre la sync.
    """
    with connection.cursor() as cur:
        cur.execute(
            """
            UPDATE dbo.marchand_complet
            SET traitement        = CASE WHEN ? IS NOT NULL THEN ? ELSE traitement END,
                raison_echec      = ?,
                modifie_par       = ?,
                date_modification = GETDATE()
            WHERE numero_marchand = ?
            """,
            [traitement, traitement, raison_echec or None, username, numero_marchand],
        )
        affected = cur.rowcount
    return affected


def update_statut_qr(numero_marchand, statut_qr, username):
    """
    Met a jour statut_qr dans marchand_complet.
    Enregistre modifie_par et modifie_le pour proteger contre la sync.
    """
    with connection.cursor() as cur:
        cur.execute(
            """
            UPDATE dbo.marchand_complet
            SET statut_qr         = ?,
                modifie_par       = ?,
                date_modification = GETDATE()
            WHERE numero_marchand = ?
            """,
            [statut_qr or None, username, numero_marchand],
        )
        affected = cur.rowcount
    return affected
