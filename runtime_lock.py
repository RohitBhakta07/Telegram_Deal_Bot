"""Cross-platform advisory file locking for exclusive single-worker ownership."""

import os
import sys
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl


class WorkerAlreadyRunningError(RuntimeError):
    """Raised when an active worker already holds the runtime lock."""


class WorkerLock:
    """Advisory process lock ensuring only one worker instance runs at a time."""

    def __init__(self, lock_dir=None, lock_filename="deal_hunter_worker.lock"):
        if lock_dir is None:
            from runtime_env import private_data_dir
            self.lock_dir = Path(private_data_dir())
        else:
            self.lock_dir = Path(lock_dir)
        self.lock_path = self.lock_dir / lock_filename
        self._file = None
        self._acquired = False
        self._pg_conn = None
        self._pg_lock_id = 0x4445414C

    def acquire(self) -> bool:
        if self._acquired:
            return True

        from database import engine

        if engine.is_postgres():
            try:
                if hasattr(engine, "connect_postgres"):
                    self._pg_conn = engine.connect_postgres()
                elif hasattr(engine, "get_db_connection"):
                    conn_or_ctx = engine.get_db_connection()
                    self._pg_conn = conn_or_ctx.__enter__() if hasattr(conn_or_ctx, "__enter__") else conn_or_ctx
                if hasattr(self._pg_conn, "autocommit"):
                    self._pg_conn.autocommit = True
                cur = self._pg_conn.cursor()
                cur.execute("SELECT pg_try_advisory_lock(%s)", (self._pg_lock_id,))
                row = cur.fetchone()
                if not row or not row[0]:
                    try:
                        self._pg_conn.close()
                    except Exception:
                        pass
                    self._pg_conn = None
                    raise WorkerAlreadyRunningError(
                        "Another worker instance holds the database advisory lock."
                    )
                self._acquired = True
                return True
            except WorkerAlreadyRunningError:
                raise
            except Exception as e:
                if self._pg_conn:
                    try:
                        self._pg_conn.close()
                    except Exception:
                        pass
                    self._pg_conn = None
                raise WorkerAlreadyRunningError(
                    f"Failed to acquire PostgreSQL advisory lock: {e}"
                ) from e

        self.lock_dir.mkdir(parents=True, exist_ok=True)
        try:
            # Open file for read/write without truncating immediately
            self._file = open(self.lock_path, "a+b")
            self._file.seek(0)
            fileno = self._file.fileno()

            if os.name == "nt":
                # Seek to start and lock 1 byte non-blocking
                self._file.seek(0)
                try:
                    msvcrt.locking(fileno, msvcrt.LK_NBLCK, 1)
                except (BlockingIOError, OSError) as exc:
                    self._file.close()
                    self._file = None
                    raise WorkerAlreadyRunningError(
                        f"Worker lock {self.lock_path} is held by another process."
                    ) from exc
            else:
                try:
                    fcntl.flock(fileno, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except (BlockingIOError, OSError) as exc:
                    self._file.close()
                    self._file = None
                    raise WorkerAlreadyRunningError(
                        f"Worker lock {self.lock_path} is held by another process."
                    ) from exc

            # Write current PID into lockfile for diagnostics
            self._file.seek(0)
            self._file.truncate(0)
            self._file.write(f"pid={os.getpid()}\n".encode("utf-8"))
            self._file.flush()
            self._acquired = True
            return True
        except WorkerAlreadyRunningError:
            raise
        except Exception as e:
            if self._file:
                try:
                    self._file.close()
                except Exception:
                    pass
                self._file = None
            raise WorkerAlreadyRunningError(f"Failed to acquire worker lock: {e}") from e

    def release(self):
        if not self._acquired:
            return

        if self._pg_conn:
            try:
                cur = self._pg_conn.cursor()
                cur.execute("SELECT pg_advisory_unlock(%s)", (self._pg_lock_id,))
                self._pg_conn.close()
            except Exception:
                pass
            finally:
                self._pg_conn = None
                self._acquired = False

        if not self._file:
            return

        try:
            fileno = self._file.fileno()
            if os.name == "nt":
                self._file.seek(0)
                try:
                    msvcrt.locking(fileno, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                try:
                    fcntl.flock(fileno, fcntl.LOCK_UN)
                except OSError:
                    pass
            self._file.close()
        except Exception:
            pass
        finally:
            self._file = None
            self._acquired = False

    def __enter__(self):
        self.acquire()
        return True

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()
