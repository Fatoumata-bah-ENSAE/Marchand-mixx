"""
Configuration centrale des scripts de synchronisation.
Copier mixx-import-service-account.json dans ce dossier sync_scripts/.
"""
import os

_DIR = os.path.dirname(os.path.abspath(__file__))

# ── SQL Server (reseau local Mixx, Windows Auth) ────────────────
SQL_SERVER_CONFIG = {
    'server':             '10.0.4.9',
    'database':           'FREEMONEY',
    'driver':             'ODBC Driver 17 for SQL Server',
    'trusted_connection': 'yes',
    'timeout':            60,
}

# ── KoboToolbox ─────────────────────────────────────────────────
KOBO_CONFIG = {
    'base_url':     'https://kf.kobotoolbox.org',
    'token':        '705f16d2b0ed07a59bdea7d4f58a563eeac69816',
    'marchand_uid': 'awzGmhy3jLKx8VQuWZs4CL',   # Form 1 creation marchand
    'opener_uid':   'ayh8HRC2qo2u3yLnBrQBU7',   # Form 2 pose QR
    'page_size':    500,
}

# ── Google Sheets ────────────────────────────────────────────────
GOOGLE_SHEETS_CONFIG = {
    'spreadsheet_id':   '1tQA9xX2OyF4pBhRv0cSB8v6ITfla6aKtGtelgLKYCtE',
    'credentials_file': os.path.join(_DIR, 'mixx-import-service-account.json'),
}

# Indices des onglets dans le spreadsheet (ordre confirme)
SHEET_INDEX = {
    'data_csv':    1,   # onglet data_csv
    'qr_generes':  2,   # onglet qr_generés
    'erreur_qr':   3,   # onglet Erreur_QR
}

# ── Signal Render ────────────────────────────────────────────────
# A renseigner apres deploiement sur Render :
#   RENDER_SYNC_URL   = 'https://<votre-app>.onrender.com/api/sync-complete/'
#   RENDER_SYNC_TOKEN = meme valeur que SYNC_SECRET dans .env Render
RENDER_SYNC_URL   = ''
RENDER_SYNC_TOKEN = 'sync-secret-mixx-2026-change-me'

# ── Robustesse ───────────────────────────────────────────────────
BATCH_SIZE    = 200   # lignes par commit
RETRY_COUNT   = 3     # tentatives de reconnexion
RETRY_DELAY_S = 10    # secondes entre tentatives
