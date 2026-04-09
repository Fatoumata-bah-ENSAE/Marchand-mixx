from django.apps import AppConfig


class DashboardConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'dashboard'

    def ready(self):
        """
        Appelé une fois par process Django au démarrage.
        Crée django_cache_table si elle n'existe pas encore.
        Opération idempotente (< 10 ms si la table existe déjà).

        NB : pas de préchauffage ici — build.sh (warm_cache) charge
        les données dans Neon avant que le serveur ne démarre.
        La page loading.html gère le fallback si le cache est vide.
        """
        try:
            from django.core.management import call_command
            call_command('createcachetable', verbosity=0)
        except Exception:
            pass
