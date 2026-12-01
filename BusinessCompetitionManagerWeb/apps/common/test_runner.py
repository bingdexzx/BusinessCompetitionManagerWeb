"""Django 测试运行器：测试库销毁前收尾网络日志与 channel layer 的 PG 长连接。

``apps.common.pg_channel_layer`` 会持有一条后台 drainer 连接（每线程还有复用连接），
不先关闭会在测试结束 ``DROP DATABASE`` 时报 ``database is being accessed by other users``。
"""

from django.test.runner import DiscoverRunner


class GipfelTestRunner(DiscoverRunner):
    def teardown_databases(self, old_config, **kwargs):
        from apps.common.network_log_buffer import flush_network_logs
        from apps.common.pg_channel_layer import close_open_layers

        flush_network_logs()
        close_open_layers()
        return super().teardown_databases(old_config, **kwargs)
