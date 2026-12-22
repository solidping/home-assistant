"""Constants of the SolidPing integration."""

from datetime import timedelta

DOMAIN = "solidping"

DEFAULT_URL = "https://solidping.io"

CONF_HEARTBEAT = "heartbeat"
CONF_HEARTBEAT_CHECK = "heartbeat_check"
CONF_HEARTBEAT_TOKEN = "heartbeat_token"

# While the websocket is up, polling only covers a lost hint. Without it,
# polling is the only source of updates.
POLL_INTERVAL_LIVE = timedelta(minutes=5)
POLL_INTERVAL_FALLBACK = timedelta(seconds=60)

# Every probe of the organization sends a "results" hint. Status changes are
# refetched at once, plain results (response times) at most this often.
RESULTS_REFRESH_DELAY = 30.0

UPTIME_INTERVAL = timedelta(minutes=30)
UPTIME_PERIODS = ("24h", "7d", "30d")

WS_RETRY_MIN = 2.0
WS_RETRY_MAX = 300.0

# One beat a minute against a five-minute period: a Home Assistant restart
# fits in between, an outage does not.
HEARTBEAT_INTERVAL = timedelta(minutes=1)
HEARTBEAT_PERIOD = "00:05:00"
