from django.db import models
from django.contrib.auth.models import User


class TraitementQR(models.Model):
    """
    Colonnes métier ajoutées manuellement par l'équipe bureau.
    Jointure avec Kobo via num_marchand (= numero_marchand du formulaire).
    """
    TRAITEMENT_CHOICES = [
        ('en_attente', 'En attente'),
        ('valide',     'Validé'),
        ('rejete',     'Rejeté'),
    ]

    STATUT_QR_CHOICES = [
        ('',                   '—'),
        ('généré',             'Généré'),
        ('Aucun QR associé',   'Aucun QR associé'),
    ]

    num_marchand = models.CharField(
        max_length=100, unique=True, db_index=True,
        verbose_name='N° Marchand',
    )
    traitement = models.CharField(
        max_length=20, choices=TRAITEMENT_CHOICES,
        default='en_attente', verbose_name='Traitement',
    )
    raison_rejet = models.TextField(
        blank=True, default='', verbose_name='Raison du rejet',
    )
    statut_qr = models.CharField(
        max_length=32, choices=STATUT_QR_CHOICES,
        blank=True, default='', verbose_name='Statut QR',
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Dernière mise à jour')
    updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL,
        null=True, blank=True, verbose_name='Mis à jour par',
    )

    class Meta:
        verbose_name = 'Traitement QR'
        verbose_name_plural = 'Traitements QR'
        ordering = ['-updated_at']

    def __str__(self):
        return f"{self.num_marchand} — {self.get_traitement_display()}"


class ImpressionQR(models.Model):
    """
    Suivi journalier des impressions de QR codes (sous-onglet B de qr_creation).
    Saisie manuelle par l'utilisateur.
    """
    date = models.DateField(verbose_name="Date d'impression")
    nombre = models.PositiveIntegerField(verbose_name='Nombre de QR imprimés')
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL,
        null=True, blank=True, related_name='impressions_qr',
    )

    class Meta:
        verbose_name = 'Impression QR'
        verbose_name_plural = 'Impressions QR'
        ordering = ['-date', '-created_at']

    def __str__(self):
        return f"{self.date.isoformat()} — {self.nombre} QR"
