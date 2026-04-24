"""
Utilitaires de connexion et d'execution SQL Server.
"""
import time
import logging
import pyodbc
from .config import SQL_SERVER_CONFIG, BATCH_SIZE, RETRY_COUNT, RETRY_DELAY_S

logger = logging.getLogger('sync')


def get_connection():
    """Ouvre une connexion pyodbc avec retry automatique."""
    cfg = SQL_SERVER_CONFIG
    conn_str = (
        f"DRIVER={{{cfg['driver']}}};"
        f"SERVER={cfg['server']};"
        f"DATABASE={cfg['database']};"
        f"Trusted_Connection={cfg['trusted_connection']};"
        f"timeout={cfg['timeout']};"
    )
    last_err = None
    for attempt in range(1, RETRY_COUNT + 1):
        try:
            conn = pyodbc.connect(conn_str, timeout=cfg['timeout'])
            conn.timeout = cfg['timeout']
            logger.debug("Connexion SQL Server etablie (tentative %d).", attempt)
            return conn
        except pyodbc.Error as exc:
            last_err = exc
            logger.warning("Connexion echouee (tentative %d/%d) : %s", attempt, RETRY_COUNT, exc)
            if attempt < RETRY_COUNT:
                time.sleep(RETRY_DELAY_S)
    raise RuntimeError(f"SQL Server inaccessible apres {RETRY_COUNT} tentatives : {last_err}")


def execute_many(conn, sql, rows, batch_size=BATCH_SIZE):
    """
    Insere rows par lots de batch_size avec commit intermediaire.
    Retry automatique si la connexion TCP est coupee en cours de route.
    Retourne le nombre total de lignes inserees.
    """
    total = 0
    for i in range(0, len(rows), batch_size):
        batch = rows[i: i + batch_size]
        success = False
        for attempt in range(1, RETRY_COUNT + 1):
            try:
                cursor = conn.cursor()
                cursor.fast_executemany = True
                cursor.executemany(sql, batch)
                conn.commit()
                cursor.close()
                total += len(batch)
                success = True
                break
            except pyodbc.OperationalError as exc:
                logger.warning("Erreur TCP lot %d (tentative %d) : %s", i // batch_size, attempt, exc)
                if attempt < RETRY_COUNT:
                    time.sleep(RETRY_DELAY_S)
                    try:
                        conn.close()
                    except Exception:
                        pass
                    conn = get_connection()
            except pyodbc.Error as exc:
                logger.error("Erreur SQL lot %d : %s", i // batch_size, exc)
                conn.rollback()
                break
        if not success:
            logger.error("Lot %d abandonne apres %d tentatives.", i // batch_size, RETRY_COUNT)
    return total


def get_existing_set(conn, table, column):
    """Retourne un set de valeurs existantes dans table.column."""
    cursor = conn.cursor()
    cursor.execute(f"SELECT {column} FROM dbo.{table}")
    result = {str(row[0]).strip() for row in cursor.fetchall() if row[0]}
    cursor.close()
    return result


def truncate_table(conn, table):
    """Vide une table (pour les tables rechargees integralement)."""
    cursor = conn.cursor()
    cursor.execute(f"TRUNCATE TABLE dbo.{table}")
    conn.commit()
    cursor.close()
    logger.info("Table %s videe.", table)
