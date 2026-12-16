"""日常维护：网络日志分区/清理、广播流水清理、慢请求报表、账本巡检。"""

from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = '执行日常维护（建议由 systemd timer 每日调用）'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='只统计不删除')
        parser.add_argument('--months', type=int, default=3, help='网络日志向后建几个月分区')
        parser.add_argument('--skip-prune', action='store_true', help='跳过日志清理')
        parser.add_argument('--skip-audit', action='store_true', help='跳过账本/慢请求报表')
        parser.add_argument('--skip-awards', action='store_true', help='跳过奖项跨库对账')

    def handle(self, *args, **options):
        dry = bool(options.get('dry_run'))
        if not options.get('skip_prune'):
            self.stdout.write('== 网络日志分区 ==')
            call_command('ensure_network_log_partitions',
                        months=options.get('months', 3), dry_run=dry)
            self.stdout.write('== 网络日志清理 ==')
            call_command('prune_network_logs', days=30, keep=200000, dry_run=dry)
            self.stdout.write('== 广播流水清理 ==')
            call_command('prune_broadcast_events', days=7, keep=100000, dry_run=dry)
            self.stdout.write('== 0 股持仓清理 ==')
            call_command('prune_zero_holdings', days=7, dry_run=dry)
        if not options.get('skip_audit'):
            self.stdout.write('== 账本 drift 巡检 ==')
            call_command('audit_contract_ledger', limit=200)
            self.stdout.write('== 跨库引用巡检 ==')
            call_command('audit_cross_refs', limit=200)
            self.stdout.write('== 慢请求报表 ==')
            call_command('report_slow_requests', hours=24, top=20)
        if not options.get('skip_awards'):
            self.stdout.write('== 奖项跨库对账 ==')
            call_command('reconcile_awards', dry_run=dry)
        self.stdout.write(self.style.SUCCESS('维护任务完成'))
