import subprocess
from typing import Optional

from loguru import logger


def probe_duration_seconds(path: str) -> Optional[float]:
    """Return the duration of an audio file in seconds via ffprobe, or None.

    Never raises — duration is cosmetic metadata and must not fail a
    generation job or an episodes listing.
    """
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode != 0:
            logger.warning(
                f"ffprobe failed for {path}: {result.stderr.strip() or result.returncode}"
            )
            return None
        value = result.stdout.strip()
        return float(value) if value else None
    except Exception as e:
        logger.warning(f"Unable to probe audio duration for {path}: {e}")
        return None
