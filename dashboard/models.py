from django.db import models
from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver


class UserProfile(models.Model):
    """
    Extension du modele User Django.
    can_edit = True  → l'utilisateur peut modifier les DataTables
    can_edit = False → lecture + export uniquement
    """
    user     = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    can_edit = models.BooleanField(default=False, verbose_name='Peut modifier les donnees')

    class Meta:
        verbose_name        = 'Profil utilisateur'
        verbose_name_plural = 'Profils utilisateurs'

    def __str__(self):
        return f"{self.user.username} — {'editeur' if self.can_edit else 'lecteur'}"


@receiver(post_save, sender=User)
def create_or_update_profile(sender, instance, created, **kwargs):
    """Cree automatiquement un UserProfile a la creation d'un User."""
    if created:
        UserProfile.objects.get_or_create(user=instance)
    else:
        UserProfile.objects.get_or_create(user=instance)


class ImpressionQR(models.Model):
    """
    Suivi journalier des impressions QR — saisie manuelle (sous-onglet B).
    Table geree par Django ORM dans SQL Server FREEMONEY.
    """
    date_impression = models.DateField(verbose_name="Date d'impression")
    nombre_qr       = models.PositiveIntegerField(verbose_name='Nombre de QR imprimes')
    cree_par        = models.CharField(max_length=100, blank=True, default='',
                                       verbose_name='Cree par')
    created_at      = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = 'Impression QR'
        verbose_name_plural = 'Impressions QR'
        ordering            = ['-date_impression', '-created_at']

    def __str__(self):
        return f"{self.date_impression} — {self.nombre_qr} QR"
