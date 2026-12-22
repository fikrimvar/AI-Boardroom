"""Low-level atomic file persistence helpers."""
import os
import tempfile


def atomic_write(path, content):
    """Keep the last valid file if writing the replacement fails."""
    fd, temporary = tempfile.mkstemp(prefix=".boardroom-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
