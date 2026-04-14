from django.db import models
from django.contrib.auth.models import User


class TraitementQR(models.Model):
    TRAITEMENT_CHOICES = [
        ('non_traite', 'Non traité'),
        ('valide',     'Validé'),
        ('rejete',     'Rejeté'),
    ]

    num_marchand = models.CharField(
        max_length=100, unique=True, db_index=True,
        verbose_name='N° Marchand'
    )
    traitement = models.CharField(
        max_length=20, choices=TRAITEMENT_CHOICES,
        default='non_traite', verbose_name='Traitement'
    )
    raison_rejet = models.TextField(
        blank=True, default='', verbose_name='Raison du rejet'
    )
    qr_genere = models.BooleanField(default=False, verbose_name='QR généré')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Dernière mise à jour')
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL,
        null=True, blank=True, verbose_name='Mis à jour par'
    )

    class Meta:
        verbose_name = 'Traitement QR'
        verbose_name_plural = 'Traitements QR'
        ordering = ['-updated_at']

    def __str__(self):
        return f"{self.num_marchand} — {self.get_traitement_display()}"
