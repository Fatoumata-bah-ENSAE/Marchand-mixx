from django.apps import AppConfig


class DashboardConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'dashboard'

    def ready(self):
        """
        Appelé une fois par process Django au démarrage.
        Crée la table de cache si elle n'existe pas encore,
        puis lance le préchauffage en arrière-plan (uniquement
        si on est dans le process web, pas dans les commandes de gestion).
        """
        import sys
        import threading

        # Ne pas tourner dans les commandes manage.py (migrate, collectstatic…)
        # sauf warm_cache qui gère lui-même les appels
        cmd = sys.argv[1] if len(sys.argv) > 1 else ''
        if cmd in ('migrate', 'collectstatic', 'createcachetable',
                   'makemigrations', 'shell', 'dbshell'):
            return

        # 1. S'assurer que la table de cache existe
        def _setup():
            try:
                from django.core.management import call_command
                call_command('createcachetable', verbosity=0)
            except Exception as e:
                import logging
                logging.getLogger('dashboard').warning(
                    'createcachetable au démarrage : %s', e
                )

            # 2. Préchauffer si le cache est vide
            try:
                from dashboard.kobo_marchand_service import is_cache_ready, _do_fetch as fm
                from dashboard.kobo_opener_service  import is_cache_ready as or_ready, _do_fetch as fo
                if not is_cache_ready():
                    fm()
                if not or_ready():
                    fo()
            except Exception as e:
                import logging
                logging.getLogger('dashboard').warning(
                    'Préchauffage au démarrage : %s', e
                )

        threading.Thread(target=_setup, daemon=True, name='startup-warmup').start()
