"""
Import unique depuis le Google Sheet vers la base locale.

Feuilles lues :
  - data_csv   : Numero_marchand, Traitement, Raison échec
  - qr_générés : numero marchand  → statut_qr = 'généré'
  - Erreur_QR  : Numero           → statut_qr = 'Aucun QR associé'

Règles :
  * Priorité `qr_générés` > `Erreur_QR` (point 5 validé).
  * Mapping traitement :
        'validé'  → 'valide'
        'rejeté'  → 'rejete'
        vide/autre → 'en_attente'
  * 5 variantes orthographiques de "Aucun QR associé" sont normalisées.

Usage :
    python manage.py import_sheet
    python manage.py import_sheet --credentials accès_projet.txt
    python manage.py import_sheet --dry-run
"""
import json
import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from dashboard.models import TraitementQR

SHEET_ID = "1tQA9xX2OyF4pBhRv0cSB8v6ITfla6aKtGtelgLKYCtE"

TRAITEMENT_MAP = {
    'validé':  'valide',
    'valide':  'valide',
    'rejeté':  'rejete',
    'rejete':  'rejete',
}

AUCUN_QR_ALIASES = {
    'aucun qr associé', 'aucun qr associe', 'aucun qr', 'aucun qr associe',
}

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
]


def _extract_service_account_json(path: Path) -> dict:
    """
    Récupère le bloc JSON du service account depuis accès_projet.txt.
    Le fichier contient du texte mêlé au JSON ; on extrait le premier objet
    qui commence par `{` et qui se parse correctement.
    """
    raw = path.read_text(encoding='utf-8')
    start = raw.find('{')
    while start != -1:
        depth = 0
        for i in range(start, len(raw)):
            c = raw[i]
            if c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
                if depth == 0:
                    blob = raw[start:i + 1]
                    try:
                        data = json.loads(blob)
                        if isinstance(data, dict) and data.get('type') == 'service_account':
                            return data
                    except json.JSONDecodeError:
                        pass
                    break
        start = raw.find('{', start + 1)
    raise CommandError(
        f"Impossible de trouver le JSON du service account dans {path}."
    )


def _normalize_traitement(raw: str) -> str:
    if not raw:
        return 'en_attente'
    key = raw.strip().lower()
    for k, v in TRAITEMENT_MAP.items():
        if k.lower() == key:
            return v
    return 'en_attente'


def _normalize_statut_qr(raw: str) -> str:
    """Normalise les 5 variantes vers 'Aucun QR associé'."""
    if not raw:
        return ''
    key = re.sub(r'\s+', ' ', raw.strip().lower())
    if key in AUCUN_QR_ALIASES:
        return 'Aucun QR associé'
    return ''


def _clean_num(s: str) -> str:
    """Normalise un numéro de téléphone (suppression espaces/ponctuation)."""
    if not s:
        return ''
    return re.sub(r'[^\d]', '', str(s).strip())


class Command(BaseCommand):
    help = "Import unique des colonnes manuelles depuis le Google Sheet."

    def add_arguments(self, parser):
        parser.add_argument(
            '--credentials',
            default=str(settings.BASE_DIR / 'accès_projet.txt'),
            help="Chemin du fichier contenant le JSON du service account.",
        )
        parser.add_argument(
            '--sheet-id', default=SHEET_ID,
            help="ID du classeur Google Sheet.",
        )
        parser.add_argument(
            '--dry-run', action='store_true',
            help="N'écrit rien en base, affiche seulement le résumé.",
        )

    def handle(self, *args, **opts):
        try:
            import gspread
            from google.oauth2.service_account import Credentials
        except ImportError as e:
            raise CommandError(
                "gspread et google-auth requis : pip install gspread google-auth"
            ) from e

        creds_path = Path(opts['credentials'])
        if not creds_path.exists():
            raise CommandError(f"Fichier de crédentiels introuvable : {creds_path}")

        sa_info = _extract_service_account_json(creds_path)
        creds = Credentials.from_service_account_info(sa_info, scopes=SCOPES)
        gc = gspread.authorize(creds)
        sh = gc.open_by_key(opts['sheet_id'])

        self.stdout.write(self.style.SUCCESS(f"Classeur ouvert : {sh.title}"))

        # ── 1. data_csv ─────────────────────────────────────────────
        traitements: dict[str, dict] = {}

        ws = sh.worksheet('data_csv')
        rows = ws.get_all_values()
        header = rows[0]
        idx_num = header.index('Numero_marchand')
        idx_trt = header.index('Traitement')
        idx_rej = header.index('Raison échec')

        for row in rows[1:]:
            if idx_num >= len(row):
                continue
            num = _clean_num(row[idx_num])
            if not num:
                continue
            trt = _normalize_traitement(row[idx_trt] if idx_trt < len(row) else '')
            raison = (row[idx_rej] if idx_rej < len(row) else '').strip()
            if trt != 'rejete':
                raison = ''
            # Première ligne gagne (cohérent avec dédup "première soumission")
            if num not in traitements:
                traitements[num] = {
                    'traitement':   trt,
                    'raison_rejet': raison,
                    'statut_qr':    '',
                }

        self.stdout.write(f"data_csv       : {len(traitements)} marchands uniques.")

        # ── 2. Erreur_QR (d'abord, pour être écrasé par qr_générés) ──
        n_erreur = 0
        ws = sh.worksheet('Erreur_QR')
        rows = ws.get_all_values()
        header = rows[0]
        idx_num = header.index('Numero')
        idx_qr = header.index('Staut QR')
        for row in rows[1:]:
            if idx_num >= len(row):
                continue
            num = _clean_num(row[idx_num])
            if not num:
                continue
            statut = _normalize_statut_qr(row[idx_qr] if idx_qr < len(row) else '')
            if not statut:
                continue
            entry = traitements.setdefault(num, {
                'traitement':   'en_attente',
                'raison_rejet': '',
                'statut_qr':    '',
            })
            entry['statut_qr'] = statut
            n_erreur += 1

        self.stdout.write(f"Erreur_QR      : {n_erreur} marchands marqués 'Aucun QR associé'.")

        # ── 3. qr_générés (priorité, écrase Erreur_QR) ──────────────
        n_gen = 0
        ws = sh.worksheet('qr_générés')
        rows = ws.get_all_values()
        header = rows[0]
        idx_num = header.index('numero marchand')
        for row in rows[1:]:
            if idx_num >= len(row):
                continue
            num = _clean_num(row[idx_num])
            if not num:
                continue
            entry = traitements.setdefault(num, {
                'traitement':   'en_attente',
                'raison_rejet': '',
                'statut_qr':    '',
            })
            entry['statut_qr'] = 'généré'
            n_gen += 1

        self.stdout.write(f"qr_générés     : {n_gen} marchands marqués 'généré'.")
        self.stdout.write(
            f"\nTotal à importer : {len(traitements)} lignes TraitementQR."
        )

        if opts['dry_run']:
            self.stdout.write(self.style.WARNING(
                "--dry-run : aucune écriture en base."
            ))
            self._preview_stats(traitements)
            return

        # ── 4. Upsert en base (batchs pour tolérer Neon pooler) ─────
        from django.db import connection, OperationalError
        import time

        BATCH_SIZE = 200
        MAX_RETRIES = 5

        created = updated = 0
        items = list(traitements.items())
        total = len(items)

        for start in range(0, total, BATCH_SIZE):
            batch = items[start:start + BATCH_SIZE]
            for attempt in range(1, MAX_RETRIES + 1):
                try:
                    with transaction.atomic():
                        for num, data in batch:
                            obj, is_new = TraitementQR.objects.update_or_create(
                                num_marchand=num,
                                defaults={
                                    'traitement':   data['traitement'],
                                    'raison_rejet': data['raison_rejet'],
                                    'statut_qr':    data['statut_qr'],
                                },
                            )
                            if is_new:
                                created += 1
                            else:
                                updated += 1
                    break  # batch ok
                except OperationalError as e:
                    connection.close()  # force reconnect
                    if attempt == MAX_RETRIES:
                        raise
                    wait = 2 ** attempt
                    self.stdout.write(self.style.WARNING(
                        f"  Connexion perdue (batch {start}-{start+len(batch)}), "
                        f"tentative {attempt}/{MAX_RETRIES}, retry dans {wait}s..."
                    ))
                    time.sleep(wait)

            done = min(start + BATCH_SIZE, total)
            self.stdout.write(f"  progression : {done}/{total}")

        self.stdout.write(self.style.SUCCESS(
            f"\nImport terminé : {created} créés, {updated} mis à jour."
        ))
        self._preview_stats(traitements)

    def _preview_stats(self, traitements: dict):
        from collections import Counter
        c_t = Counter(d['traitement'] for d in traitements.values())
        c_q = Counter(d['statut_qr'] for d in traitements.values())
        self.stdout.write("\nRépartition traitement :")
        for k, v in sorted(c_t.items(), key=lambda x: -x[1]):
            self.stdout.write(f"  {k:15s} {v}")
        self.stdout.write("Répartition statut_qr :")
        for k, v in sorted(c_q.items(), key=lambda x: -x[1]):
            self.stdout.write(f"  {k or '(vide)':20s} {v}")
