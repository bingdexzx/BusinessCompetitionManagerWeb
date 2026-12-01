"""WSGI 入口：暴露模块级 ``application`` 供部署服务器调用。"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'BusinessCompetitionManagerWeb.settings')

application = get_wsgi_application()
