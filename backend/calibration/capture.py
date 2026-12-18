"""Optional local capture of railway observations for offline delay calibration."""

import json
import logging
import os


def record_board(board):
    path = os.getenv("FOG_BOARD_LOG")
    if not path:
        return
    data = board.to_dict()
    if data.get("error"):
        data["error"] = "poll failed"
    try:
        with open(path, "a", encoding="utf-8") as log:
            log.write(json.dumps(data, allow_nan=False) + "\n")
    except (OSError, TypeError, ValueError):
        logging.getLogger(__name__).warning("Could not append calibration board")
