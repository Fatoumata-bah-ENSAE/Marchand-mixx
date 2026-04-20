from django.core.management.base import BaseCommand
from dashboard.kobo_marchand_service import fetch_submissions
import pandas as pd
from collections import Counter

class Command(BaseCommand):
    help = 'EDA des données Kobo Marchand : colonnes, doublons, shape'

    def handle(self, *args, **options):
        self.stdout.write('🔍 EDA Données Kobo Marchand\n')

        # Fetch data
        rows = fetch_submissions()
        if not rows:
            self.stdout.write(self.style.ERROR('❌ Aucune donnée disponible'))
            return

        df = pd.DataFrame(rows)

        # Shape
        self.stdout.write(f'📊 Shape : {df.shape[0]} lignes × {df.shape[1]} colonnes\n')

        # Colonnes
        self.stdout.write('📋 Colonnes disponibles :')
        for col in sorted(df.columns):
            dtype = str(df[col].dtype)
            non_null = df[col].notna().sum()
            pct = (non_null / len(df)) * 100
            self.stdout.write(f'  • {col:<25} | {dtype:<10} | {non_null:>4}/{len(df):<4} ({pct:>5.1f}%)')

        self.stdout.write('\n' + '='*60 + '\n')

        # Doublons par numéro marchand
        marchand_nums = df['num_marchand_pull'].value_counts()
        duplicates = marchand_nums[marchand_nums > 1]

        if duplicates.empty:
            self.stdout.write('✅ Aucun doublon sur num_marchand_pull')
        else:
            self.stdout.write(f'⚠️  {len(duplicates)} numéros marchand avec doublons :')
            for num, count in duplicates.head(10).items():
                self.stdout.write(f'  • {num} : {count} occurrences')
            if len(duplicates) > 10:
                self.stdout.write(f'  ... et {len(duplicates)-10} autres')

        self.stdout.write('\n' + '='*60 + '\n')

        # Stats par région
        if 'region' in df.columns:
            region_counts = df['region'].value_counts()
            self.stdout.write('📍 Répartition par région :')
            for region, count in region_counts.items():
                self.stdout.write(f'  • {region:<15} : {count}')

        self.stdout.write('\n' + '='*60 + '\n')

        # Stats par type structure
        if 'type_structure_marchand' in df.columns:
            type_counts = df['type_structure_marchand'].value_counts()
            self.stdout.write('🏪 Répartition par type structure :')
            for typ, count in type_counts.items():
                self.stdout.write(f'  • {typ:<15} : {count}')

        self.stdout.write('\n' + '='*60 + '\n')

        # Échantillon de données
        self.stdout.write('🔍 Échantillon (5 premières lignes) :')
        sample = df.head(5)[['num_marchand_pull', 'nom_structure_marchand', 'region', 'type_structure_marchand', 'date_remontee_marchand']]
        for _, row in sample.iterrows():
            self.stdout.write(f"  • {row['num_marchand_pull']:<12} | {row['nom_structure_marchand']:<20} | {row['region']:<10} | {row['type_structure_marchand']:<15} | {row['date_remontee_marchand']}")

        self.stdout.write('\n✅ EDA terminée')