"""
Migration 0003 :
  - Suppression de TraitementQR (remplacee par colonnes dans marchand_complet)
  - Refonte de ImpressionQR : renommage date→date_impression, nombre→nombre_qr,
    remplacement du FK created_by par le CharField cree_par
  - Creation de UserProfile (extension User pour can_edit)
"""
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('dashboard', '0002_remove_traitementqr_qr_genere_traitementqr_statut_qr_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # 1. Supprimer TraitementQR
        migrations.DeleteModel(name='TraitementQR'),

        # 2. ImpressionQR : renommer date → date_impression
        migrations.RenameField(
            model_name='impressionqr',
            old_name='date',
            new_name='date_impression',
        ),

        # 3. ImpressionQR : renommer nombre → nombre_qr
        migrations.RenameField(
            model_name='impressionqr',
            old_name='nombre',
            new_name='nombre_qr',
        ),

        # 4. ImpressionQR : supprimer FK created_by
        migrations.RemoveField(
            model_name='impressionqr',
            name='created_by',
        ),

        # 5. ImpressionQR : ajouter cree_par (CharField)
        migrations.AddField(
            model_name='impressionqr',
            name='cree_par',
            field=models.CharField(
                blank=True, default='',
                max_length=100,
                verbose_name='Cree par',
            ),
        ),

        # 6. Mettre a jour verbose_name ImpressionQR
        migrations.AlterModelOptions(
            name='impressionqr',
            options={
                'ordering': ['-date_impression', '-created_at'],
                'verbose_name': 'Impression QR',
                'verbose_name_plural': 'Impressions QR',
            },
        ),

        # 7. Creer UserProfile
        migrations.CreateModel(
            name='UserProfile',
            fields=[
                ('id', models.BigAutoField(
                    auto_created=True, primary_key=True,
                    serialize=False, verbose_name='ID',
                )),
                ('can_edit', models.BooleanField(
                    default=False,
                    verbose_name='Peut modifier les donnees',
                )),
                ('user', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='profile',
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                'verbose_name': 'Profil utilisateur',
                'verbose_name_plural': 'Profils utilisateurs',
            },
        ),
    ]
