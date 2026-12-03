"""Optional benchmark facade. Disabled path never imports the toolkit."""
import os


def create_logger(camera_id,logger):
    if os.getenv("MAI_BENCH_ENABLED","").lower() != "true":return None
    try:
        from mai_bench.hook import FrameLogger
        return FrameLogger.from_env(camera_id)
    except Exception as exc:
        logger.warning("Benchmark logging unavailable (%s)",type(exc).__name__)
        return None


def record_frame(bench,task,logger,**record):
    if bench is None:return
    try:
        from mai_bench.hook import task_input
        bench.frame({**record,**task_input(task)})
    except Exception as exc:
        bench.dropped+=1
        logger.debug("Benchmark sample rejected (%s)",type(exc).__name__)
