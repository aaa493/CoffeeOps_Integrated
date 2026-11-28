from functools import partial

from .. import weekday
from .roster import SERVICE_BLOCKS

PERIODS = {
    "上午": (0, 720), "下午": (720, 1080), "晚上": (1080, 1440), "全天": (0, 1440),
    **dict(zip(("早班", "中班", "晚班"), SERVICE_BLOCKS)),
}

parse = partial(weekday.parse, periods_config=PERIODS)
local_parse = partial(weekday.local_parse, periods_config=PERIODS)
