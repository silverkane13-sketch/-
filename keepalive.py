import random
import threading
import time
from datetime import datetime, timezone

from . import config
from .session import AuthDead


def _log(msg: str) -> None:
    line = f"[{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}] {msg}"
    print(line, flush=True)
    try:
        with open(config.LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def run(s, min_min: int = 20, max_min: int = 40, once: bool = False,
        should_stop=None, log=_log) -> None:
    while not (should_stop and should_stop()):
        try:
            ok = s.refresh()
            log(f"refresh={'ok' if ok else 'no-rotation'} {s.stats}")
        except AuthDead:
            log("AUTH DEAD — 수동 재삽입 필요")
            if once:
                return
        except Exception as e:
            log(f"error {type(e).__name__}: {e}")

        if once:
            return

        deadline = time.time() + random.uniform(min_min * 60, max_min * 60)
        while time.time() < deadline and not (should_stop and should_stop()):
            time.sleep(1)


def spawn(s, min_min=20, max_min=40):
    """GUI용 백그라운드 스레드. 반환값: (thread, stop_event)."""
    stop = threading.Event()
    t = threading.Thread(target=run, args=(s, min_min, max_min, False, stop.is_set),
                         daemon=True)
    t.start()
    return t, stop