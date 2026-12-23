"""Low-level atomic file persistence helpers."""
import os
import tempfile
import time


def atomic_write(path, content):
    """Keep the last valid file if writing the replacement fails."""
    fd, temporary = tempfile.mkstemp(prefix=".boardroom-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(8):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if os.name != "nt" or attempt == 7:
                    raise
                time.sleep(0.01 * (attempt + 1))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
