-- ================================================================
-- FREEMONEY - Creation des tables Mixx Dashboard
-- Serveur : 10.0.4.9  |  Base : FREEMONEY
-- Executer dans SSMS connecte a FREEMONEY
-- Note : les tables Django (impressionqr, userprofile, auth_*)
--        sont creees automatiquement par "python manage.py migrate"
-- ================================================================

USE FREEMONEY;
GO

-- ── 1. marchand_complet ─────────────────────────────────────────
-- Table principale : fusion Kobo Form1 + enrichissement gs_data_csv
-- Cle unique : numero_marchand
-- Colonnes manuelles (traitement, raison_echec, statut_qr) protegees
-- par modifie_par : si NOT NULL => le sync ne touche plus ces colonnes

IF OBJECT_ID('dbo.marchand_complet', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.marchand_complet (
        id                      INT            IDENTITY(1,1)  NOT NULL,
        numero_marchand         NVARCHAR(50)   NOT NULL,
        kobo_id                 INT            NULL,
        kobo_uuid               NVARCHAR(100)  NULL,
        start_time              DATETIME2      NULL,
        end_time                DATETIME2      NULL,
        equipe                  NVARCHAR(50)   NULL,
        numero_opener           NVARCHAR(50)   NULL,
        nom_opener              NVARCHAR(200)  NULL,
        agent_id                NVARCHAR(50)   NULL,
        nom_structure           NVARCHAR(200)  NULL,
        type_structure          NVARCHAR(50)   NULL,
        profil_marchand         NVARCHAR(20)   NULL,
        numero_cni              NVARCHAR(50)   NULL,
        pieces_dispos           NVARCHAR(100)  NULL,
        ninea                   NVARCHAR(100)  NULL,
        rccm                    NVARCHAR(100)  NULL,
        contrat_url             NVARCHAR(500)  NULL,
        recto_cni_url           NVARCHAR(500)  NULL,
        verso_cni_url           NVARCHAR(500)  NULL,
        ninea_url               NVARCHAR(500)  NULL,
        rccm_url                NVARCHAR(500)  NULL,
        justif_adresse_url      NVARCHAR(500)  NULL,
        photo_etablissement_url NVARCHAR(500)  NULL,
        numero_gerant           NVARCHAR(50)   NULL,
        email_gerant            NVARCHAR(100)  NULL,
        region                  NVARCHAR(100)  NULL,
        departement             NVARCHAR(100)  NULL,
        adresse                 NVARCHAR(500)  NULL,
        latitude                DECIMAL(10,7)  NULL,
        longitude               DECIMAL(10,7)  NULL,
        submission_time         DATETIME2      NULL,
        -- Colonnes manuelles editables par l'utilisateur
        traitement              NVARCHAR(20)   NOT NULL CONSTRAINT DF_mc_traitement DEFAULT 'en_attente',
        raison_echec            NVARCHAR(500)  NULL,
        statut_qr               NVARCHAR(50)   NULL,
        -- Colonnes d'audit (qui a modifie + quand)
        modifie_par             NVARCHAR(100)  NULL,
        date_modification       DATETIME2      NULL,
        -- Horodatage import
        date_import             DATETIME2      NOT NULL CONSTRAINT DF_mc_date_import DEFAULT GETDATE(),

        CONSTRAINT PK_marchand_complet PRIMARY KEY (id),
        CONSTRAINT UQ_mc_numero        UNIQUE      (numero_marchand)
    );

    CREATE INDEX IX_mc_traitement  ON dbo.marchand_complet (traitement);
    CREATE INDEX IX_mc_region       ON dbo.marchand_complet (region);
    CREATE INDEX IX_mc_profil       ON dbo.marchand_complet (profil_marchand);
    CREATE INDEX IX_mc_type         ON dbo.marchand_complet (type_structure);
    CREATE INDEX IX_mc_date_import  ON dbo.marchand_complet (date_import);

    PRINT 'Table marchand_complet creee avec succes.';
END
ELSE
    PRINT 'Table marchand_complet existe deja — ignoree.';
GO


-- ── 2. kobo_pose_qr ─────────────────────────────────────────────
-- Source : Kobo Form 2 (Suivi Opener)
-- Regle : UPSERT sur numero_marchand (on garde la derniere soumission)

IF OBJECT_ID('dbo.kobo_pose_qr', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.kobo_pose_qr (
        id                  INT            IDENTITY(1,1) NOT NULL,
        kobo_id             INT            NULL,
        kobo_uuid           NVARCHAR(100)  NULL,
        numero_marchand     NVARCHAR(50)   NOT NULL,
        nom_structure       NVARCHAR(200)  NULL,
        type_structure      NVARCHAR(50)   NULL,
        profil_marchand     NVARCHAR(20)   NULL,
        cni_passeport       NVARCHAR(50)   NULL,
        region              NVARCHAR(100)  NULL,
        departement         NVARCHAR(100)  NULL,
        adresse             NVARCHAR(500)  NULL,
        latitude_marchand   DECIMAL(10,7)  NULL,
        longitude_marchand  DECIMAL(10,7)  NULL,
        latitude_opener     DECIMAL(10,7)  NULL,
        longitude_opener    DECIMAL(10,7)  NULL,
        distance_m          DECIMAL(10,2)  NULL,
        photo_qr_url        NVARCHAR(500)  NULL,
        date_pose           DATE           NULL,
        submission_time     DATETIME2      NULL,
        date_import         DATETIME2      NOT NULL CONSTRAINT DF_pqr_date_import DEFAULT GETDATE(),

        CONSTRAINT PK_kobo_pose_qr  PRIMARY KEY (id),
        CONSTRAINT UQ_pqr_numero    UNIQUE      (numero_marchand)
    );

    CREATE INDEX IX_pqr_region  ON dbo.kobo_pose_qr (region);
    CREATE INDEX IX_pqr_profil  ON dbo.kobo_pose_qr (profil_marchand);
    CREATE INDEX IX_pqr_type    ON dbo.kobo_pose_qr (type_structure);
    CREATE INDEX IX_pqr_date    ON dbo.kobo_pose_qr (date_pose);

    PRINT 'Table kobo_pose_qr creee avec succes.';
END
ELSE
    PRINT 'Table kobo_pose_qr existe deja — ignoree.';
GO


-- ── 3. gs_qr_generes ────────────────────────────────────────────
-- Source : Google Sheets onglet "qr_generés" (5 colonnes utiles)
-- Regle : TRUNCATE + INSERT complet a chaque sync

IF OBJECT_ID('dbo.gs_qr_generes', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.gs_qr_generes (
        id              INT            IDENTITY(1,1) NOT NULL,
        numero_marchand NVARCHAR(50)   NOT NULL,
        nom_marchand    NVARCHAR(200)  NULL,
        profil_marchand NVARCHAR(20)   NULL,
        genere          NVARCHAR(10)   NULL,
        doublons        INT            NULL,
        date_import     DATETIME2      NOT NULL CONSTRAINT DF_qg_date_import DEFAULT GETDATE(),

        CONSTRAINT PK_gs_qr_generes  PRIMARY KEY (id),
        CONSTRAINT UQ_qg_numero      UNIQUE      (numero_marchand)
    );

    PRINT 'Table gs_qr_generes creee avec succes.';
END
ELSE
    PRINT 'Table gs_qr_generes existe deja — ignoree.';
GO


-- ── 4. gs_erreur_qr ─────────────────────────────────────────────
-- Source : Google Sheets onglet "Erreur_QR"
-- Regle : TRUNCATE + INSERT complet a chaque sync

IF OBJECT_ID('dbo.gs_erreur_qr', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.gs_erreur_qr (
        id              INT            IDENTITY(1,1) NOT NULL,
        numero_marchand NVARCHAR(50)   NOT NULL,
        nom_marchand    NVARCHAR(200)  NULL,
        statut_creation NVARCHAR(50)   NULL,
        statut_qr       NVARCHAR(100)  NULL,
        trouve          NVARCHAR(10)   NULL,
        doublons        INT            NULL,
        date_import     DATETIME2      NOT NULL CONSTRAINT DF_eq_date_import DEFAULT GETDATE(),

        CONSTRAINT PK_gs_erreur_qr  PRIMARY KEY (id),
        CONSTRAINT UQ_eq_numero     UNIQUE      (numero_marchand)
    );

    PRINT 'Table gs_erreur_qr creee avec succes.';
END
ELSE
    PRINT 'Table gs_erreur_qr existe deja — ignoree.';
GO


-- ── Verification finale ──────────────────────────────────────────
SELECT
    t.name        AS table_name,
    p.rows        AS nb_lignes,
    CAST(
        ROUND(((SUM(a.total_pages) * 8) / 1024.0), 2)
    AS NUMERIC(36,2))  AS taille_mo
FROM sys.tables t
INNER JOIN sys.indexes i       ON t.object_id = i.object_id
INNER JOIN sys.partitions p    ON i.object_id = p.object_id AND i.index_id = p.index_id
INNER JOIN sys.allocation_units a ON p.partition_id = a.container_id
WHERE t.name IN ('marchand_complet','kobo_pose_qr','gs_qr_generes','gs_erreur_qr')
  AND i.index_id IN (0,1)
GROUP BY t.name, p.rows
ORDER BY t.name;
GO

PRINT '';
PRINT '=== Script termine. Lancez maintenant : python manage.py migrate ===';
GO
