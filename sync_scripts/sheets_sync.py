"""
Synchronisation Google Sheets → SQL Server FREEMONEY.

data_csv    → enrichissement de marchand_complet (nom_opener, ninea, rccm, traitement initial)
qr_generes  → gs_qr_generes  (TRUNCATE + INSERT complet)
erreur_qr   → gs_erreur_qr   (TRUNCATE + INSERT complet)

Apres l'import des deux dernieres tables, on met a jour statut_qr
dans marchand_complet via jointure SQL (uniquement si modifie_par IS NULL).
"""
import logging
import os

import gspread
from google.oauth2.service_account import Credentials

from .config import GOOGLE_SHEETS_CONFIG, SHEET_INDEX
from .db_utils import get_connection, execute_many, truncate_table, BATCH_SIZE

logger = logging.getLogger('sync')

_SCOPES = ['https://www.googleapis.com/auth/spreadsheets.readonly']


# ── Connexion Google Sheets ──────────────────────────────────────

def _get_spreadsheet():
    cred_file = GOOGLE_SHEETS_CONFIG['credentials_file']
    if not os.path.isfile(cred_file):
        raise FileNotFoundError(
            f"Fichier de credentials introuvable : {cred_file}\n"
            "Copier mixx-import-service-account.json dans le dossier sync_scripts/"
        )
    creds = Credentials.from_service_account_file(cred_file, scopes=_SCOPES)
    gc    = gspread.authorize(creds)
    return gc.open_by_key(GOOGLE_SHEETS_CONFIG['spreadsheet_id'])


def _read_sheet(sh, index):
    """Lit un onglet par son index et retourne (headers, rows)."""
    ws         = sh.get_worksheet(index)
    all_values = ws.get_all_values()
    if not all_values:
        return [], []
    headers = all_values[0]
    rows    = all_values[1:]
    logger.info("Onglet index=%d ('%s') : %d lignes.", index, ws.title, len(rows))
    return headers, rows


def _first_nonempty(*values):
    """Retourne la premiere valeur non vide parmi les arguments."""
    for v in values:
        if v and str(v).strip():
            return str(v).strip()
    return None


# ── data_csv → enrichissement marchand_complet ──────────────────

def sync_data_csv(conn):
    """
    Lit l'onglet data_csv et enrichit marchand_complet :
    - Colonnes factuelles (nom_opener, agent_id, pieces_dispos, ninea, rccm)
      : UPDATE uniquement si NULL dans la base
    - Colonnes manuelles (traitement, raison_echec, statut_qr / qr_code_genere)
      : UPDATE uniquement si NULL et modifie_par IS NULL
    """
    logger.info("=== Enrichissement depuis data_csv ===")
    sh      = _get_spreadsheet()
    headers, rows = _read_sheet(sh, SHEET_INDEX['data_csv'])
    if not rows:
        logger.warning("data_csv vide.")
        return 0

    # Index des colonnes cles (confirmes lors de la recette)
    # [9]  Numero_marchand
    # [3]  NUMERO OPENER     [4] NOM OPENER     [5] agent_id_synthetique
    # [8]  PROFIL MARCHAND   [11] Pieces dispos
    # [12,14,16] NINEA (trois colonnes dupliquees → premier non vide)
    # [13,15,17] RCCM  (idem)
    # [47] Traitement        [48] Raison echec  [49] QR code genere
    H = {h.strip(): i for i, h in enumerate(headers)}

    def col(row, *names):
        for n in names:
            if n in H and H[n] < len(row):
                v = str(row[H[n]]).strip()
                if v:
                    return v
        return None

    updated = 0
    cursor  = conn.cursor()

    for row in rows:
        num = col(row, 'Numero_marchand')
        if not num:
            continue

        # Colonnes factuelles
        nom_opener   = col(row, 'NOM OPENER')
        agent_id     = col(row, 'agent_id_synthetique')
        pieces_dispos = col(row, 'Pi\u00e8ces disponibles', 'Pieces disponibles')

        # NINEA : premier non vide parmi les trois colonnes NINEA
        ninea_vals = [
            row[H['NINEA']]         if 'NINEA'  in H and H['NINEA']  < len(row) else '',
        ]
        # Il y a 3 colonnes 'NINEA' dans le sheet — on les recupere par index direct
        ninea = _first_nonempty(
            row[12] if len(row) > 12 else '',
            row[14] if len(row) > 14 else '',
            row[16] if len(row) > 16 else '',
        )
        rccm = _first_nonempty(
            row[13] if len(row) > 13 else '',
            row[15] if len(row) > 15 else '',
            row[17] if len(row) > 17 else '',
        )

        # Colonnes manuelles initiales
        traitement  = col(row, 'Traitement')
        raison      = col(row, 'Raison \u00e9chec', 'Raison echec')
        qr_genere   = col(row, 'QR code g\u00e9n\u00e9r\u00e9', 'QR code genere')

        # Decode traitement (le sheet peut avoir des accents)
        if traitement:
            t_lower = traitement.lower().strip()
            if 'valid' in t_lower:
                traitement = 'valide'
            elif 'rejet' in t_lower:
                traitement = 'rejete'
            else:
                traitement = 'en_attente'

        try:
            cursor.execute("""
                UPDATE dbo.marchand_complet SET
                    nom_opener    = COALESCE(nom_opener,    ?),
                    agent_id      = COALESCE(agent_id,      ?),
                    pieces_dispos = COALESCE(pieces_dispos, ?),
                    ninea         = COALESCE(ninea,         ?),
                    rccm          = COALESCE(rccm,          ?),
                    -- colonnes manuelles : seulement si l'utilisateur n'a pas encore touche
                    traitement    = CASE WHEN modifie_par IS NULL AND traitement = 'en_attente'
                                         AND ? IS NOT NULL THEN ? ELSE traitement END,
                    raison_echec  = CASE WHEN modifie_par IS NULL AND raison_echec IS NULL
                                         AND ? IS NOT NULL THEN ? ELSE raison_echec END,
                    statut_qr     = CASE WHEN modifie_par IS NULL AND statut_qr IS NULL
                                         AND ? IS NOT NULL THEN ? ELSE statut_qr END
                WHERE numero_marchand = ?
            """, (
                nom_opener, agent_id, pieces_dispos, ninea, rccm,
                traitement, traitement,
                raison, raison,
                qr_genere, qr_genere,
                num,
            ))
            updated += cursor.rowcount
        except Exception as exc:
            logger.warning("Enrichissement data_csv pour %s : %s", num, exc)

    conn.commit()
    cursor.close()
    logger.info("data_csv enrichissement termine — lignes affectees : %d.", updated)
    return updated


# ── qr_generes → gs_qr_generes ──────────────────────────────────

def sync_qr_generes(conn):
    """
    TRUNCATE + INSERT complet de l'onglet qr_generés.
    On garde uniquement les 5 colonnes utiles.
    """
    logger.info("=== Sync gs_qr_generes ===")
    sh      = _get_spreadsheet()
    headers, rows = _read_sheet(sh, SHEET_INDEX['qr_generes'])
    if not rows:
        logger.warning("qr_generes vide.")
        return 0

    truncate_table(conn, 'gs_qr_generes')

    # Colonnes utiles : [0] numero marchand [1] nom marchand [2] profil [3] genere [4] doublons
    valid_rows = []
    for row in rows:
        num = row[0].strip() if len(row) > 0 else ''
        if not num:
            continue
        valid_rows.append((
            num,
            str(row[1]).strip()[:200] if len(row) > 1 else None,
            str(row[2]).strip()[:20]  if len(row) > 2 else None,
            str(row[3]).strip()[:10]  if len(row) > 3 else None,
            int(row[4]) if len(row) > 4 and str(row[4]).strip().isdigit() else None,
        ))

    sql = """
    INSERT INTO dbo.gs_qr_generes (numero_marchand, nom_marchand, profil_marchand, genere, doublons)
    VALUES (?,?,?,?,?)
    """
    count = execute_many(conn, sql, valid_rows)
    logger.info("gs_qr_generes inseres : %d.", count)
    return count


# ── erreur_qr → gs_erreur_qr ────────────────────────────────────

def sync_erreur_qr(conn):
    """
    TRUNCATE + INSERT complet de l'onglet Erreur_QR.
    Colonnes : Nom Marchand[0] Numero[1] Statur Creations[2] Staut QR[3] trouve[4] doublons[5]
    """
    logger.info("=== Sync gs_erreur_qr ===")
    sh      = _get_spreadsheet()
    headers, rows = _read_sheet(sh, SHEET_INDEX['erreur_qr'])
    if not rows:
        logger.warning("erreur_qr vide.")
        return 0

    truncate_table(conn, 'gs_erreur_qr')

    valid_rows = []
    for row in rows:
        num = row[1].strip() if len(row) > 1 else ''
        if not num:
            continue
        valid_rows.append((
            num,
            str(row[0]).strip()[:200] if len(row) > 0 else None,
            str(row[2]).strip()[:50]  if len(row) > 2 else None,
            str(row[3]).strip()[:100] if len(row) > 3 else None,
            str(row[4]).strip()[:10]  if len(row) > 4 else None,
            int(row[5]) if len(row) > 5 and str(row[5]).strip().isdigit() else None,
        ))

    sql = """
    INSERT INTO dbo.gs_erreur_qr (numero_marchand, nom_marchand, statut_creation, statut_qr, trouve, doublons)
    VALUES (?,?,?,?,?,?)
    """
    count = execute_many(conn, sql, valid_rows)
    logger.info("gs_erreur_qr inseres : %d.", count)
    return count


# ── Mise a jour statut_qr apres import ──────────────────────────

def update_statut_qr_from_sheets(conn):
    """
    Apres avoir charge gs_qr_generes et gs_erreur_qr,
    met a jour statut_qr dans marchand_complet (si modifie_par IS NULL).

    Priorite : gs_qr_generes (genere='Oui') > gs_erreur_qr (Aucun QR associe)
    """
    cursor = conn.cursor()

    # Marquer comme 'genere' ceux qui sont dans gs_qr_generes avec genere='Oui'
    cursor.execute("""
        UPDATE mc
        SET mc.statut_qr = N'generé'
        FROM dbo.marchand_complet mc
        INNER JOIN dbo.gs_qr_generes q ON q.numero_marchand = mc.numero_marchand
        WHERE q.genere = N'Oui'
          AND mc.modifie_par IS NULL
          AND (mc.statut_qr IS NULL OR mc.statut_qr = '')
    """)
    affected_genere = cursor.rowcount

    # Marquer comme 'Aucun QR associe' ceux qui sont dans gs_erreur_qr
    cursor.execute("""
        UPDATE mc
        SET mc.statut_qr = N'Aucun QR associé'
        FROM dbo.marchand_complet mc
        INNER JOIN dbo.gs_erreur_qr e ON e.numero_marchand = mc.numero_marchand
        WHERE mc.modifie_par IS NULL
          AND (mc.statut_qr IS NULL OR mc.statut_qr = '')
    """)
    affected_erreur = cursor.rowcount

    conn.commit()
    cursor.close()
    logger.info(
        "statut_qr mis a jour : %d marques 'genere', %d marques 'Aucun QR associe'.",
        affected_genere, affected_erreur
    )
