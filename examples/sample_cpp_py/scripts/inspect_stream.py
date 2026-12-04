"""Sample Python telemetry inspection script."""

from __future__ import annotations


def validate_frame(frame_id: int) -> bool:
    """Validate that a telemetry frame ID is non-negative."""
    return frame_id >= 0


class StreamInspector:
    """Inspects incoming telemetry frames."""

    def inspect(self, frame_ids: list[int]) -> int:
        """Count valid telemetry frames."""
        valid = 0
        for fid in frame_ids:
            if validate_frame(fid):
                valid += 1
        return valid
