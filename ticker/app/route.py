"""On-demand FIT track preview. Persist only workout distance, never GPS points."""

import math
from pathlib import Path

from ticker.sources import fit
from ticker.sources.garmin_files import GarminFiles

MAX_SIZE = 16 * 1024 * 1024


def preview(path, session_key, start, end):
    path = Path(path)
    if path.suffix.lower() != ".fit" or not path.is_file():
        raise ValueError("Choose the original .fit activity file")
    if path.stat().st_size > MAX_SIZE:
        raise ValueError("Choose a single FIT activity under 16 MiB")
    with path.open("rb") as f:
        data = f.read(MAX_SIZE + 1)
    if len(data) > MAX_SIZE:
        raise ValueError("FIT file is too large")
    # Match the stored file identity and session bounds before plotting it.
    key = GarminFiles._file_key(fit.read_messages(data), data)
    if not session_key or not session_key.startswith(f"fit:{key}:"):
        raise ValueError("Select the FIT file that created this recording")
    points = []
    origin = None
    for record in fit.read_messages(data):
        if record.num != fit.RECORD:
            continue
        lat, lon, stamp = (record.fields.get(k) for k in (0, 1, fit.TIMESTAMP))
        if not all(isinstance(v, int) for v in (lat, lon, stamp)) or abs(lat) > 2**30:
            continue
        instant = fit.fit_time(stamp)
        if instant < start or (end and instant > end):
            continue
        if origin is None:
            origin = lat, lon
        east = ((lon - origin[1] + 2**31) % 2**32 - 2**31) * math.cos(origin[0]*math.pi/2**31)
        points.append((east, lat - origin[0]))
    if len(points) < 2:
        raise ValueError("This recording has no usable GPS track")
    if len(points) > 2000:
        return [points[i*(len(points)-1)//1999] for i in range(2000)]
    return points
