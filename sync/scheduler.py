"""
Configuration APScheduler — sync automatique pull_marchand.csv.
"""
import logging
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from django.conf import settings

logger = logging.getLogger('sync')

_scheduler = None


def start():
    global _scheduler
    if _scheduler and _scheduler.running:
        return  # Déjà démarré

    interval = getattr(settings, 'PULL_CSV_SYNC_INTERVAL_MIN', 30)

    _scheduler = BackgroundScheduler(timezone='Africa/Abidjan')
    _scheduler.add_job(
        func=_run_sync,
        trigger=IntervalTrigger(minutes=interval),
        id='sync_pull_marchand',
        name=f'Sync pull_marchand.csv (toutes les {interval} min)',
        replace_existing=True,
        misfire_grace_time=300,
    )
    _scheduler.start()
    logger.info("APScheduler démarré — sync toutes les %d minutes.", interval)


def _run_sync():
    """Wrapper pour capturer les exceptions dans le thread scheduler."""
    try:
        from .csv_sync import sync_pull_marchand_csv
        sync_pull_marchand_csv()
    except Exception as e:
        logger.error("Erreur dans le job scheduler : %s", e)


def get_scheduler():
    return _scheduler
