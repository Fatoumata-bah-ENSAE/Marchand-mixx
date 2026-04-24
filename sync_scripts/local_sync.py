"""
Orchestrateur principal de synchronisation.

Usage :
    python local_sync.py

Planification Windows (executer a 09h00 chaque matin) :
    schtasks /create /tn "MixxDashboardSync" /tr "python C:\\...\\local_sync.py" /sc daily /st 09:00

Conditions requises :
    - Connecte au reseau WiFi Mixx (acces a 10.0.4.9)
    - mixx-import-service-account.json present dans ce dossier
    - pyodbc, requests, gspread, google-auth installes
"""
import logging
import os
import sys
import time
from datetime import datetime

# Ajouter le dossier parent au path pour les imports
_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)

from sync_scripts.config import RENDER_SYNC_URL, RENDER_SYNC_TOKEN
from sync_scripts.db_utils import get_connection
from sync_scripts.kobo_sync import sync_form1, sync_form2
from sync_scripts.sheets_sync import (
    sync_data_csv,
    sync_qr_generes,
    sync_erreur_qr,
    update_statut_qr_from_sheets,
)

# ── Logging ─────────────────────────────────────────────────────

def _setup_logging():
    log_dir  = os.path.join(os.path.dirname(__file__), 'logs')
    os.makedirs(log_dir, exist_ok=True)
    ts       = datetime.now().strftime('%Y%m%d_%H%M%S')
    log_file = os.path.join(log_dir, f'sync_log_{ts}.txt')

    fmt = logging.Formatter('[%(asctime)s] [%(levelname)s] %(name)s — %(message)s',
                            datefmt='%Y-%m-%d %H:%M:%S')

    fh = logging.FileHandler(log_file, encoding='utf-8')
    fh.setFormatter(fmt)
    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(fmt)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(fh)
    root.addHandler(ch)

    return log_file


# ── Signal Render ────────────────────────────────────────────────

def _signal_render(stats):
    """Appelle l'endpoint Render pour signaler la fin de la sync."""
    if not RENDER_SYNC_URL:
        return
    try:
        import requests
        payload = {
            'sync_date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            **stats,
        }
        headers = {}
        if RENDER_SYNC_TOKEN:
            headers['X-Sync-Token'] = RENDER_SYNC_TOKEN
        resp = requests.post(RENDER_SYNC_URL, json=payload, headers=headers, timeout=15)
        logging.getLogger('sync').info(
            "Signal Render envoye → HTTP %d.", resp.status_code
        )
    except Exception as exc:
        logging.getLogger('sync').warning("Impossible de signaler Render : %s", exc)


# ── Pipeline principal ───────────────────────────────────────────

def run():
    log_file = _setup_logging()
    logger   = logging.getLogger('sync')
    t_start  = time.time()

    logger.info("=" * 60)
    logger.info("DEBUT DE SYNCHRONISATION — %s", datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
    logger.info("Log : %s", log_file)
    logger.info("=" * 60)

    stats = {
        'marchand_inseres':   0,
        'marchand_enrichis':  0,
        'pose_qr_upserts':    0,
        'gs_qr_generes':      0,
        'gs_erreur_qr':       0,
        'errors':             [],
    }

    conn = None
    try:
        logger.info("Connexion SQL Server...")
        conn = get_connection()
        logger.info("Connexion etablie.")

        # Etape 1 : Kobo Form 1 → marchand_complet
        try:
            inserted, enriched = sync_form1(conn)
            stats['marchand_inseres']  = inserted
            stats['marchand_enrichis'] = enriched
        except Exception as exc:
            logger.error("ERREUR etape 1 (Form 1) : %s", exc, exc_info=True)
            stats['errors'].append(f"Form1: {exc}")

        # Etape 2 : data_csv → enrichissement marchand_complet
        try:
            sync_data_csv(conn)
        except Exception as exc:
            logger.error("ERREUR etape 2 (data_csv) : %s", exc, exc_info=True)
            stats['errors'].append(f"data_csv: {exc}")

        # Etape 3 : Kobo Form 2 → kobo_pose_qr
        try:
            count = sync_form2(conn)
            stats['pose_qr_upserts'] = count
        except Exception as exc:
            logger.error("ERREUR etape 3 (Form 2) : %s", exc, exc_info=True)
            stats['errors'].append(f"Form2: {exc}")

        # Etape 4 : qr_generes → gs_qr_generes
        try:
            count = sync_qr_generes(conn)
            stats['gs_qr_generes'] = count
        except Exception as exc:
            logger.error("ERREUR etape 4 (qr_generes) : %s", exc, exc_info=True)
            stats['errors'].append(f"qr_generes: {exc}")

        # Etape 5 : erreur_qr → gs_erreur_qr
        try:
            count = sync_erreur_qr(conn)
            stats['gs_erreur_qr'] = count
        except Exception as exc:
            logger.error("ERREUR etape 5 (erreur_qr) : %s", exc, exc_info=True)
            stats['errors'].append(f"erreur_qr: {exc}")

        # Etape 6 : mise a jour statut_qr dans marchand_complet
        try:
            update_statut_qr_from_sheets(conn)
        except Exception as exc:
            logger.error("ERREUR etape 6 (statut_qr) : %s", exc, exc_info=True)
            stats['errors'].append(f"statut_qr: {exc}")

    except Exception as exc:
        logger.critical("ERREUR CRITIQUE : %s", exc, exc_info=True)
        stats['errors'].append(f"critique: {exc}")
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass

    elapsed = round(time.time() - t_start, 1)
    stats['duree_s'] = elapsed

    logger.info("=" * 60)
    logger.info("FIN SYNCHRONISATION — duree : %ss", elapsed)
    logger.info("  Marchands inseres  : %d", stats['marchand_inseres'])
    logger.info("  Marchands enrichis : %d", stats['marchand_enrichis'])
    logger.info("  Pose QR upserts    : %d", stats['pose_qr_upserts'])
    logger.info("  QR generes         : %d", stats['gs_qr_generes'])
    logger.info("  Erreurs QR         : %d", stats['gs_erreur_qr'])
    if stats['errors']:
        logger.warning("  Erreurs rencontrees (%d) :", len(stats['errors']))
        for e in stats['errors']:
            logger.warning("    - %s", e)
    logger.info("=" * 60)

    # Signal Render
    _signal_render(stats)

    return 0 if not stats['errors'] else 1


if __name__ == '__main__':
    sys.exit(run())
