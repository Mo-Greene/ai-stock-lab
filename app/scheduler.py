from datetime import datetime
import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from simulator import run_league_round

logger = logging.getLogger("stocklab.scheduler")


def _scheduled_job(label: str):
    logger.info("[%s] 자동 시세 수집 및 가상 매매 리그 실행 시작 (%s)", label, datetime.now())
    try:
        res = run_league_round(run_ai=True)
        logger.info("[%s] 완료: %s", label, res)
    except Exception as e:
        logger.exception("[%s] 스케줄 작업 오류: %s", label, e)


def start_background_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="Asia/Seoul")
    # 한국장 마감 후 (평일 16:00 KST)
    scheduler.add_job(
        _scheduled_job,
        CronTrigger(day_of_week="mon-fri", hour=16, minute=0, timezone="Asia/Seoul"),
        args=["KR_CLOSE"],
        id="kr_close_job",
        replace_existing=True,
    )
    # 미국장 마감 후 (화~토 06:30 KST)
    scheduler.add_job(
        _scheduled_job,
        CronTrigger(day_of_week="tue-sat", hour=6, minute=30, timezone="Asia/Seoul"),
        args=["US_CLOSE"],
        id="us_close_job",
        replace_existing=True,
    )
    scheduler.start()
    return scheduler
