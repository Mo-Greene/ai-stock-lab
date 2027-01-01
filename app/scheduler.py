from datetime import datetime
import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from simulator import sync_market_data

logger = logging.getLogger("stocklab.scheduler")


def _scheduled_job(label: str):
    logger.info("[%s] 실데이터 동기화 및 90일 보존 정리 시작 (%s)", label, datetime.now())
    try:
        res = sync_market_data(run_ai=True)
        logger.info("[%s] 완료: %s", label, res)
    except Exception as e:
        logger.exception("[%s] 스케줄 작업 오류: %s", label, e)


def start_background_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="Asia/Seoul")
    scheduler.add_job(
        _scheduled_job,
        CronTrigger(day_of_week="mon-fri", hour=16, minute=0, timezone="Asia/Seoul"),
        args=["KR_CLOSE"],
        id="kr_close_job",
        replace_existing=True,
    )
    scheduler.add_job(
        _scheduled_job,
        CronTrigger(day_of_week="tue-sat", hour=6, minute=30, timezone="Asia/Seoul"),
        args=["US_CLOSE"],
        id="us_close_job",
        replace_existing=True,
    )
    scheduler.start()
    return scheduler
