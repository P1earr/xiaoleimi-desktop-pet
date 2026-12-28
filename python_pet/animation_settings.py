"""Export the shared motion settings for the original WPF window."""

import json

from animation import NEARBY_RADIUS, ROWS


if __name__ == "__main__":
    print(json.dumps({"hoverRadius": NEARBY_RADIUS, "hoverFrameMs": ROWS["jump"][2]}))
