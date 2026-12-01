"""项目配置包。

- ``base.py``：全局域公共配置（应用、中间件、认证、日志等）；
- ``databases.py``：数据库拓扑（全局库 + 动态比赛库）与多库路由入口。
"""

from .base import *  # noqa: F401,F403
from .databases import *  # noqa: F401,F403
