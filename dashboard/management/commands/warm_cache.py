"""
Commande : python manage.py warm_cache
Appelée dans build.sh pour préchauffer le cache KoboToolbox AVANT
le démarrage du serveur. Résultat : première requête instantanée,
zéro page de chargement, zéro 502.
"""
import time
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Préchauffer le cache KoboToolbox (marchands + openers)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--only',
            choices=['marchand', 'opener'],
            help="Ne rechauffer qu'une seule source (marchand ou opener)",
        )

    def handle(self, *args, **options):
        only = options.get('only')

        if only != 'opener':
            self._warm('Marchands', 'dashboard.kobo_marchand_service')
        if only != 'marchand':
            self._warm('Opener',    'dashboard.kobo_opener_service')

        self.stdout.write(self.style.SUCCESS('Cache préchauffé avec succès.'))

    def _warm(self, label, module_path):
        self.stdout.write(f'[warm_cache] {label} — fetch en cours…')
        t0 = time.time()
        try:
            import importlib
            mod  = importlib.import_module(module_path)
            rows = mod._do_fetch()
            elapsed = round(time.time() - t0, 1)
            if rows is None:
                # _do_fetch() stocke dans le cache et ne retourne rien
                # On vérifie via le cache
                from django.core.cache import cache
                key  = '_CACHE_ROWS'
                rows = cache.get(getattr(mod, '_CACHE_ROWS', '')) or []
            count = len(rows) if rows else 0
            self.stdout.write(
                f'[warm_cache] {label} — {count} rows en {elapsed}s'
            )
        except Exception as exc:
            # Non fatal : on log et on continue le build
            self.stdout.write(
                self.style.WARNING(
                    f'[warm_cache] {label} — ERREUR (non fatale) : {exc}'
                )
            )
