"""
Commande de creation des utilisateurs initiaux.
Appelee une seule fois lors du build (build.sh).
Ne modifie pas les mots de passe si les comptes existent deja.
"""
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from dashboard.models import UserProfile


class Command(BaseCommand):
    help = 'Cree les utilisateurs initiaux fabah, abdou, mixx.'

    _USERS = [
        # (username, password, first_name, last_name, is_staff, is_superuser, can_edit)
        ('fabah', 'Mixx@2026!fabah', 'Fatima', 'Bah',   True,  True,  True),
        ('abdou', 'Mixx@2026!abdou', 'Abdou',  '',      False, False, True),
        ('mixx',  'Mixx@2026!mixx',  'Mixx',   'Viewer',False, False, False),
    ]

    def handle(self, *args, **options):
        for username, password, first_name, last_name, is_staff, is_superuser, can_edit in self._USERS:
            user, created = User.objects.get_or_create(username=username)
            if created:
                user.set_password(password)
                user.first_name   = first_name
                user.last_name    = last_name
                user.is_staff     = is_staff
                user.is_superuser = is_superuser
                user.is_active    = True
                user.save()
                self.stdout.write(self.style.SUCCESS(f'Utilisateur cree : {username}'))
            else:
                self.stdout.write(f'Utilisateur existant (non modifie) : {username}')

            profile, _ = UserProfile.objects.get_or_create(user=user)
            if created:
                profile.can_edit = can_edit
                profile.save()
