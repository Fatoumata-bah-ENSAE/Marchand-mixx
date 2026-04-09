import os
from django.apps import AppConfig


class SyncConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sync'

    def ready(self):
        """Démarre APScheduler uniquement dans le processus principal."""
        # Évite de démarrer en double (collectstatic, migrate, etc.)
        if os.environ.get('SCHEDULER_ENABLED', '').lower() == 'true' or \
           os.environ.get('RUN_MAIN') == 'true':
            from django.conf import settings
            if getattr(settings, 'SCHEDULER_ENABLED', False):
                from .scheduler import start
                start()
