# Mixx Dashboard Marchand

Tableau de bord opérationnel pour le suivi des marchands **Mixx by YAS** au Sénégal.  
Application Django déployée sur **Render**, données centralisées dans **SQL Server FREEMONEY** (10.0.4.9).

---

## Vue d'ensemble

L'application couvre trois onglets principaux accessibles selon le profil utilisateur :

| Onglet | Description |
|---|---|
| **Création** | Liste complète des marchands issus de KoboToolbox Form 1, avec traitement (valider / rejeter), raison de rejet, et téléchargement du dossier PDF |
| **Suivi Opener** | Tableau de bord des poses QR issues de KoboToolbox Form 2, avec KPIs et graphiques |
| **Création QR** | Sous-onglet A : statut QR des marchands validés. Sous-onglet B : suivi manuel des impressions QR |
| **Cartographie** | Carte Leaflet des marchands géolocalisés (staff uniquement) |
| **Utilisateurs** | Gestion des comptes (admin uniquement) |

---

## Architecture technique

```
┌─────────────────────────────────────────────────────────────────┐
│  PC local (réseau WiFi Mixx)          Cloud                     │
│                                                                  │
│  KoboToolbox API ──┐                                            │
│                    ├──► local_sync.py ──► SQL Server FREEMONEY  │
│  Google Sheets ────┘       (09h00)        (10.0.4.9)            │
│                                │                                │
│                                └──► POST /api/sync-complete/    │
│                                          │                      │
│                                          ▼                      │
│                                    Render (Django)              │
│                                    lit SQL Server               │
│                                    affiche dashboard            │
└─────────────────────────────────────────────────────────────────┘
```

**Stack :**
- Django 5.0 + `mssql-django` (backend SQL Server)
- SQL Server FREEMONEY — base unique, 4 tables métier + tables Django
- Bootstrap 5 + DataTables + Chart.js
- Déploiement : Render (Web Service) + Windows Task Scheduler (sync locale)

---

## Structure du projet

```
Dash_Mixx_Marchand/
├── dashboard/                  # Application principale Django
│   ├── models.py               # ImpressionQR, UserProfile
│   ├── sql_service.py          # Lectures SQL Server (marchand_complet, kobo_pose_qr)
│   ├── views.py                # Vues des 3 onglets + AJAX + PDF + sync-complete
│   ├── urls.py                 # Routes
│   ├── forms.py                # UserCreateForm, UserEditForm
│   ├── migrations/             # 3 migrations Django
│   ├── management/commands/
│   │   └── create_initial_users.py
│   └── templates/dashboard/    # HTML (base, marchands, openers, qr_creation, carto)
│
├── sync_scripts/               # Scripts de synchronisation locaux
│   ├── config.py               # Paramètres SQL Server, Kobo, Google Sheets, Render
│   ├── db_utils.py             # Connexion pyodbc avec retry
│   ├── kobo_sync.py            # Form 1 → marchand_complet, Form 2 → kobo_pose_qr
│   ├── sheets_sync.py          # Google Sheets → enrichissement + gs_qr_generes/erreur_qr
│   └── local_sync.py          # Orchestrateur (lancement manuel ou Task Scheduler)
│
├── mixx_dashboard_marchand/    # Configuration Django
│   ├── settings.py
│   ├── urls.py
│   └── wsgi.py
│
├── create_tables_freemoney.sql # DDL à exécuter dans SSMS (une seule fois)
├── build.sh                    # Script de build Render (ODBC + migrate + users)
├── Procfile                    # Commande gunicorn
├── requirements.txt
└── .env.example                # Variables d'environnement (modèle)
```

---

## Tables SQL Server (FREEMONEY)

| Table | Source | Règle de chargement |
|---|---|---|
| `dbo.marchand_complet` | KoboToolbox Form 1 | INSERT si nouveau, COALESCE UPDATE si existant. Colonnes manuelles protégées par `modifie_par` |
| `dbo.kobo_pose_qr` | KoboToolbox Form 2 | UPSERT (dernière soumission par marchand) |
| `dbo.gs_qr_generes` | Google Sheets onglet qr_générés | TRUNCATE + INSERT complet à chaque sync |
| `dbo.gs_erreur_qr` | Google Sheets onglet Erreur_QR | TRUNCATE + INSERT complet à chaque sync |
| `dbo.dashboard_impressionqr` | Saisie manuelle via interface | Django ORM (CRUD via onglet Création QR) |
| `dbo.dashboard_userprofile` | Interface admin | Django ORM (can_edit par utilisateur) |

---

## Installation locale (développement)

### Prérequis
- Python 3.11+
- ODBC Driver 17 for SQL Server installé
- Accès au réseau WiFi Mixx (10.0.4.9)

```bash
# 1. Cloner le dépôt
git clone https://github.com/Fatoumata-bah-ENSAE/Marchand-mixx.git
cd Marchand-mixx

# 2. Environnement virtuel
python -m venv .venv
.venv\Scripts\activate        # Windows
source .venv/bin/activate     # Linux/Mac

# 3. Dépendances
pip install -r requirements.txt

# 4. Variables d'environnement
copy .env.example .env
# Éditer .env : SQL_TRUSTED=yes, SQL_SERVER=10.0.4.9

# 5. Créer les tables SQL Server (une seule fois, dans SSMS)
# Exécuter : create_tables_freemoney.sql

# 6. Migrations Django
python manage.py migrate

# 7. Créer les utilisateurs initiaux
python manage.py create_initial_users

# 8. Lancer le serveur
python manage.py runserver
```

Accès : http://127.0.0.1:8000 — se connecter avec `fabah` / `Mixx@2026!fabah`

---

## Synchronisation des données (local_sync.py)

Le script `sync_scripts/local_sync.py` doit tourner **chaque matin à 09h00** sur un PC connecté au WiFi Mixx.

### Prérequis du poste de sync
- Fichier `sync_scripts/mixx-import-service-account.json` (compte de service Google)
- Connexion WiFi Mixx active
- `RENDER_SYNC_URL` renseigné dans `sync_scripts/config.py`

### Lancement manuel
```bash
python sync_scripts/local_sync.py
```

### Planification automatique (Windows Task Scheduler)
```cmd
schtasks /create /tn "MixxDashboardSync" ^
  /tr "python C:\chemin_complet\sync_scripts\local_sync.py" ^
  /sc daily /st 09:00 /f
```

### Pipeline en 6 étapes
1. KoboToolbox Form 1 → `marchand_complet` (INSERT + enrichissement)
2. Google Sheets `data_csv` → enrichissement `marchand_complet` (nom opener, NINEA, RCCM, traitement initial)
3. KoboToolbox Form 2 → `kobo_pose_qr` (UPSERT dernier passage)
4. Google Sheets `qr_générés` → `gs_qr_generes` (TRUNCATE + INSERT)
5. Google Sheets `Erreur_QR` → `gs_erreur_qr` (TRUNCATE + INSERT)
6. Mise à jour `statut_qr` dans `marchand_complet` (si non modifié manuellement)
7. Signal HTTP POST vers Render (`/api/sync-complete/`)

---

## Déploiement sur Render

### Variables d'environnement à configurer

```
SECRET_KEY          = <clé Django forte>
DEBUG               = False
ALLOWED_HOSTS       = <votre-app>.onrender.com
RENDER_EXTERNAL_HOSTNAME = <votre-app>.onrender.com
CSRF_TRUSTED_ORIGINS = https://<votre-app>.onrender.com

SQL_SERVER          = 10.0.4.9
SQL_DATABASE        = FREEMONEY
SQL_TRUSTED         = no
SQL_USER            = <utilisateur SQL>
SQL_PASSWORD        = <mot de passe SQL>

KOBO_API_TOKEN      = 705f16d2b0ed07a59bdea7d4f58a563eeac69816
KOBO_BASE_URL       = https://kf.kobotoolbox.org

SYNC_SECRET         = sync-secret-mixx-2026-change-me
```

> **Attention** : pour que Render puisse lire SQL Server 10.0.4.9, le port 1433 doit être ouvert publiquement sur ce serveur, ou une solution de tunnel (ngrok, Cloudflare Tunnel) doit être mise en place.

### Commandes de build (build.sh)
```bash
# Installe ODBC Driver 17 for SQL Server (Ubuntu 22.04)
# pip install -r requirements.txt
# python manage.py collectstatic
# python manage.py migrate
# python manage.py create_initial_users
```

---

## Comptes utilisateurs

| Compte | Rôle | Accès |
|---|---|---|
| `fabah` | Superadmin | Tout — 3 onglets + admin + modifications |
| `abdou` | Éditeur | 3 onglets — peut modifier traitement, statut QR, impressions |
| `mixx` | Lecteur | 3 onglets — lecture + export Excel/CSV uniquement |

Mots de passe initiaux définis dans `create_initial_users.py` — **à changer à la première connexion**.

---

## Fonctionnalités clés

- **DataTables** avec export Excel et CSV, filtres par colonne, pagination
- **Modification en ligne** (traitement, raison de rejet, statut QR) via AJAX — sauvegarde immédiate dans SQL Server
- **Protection des modifications manuelles** : la synchronisation ne réécrit jamais une valeur déjà modifiée par un utilisateur (`modifie_par IS NOT NULL`)
- **Téléchargement PDF** : fusion automatique des pièces jointes Kobo (contrat, CNI, NINEA, RCCM, justificatif d'adresse, photo) en un seul PDF par marchand
- **Graphiques Chart.js** : répartition par équipe, profil, type de structure, région
- **Gestion des utilisateurs** via interface admin custom (pas l'admin Django)

---

## Licence

Usage interne Mixx by YAS — tous droits réservés.
