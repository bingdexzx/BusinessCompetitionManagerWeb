"""BCM 压测工具图形界面（tkinter，标准库无第三方依赖）。

由 loadtest.py 在 --gui（或双击 loadtest.bat）时加载；核心逻辑全部复用 loadtest 模块。
"""

from __future__ import annotations

import math
import os
import queue
import sys
import threading
import traceback
import types
from pathlib import Path

BG = '#eef2f7'
CARD = '#ffffff'
TEXT = '#1f2937'
MUTED = '#6b7280'
ACCENT = '#2563eb'
ACCENT_DARK = '#1d4ed8'
BORDER = '#dbe1ea'


def launch_gui(core, initial_report_dir: str | None = None):
    if sys.platform == 'win32':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except Exception as exc:  # pragma: no cover - 缺少 tk 时退回命令行
        print(f'无法启动图形界面（缺少 tkinter）：{exc}\n请改用命令行参数运行（--help）。')
        return 1
    try:
        app = LoadTestApp(core, tk, ttk, filedialog, messagebox, initial_report_dir)
    except Exception as exc:  # pragma: no cover
        print(f'启动图形界面失败：{exc}\n请改用命令行参数运行（--help）。')
        return 1
    app.mainloop()
    return 0


class GuiReporter:
    """把引擎日志/进度转成队列事件，由主线程安全地更新界面。"""

    def __init__(self, event_queue: queue.Queue):
        self.event_queue = event_queue

    def log(self, message: str = '') -> None:
        self.event_queue.put(('log', str(message)))

    def progress(self, current: float, total: float, detail: str = '', label: str = '压测') -> None:
        self.event_queue.put(('progress', float(current), float(total), str(detail), str(label)))

    def finish_progress(self, detail: str = '') -> None:
        self.event_queue.put(('progress_done', str(detail)))

    def status(self, info: dict) -> None:
        self.event_queue.put(('status', dict(info)))


SAMPLE_PHASES = '渐增:20:0-1,稳态:60:1,突发:10:1.5,回落:20:1-0.3'


def _fmt_num(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f'{value:.3f}'.rstrip('0').rstrip('.')


class LoadTestApp:
    MODES = [
        ('duration', '按时长'),
        ('requests', '按请求数量'),
        ('rps', '固定 RPS（开环）'),
        ('auto', '自动容量探测'),
        ('ws', 'WebSocket 长连接'),
    ]
    THINK_DISTS = [
        ('lognormal', '长尾（贴近真人）'),
        ('uniform', '均匀抖动 ±30%'),
        ('fixed', '固定'),
    ]

    def __init__(self, core, tk, ttk, filedialog, messagebox, initial_report_dir=None):
        self.core = core
        self.tk = tk
        self.ttk = ttk
        self.filedialog = filedialog
        self.messagebox = messagebox
        self.root = tk.Tk()
        self.root.title(f'BCM 压测工具 v{core.VERSION}')
        self.root.geometry('1140x860')
        self.root.minsize(1020, 720)
        self.root.configure(bg=BG)

        self.saved = self._read_saved_config()
        self.event_queue: queue.Queue = queue.Queue()
        self.worker = None
        self.stop_event = None
        self.live_holder: dict = {}
        self.running = False
        self.last_result = None
        self.report_paths = {}
        self._chart_drawn = False
        self._last_series: list = []
        self.phases: list[dict] = []

        self._setup_styles()
        self._build_vars(initial_report_dir)
        self._build_ui()
        self._apply_mode_state()
        self._apply_traffic_state()
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)
        self.root.after(100, self._poll_queue)
        self.root.after(400, self._poll_live)

    # ------------------------------------------------------------ 配置 / 变量
    def _read_saved_config(self) -> dict:
        path = Path(self.core.DEFAULT_CONFIG)
        try:
            return self.core.load_saved_config(path)
        except SystemExit:
            return {}

    def _build_vars(self, initial_report_dir):
        tk = self.tk
        s = self.saved

        def text_or(value, default):
            return str(value) if value not in (None, '') else str(default)

        self.v_base_url = tk.StringVar(value=s.get('base_url') or 'http://127.0.0.1:8000')
        self.v_username = tk.StringVar(value=s.get('username') or '')
        self.v_password = tk.StringVar(value='')
        self.v_cid = tk.StringVar(
            value='' if s.get('cid') in (None, '') else str(s.get('cid')))
        self.v_insecure = tk.BooleanVar(value=bool(s.get('insecure')))
        mode = (s.get('mode') if s.get('mode') in ('duration', 'requests', 'rps', 'auto', 'ws')
                else 'duration')
        self.v_mode = tk.StringVar(value=mode)
        self.v_users = tk.StringVar(
            value=text_or(s.get('users'), 100 if mode == 'auto' else 10))
        self.v_duration = tk.StringVar(value=text_or(s.get('duration'), 30))
        self.v_requests = tk.StringVar(value=text_or(s.get('requests'), 500))
        self.v_rps = tk.StringVar(value=text_or(s.get('rps'), 50))
        self.v_think = tk.StringVar(value=text_or(s.get('think'), 1.0))
        dist = s.get('think_dist') if s.get('think_dist') in ('lognormal', 'uniform', 'fixed') else 'lognormal'
        self.think_labels = {label: key for key, label in self.THINK_DISTS}
        self.think_keys = {key: label for key, label in self.THINK_DISTS}
        self.v_think_dist = tk.StringVar(value=self.think_keys[dist])
        self.v_timeout = tk.StringVar(value=text_or(s.get('timeout'), 60))
        self.v_auto_start = tk.StringVar(value=text_or(s.get('auto_start'), 10))
        self.v_auto_factor = tk.StringVar(value=text_or(s.get('auto_factor'), 2.0))
        self.v_auto_max = tk.StringVar(value=text_or(s.get('auto_max'), 300))
        self.v_auto_step = tk.StringVar(value=text_or(s.get('auto_step_seconds'), 15))
        self.v_slo_p95 = tk.StringVar(
            value='' if s.get('slo_p95') is None else str(s.get('slo_p95')))
        self.v_slo_err = tk.StringVar(value=text_or(s.get('slo_error_rate'), 1.0))
        self.v_auto_confirm = tk.BooleanVar(value=s.get('auto_confirm') is not False)
        self.v_client_procs = tk.StringVar(value=text_or(s.get('client_procs'), 1))
        self.auto_dims = [('rps', '目标 RPS（开环）'), ('users', '并发用户（真实页面流）')]
        self.auto_dim_labels = {label: key for key, label in self.auto_dims}
        self.auto_dim_keys = {key: label for key, label in self.auto_dims}
        saved_dim = s.get('auto_dimension') if s.get('auto_dimension') in ('rps', 'users') else 'rps'
        self.v_auto_dim = tk.StringVar(value=self.auto_dim_keys[saved_dim])
        self.v_auto_refine = tk.StringVar(value=text_or(s.get('auto_refine'), 2))
        self.v_auto_warmup = tk.StringVar(value=text_or(s.get('auto_warmup_seconds'), 2.0))
        self.v_traffic = tk.StringVar(value='weights' if s.get('weights') else 'journeys')
        self.v_weights = tk.StringVar(value=s.get('weights') or '')
        self.v_learn_logs = tk.BooleanVar(value=bool(s.get('learn_logs')))
        self.v_log_days = tk.StringVar(value=text_or(s.get('learn_logs'), 7))
        self.v_log_rows = tk.StringVar(value=text_or(s.get('log_max_rows'), 3000))
        self.v_report_dir = tk.StringVar(value=initial_report_dir or 'reports/loadtest')
        self.v_html = tk.BooleanVar(value=not bool(s.get('no_html')))
        self.v_compare = tk.BooleanVar(value=not bool(s.get('no_compare')))
        self.v_accounts = tk.StringVar(value=s.get('accounts') or '')
        self.v_static_paths = tk.StringVar(value=s.get('static_paths') or '')
        self.v_ws_path = tk.StringVar(value=s.get('ws_path') or '/ws/notifications')
        self.v_writes = tk.BooleanVar(value=bool(s.get('writes')))
        self.v_anonymize = tk.BooleanVar(value=bool(s.get('anonymize')))
        self.v_p_name = tk.StringVar(value='')
        self.v_p_seconds = tk.StringVar(value='')
        self.v_p_from = tk.StringVar(value='0')
        self.v_p_to = tk.StringVar(value='1')
        saved_phases = s.get('phases')
        if isinstance(saved_phases, str) and saved_phases.strip():
            try:
                self.phases = self.core.parse_phases(saved_phases)
            except ValueError:
                self.phases = []

    # ------------------------------------------------------------ 界面搭建
    def _setup_styles(self):
        style = self.ttk.Style(self.root)
        try:
            if 'clam' in style.theme_names():
                style.theme_use('clam')
        except Exception:
            pass
        base_font = ('Microsoft YaHei UI', 9)
        bold_font = ('Microsoft YaHei UI', 9, 'bold')
        self.root.option_add('*Font', base_font)
        style.configure('.', font=base_font, background=BG, foreground=TEXT)
        style.configure('TFrame', background=BG)
        style.configure('Card.TFrame', background=CARD)
        style.configure('TLabel', background=BG, foreground=TEXT)
        style.configure('Card.TLabel', background=CARD, foreground=TEXT)
        style.configure('Muted.TLabel', background=CARD, foreground=MUTED)
        style.configure('Card.TLabelframe', background=CARD, bordercolor=BORDER,
                        relief='solid', borderwidth=1, padding=10)
        style.configure('Card.TLabelframe.Label', background=CARD, foreground=TEXT,
                        font=bold_font)
        style.configure('Card.TRadiobutton', background=CARD, foreground=TEXT)
        style.map('Card.TRadiobutton', background=[('active', CARD)])
        style.configure('Card.TCheckbutton', background=CARD, foreground=TEXT)
        style.map('Card.TCheckbutton', background=[('active', CARD)])
        style.configure('TNotebook', background=BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
        style.configure('TNotebook.Tab', padding=(16, 8), font=bold_font,
                        background='#dde4ee', foreground='#475569')
        style.map('TNotebook.Tab',
                  background=[('selected', CARD), ('active', '#e8eef7')],
                  foreground=[('selected', ACCENT), ('!selected', '#475569')])
        style.configure('Primary.TButton', background=ACCENT, foreground='#ffffff',
                        font=bold_font, padding=(16, 6), borderwidth=0)
        style.map('Primary.TButton',
                  background=[('disabled', '#9dbaf3'), ('active', ACCENT_DARK)],
                  foreground=[('disabled', '#eff6ff'), ('pressed', '#ffffff')])
        style.configure('TButton', padding=(10, 5))
        style.configure('TEntry', fieldbackground='#ffffff', padding=3)
        style.configure('TCombobox', fieldbackground='#ffffff', padding=3)
        style.configure('TProgressbar', troughcolor='#e2e8f0', background=ACCENT)
        style.configure('Treeview', rowheight=24, font=base_font,
                        background='#ffffff', fieldbackground='#ffffff')

    def _build_ui(self):
        tk, ttk = self.tk, self.ttk
        root = self.root
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        outer = ttk.Frame(root, padding=(14, 12, 14, 10))
        outer.grid(row=0, column=0, sticky='nsew')
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)

        header = tk.Frame(outer, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        header.grid(row=0, column=0, sticky='ew', pady=(0, 10))
        header.columnconfigure(0, weight=1)
        tk.Label(header, text='BCM 压测工具', bg=CARD, fg=TEXT,
                 font=('Microsoft YaHei UI', 15, 'bold')).grid(
            row=0, column=0, sticky='w', padx=14, pady=(8, 0))
        tk.Label(header, text='页面行为流 · 自动容量探测与复测 · 日志画像/分析 · 多进程 · WebSocket',
                 bg=CARD, fg=MUTED, font=('Microsoft YaHei UI', 9)).grid(
            row=1, column=0, sticky='w', padx=14, pady=(0, 8))
        tk.Label(header, text=f'v{self.core.VERSION}', bg=CARD, fg=ACCENT,
                 font=('Microsoft YaHei UI', 10, 'bold')).grid(
            row=0, column=1, rowspan=2, sticky='e', padx=14)

        notebook = ttk.Notebook(outer)
        notebook.grid(row=1, column=0, sticky='ew')
        self.notebook = notebook
        tab1 = ttk.Frame(notebook, padding=12, style='Card.TFrame')
        tab2 = ttk.Frame(notebook, padding=12, style='Card.TFrame')
        tab3 = ttk.Frame(notebook, padding=12, style='Card.TFrame')
        tab4 = ttk.Frame(notebook, padding=12, style='Card.TFrame')
        notebook.add(tab1, text=' ① 连接与负载 ')
        notebook.add(tab2, text=' ② 流量与阶段 ')
        notebook.add(tab3, text=' ③ 容量探测 ')
        notebook.add(tab4, text=' ④ 高级与输出 ')
        self._build_tab_connection(tab1)
        self._build_tab_traffic(tab2)
        self._build_tab_auto(tab3)
        self._build_tab_advanced(tab4)

        controls = ttk.Frame(outer)
        controls.grid(row=2, column=0, sticky='nsew')
        controls.columnconfigure(0, weight=1)
        controls.rowconfigure(2, weight=1)
        btn_row = ttk.Frame(controls)
        btn_row.grid(row=0, column=0, sticky='ew', pady=(12, 6))
        self.btn_start = ttk.Button(btn_row, text='开始压测', command=self._start,
                                    style='Primary.TButton')
        self.btn_start.pack(side='left')
        self.btn_stop = ttk.Button(btn_row, text='停止', command=self._stop, state='disabled')
        self.btn_stop.pack(side='left', padx=(8, 0))
        self.btn_analyze = ttk.Button(btn_row, text='分析网络日志', command=self._start_analysis)
        self.btn_analyze.pack(side='left', padx=(8, 0))
        self.btn_from_analysis = ttk.Button(
            btn_row, text='载入分析建议…', command=self._load_analysis_suggestion)
        self.btn_from_analysis.pack(side='left', padx=(8, 0))
        self.btn_open = ttk.Button(btn_row, text='打开报告', command=self._open_report,
                                   state='disabled')
        self.btn_open.pack(side='left', padx=(8, 0))
        self.lbl_status = ttk.Label(btn_row, text='填写参数后点击「开始压测」',
                                    foreground='#475569')
        self.lbl_status.pack(side='left', padx=(16, 0))
        self.progress = ttk.Progressbar(controls, mode='determinate', maximum=100, value=0)
        self.progress.grid(row=1, column=0, sticky='ew', pady=(0, 8))

        bottom = ttk.Frame(controls)
        bottom.grid(row=2, column=0, sticky='nsew')
        bottom.columnconfigure(0, weight=2, uniform='bottom')
        bottom.columnconfigure(1, weight=3, uniform='bottom')
        bottom.rowconfigure(0, weight=1)
        chart_card = tk.Frame(bottom, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        chart_card.grid(row=0, column=0, sticky='nsew', padx=(0, 8))
        chart_card.columnconfigure(0, weight=1)
        chart_card.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(chart_card, width=360, height=140, bg=CARD, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky='nsew')
        self.canvas.bind('<Configure>', self._on_canvas_configure)
        log_card = tk.Frame(bottom, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        log_card.grid(row=0, column=1, sticky='nsew')
        log_card.columnconfigure(0, weight=1)
        log_card.rowconfigure(0, weight=1)
        self.log_text = tk.Text(
            log_card, width=30, height=6, state='disabled', wrap='word',
            font=('Consolas', 9), bg='#fbfcfe', fg=TEXT, relief='flat', padx=8, pady=6)
        self.log_text.grid(row=0, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(log_card, orient='vertical', command=self.log_text.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        self.log_text.configure(yscrollcommand=scroll.set)
        self._refresh_phase_tree()
        self._reset_chart()

    def _build_tab_connection(self, tab):
        tk, ttk = self.tk, self.ttk
        tab.columnconfigure(0, weight=1)
        conn = ttk.LabelFrame(tab, text='连接', style='Card.TLabelframe')
        conn.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        for col, weight in ((1, 3), (3, 2), (5, 1)):
            conn.columnconfigure(col, weight=weight)
        ttk.Label(conn, text='目标网址', style='Card.TLabel').grid(
            row=0, column=0, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(conn, textvariable=self.v_base_url).grid(
            row=0, column=1, columnspan=4, sticky='ew', padx=(0, 10), pady=(0, 7))
        ttk.Checkbutton(conn, text='忽略 HTTPS 证书', variable=self.v_insecure,
                        style='Card.TCheckbutton').grid(row=0, column=5, sticky='e', pady=(0, 7))
        ttk.Label(conn, text='账号', style='Card.TLabel').grid(
            row=1, column=0, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(conn, textvariable=self.v_username).grid(
            row=1, column=1, sticky='ew', padx=(0, 10), pady=(0, 7))
        ttk.Label(conn, text='密码', style='Card.TLabel').grid(
            row=1, column=2, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(conn, textvariable=self.v_password, show='*').grid(
            row=1, column=3, sticky='ew', padx=(0, 10), pady=(0, 7))
        ttk.Label(conn, text='比赛 ID', style='Card.TLabel').grid(
            row=1, column=4, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(conn, textvariable=self.v_cid, width=8).grid(
            row=1, column=5, sticky='w', pady=(0, 7))
        ttk.Label(conn, text='超时(秒)', style='Card.TLabel').grid(
            row=2, column=0, sticky='w', padx=(0, 8))
        ttk.Entry(conn, textvariable=self.v_timeout, width=7).grid(row=2, column=1, sticky='w')
        ttk.Label(conn, text='密码仅本次使用、不保存；比赛 ID 留空自动挑选；超时默认 60 秒',
                  style='Muted.TLabel').grid(row=2, column=2, columnspan=4, sticky='w', padx=(10, 0))

        mode_frame = ttk.LabelFrame(tab, text='模式与负载', style='Card.TLabelframe')
        mode_frame.grid(row=1, column=0, sticky='ew')
        mode_frame.columnconfigure(0, weight=1)
        radios = ttk.Frame(mode_frame, style='Card.TFrame')
        radios.grid(row=0, column=0, sticky='w')
        for key, label in self.MODES:
            ttk.Radiobutton(radios, text=label, value=key, variable=self.v_mode,
                            command=self._apply_mode_state,
                            style='Card.TRadiobutton').pack(side='left', padx=(0, 14))
        fields = ttk.Frame(mode_frame, style='Card.TFrame')
        fields.grid(row=1, column=0, sticky='ew', pady=(10, 0))
        row1 = ttk.Frame(fields, style='Card.TFrame')
        row1.pack(fill='x', pady=(0, 6))
        self.e_users = self._labeled_entry(row1, '并发用户 / 自动上限', self.v_users, 8)
        self.e_duration = self._labeled_entry(row1, '持续秒数', self.v_duration, 7)
        self.e_requests = self._labeled_entry(row1, '请求总数', self.v_requests, 8)
        self.e_rps = self._labeled_entry(row1, '目标 RPS', self.v_rps, 7)
        row2 = ttk.Frame(fields, style='Card.TFrame')
        row2.pack(fill='x')
        self.e_think = self._labeled_entry(row2, '思考均值(秒)', self.v_think, 6)
        dist_wrap = ttk.Frame(row2, style='Card.TFrame')
        dist_wrap.pack(side='left', padx=(0, 14))
        ttk.Label(dist_wrap, text='思考分布', style='Card.TLabel').pack(side='left', padx=(0, 5))
        self.cb_think_dist = ttk.Combobox(
            dist_wrap, textvariable=self.v_think_dist, state='readonly', width=16,
            values=[label for _, label in self.THINK_DISTS])
        self.cb_think_dist.pack(side='left')
        self.e_client_procs = self._labeled_entry(row2, '发压进程', self.v_client_procs, 4)
        ttk.Label(row2, text='（rps / auto 生效；WS 模式并发用户=连接数）',
                  style='Muted.TLabel').pack(side='left', padx=(4, 0))

    def _build_tab_traffic(self, tab):
        tk, ttk = self.tk, self.ttk
        tab.columnconfigure(0, weight=1)
        traffic = ttk.LabelFrame(tab, text='流量与节奏', style='Card.TLabelframe')
        traffic.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        traffic.columnconfigure(2, weight=1)
        ttk.Radiobutton(traffic, text='页面行为流（真实，推荐）', value='journeys',
                        variable=self.v_traffic, command=self._apply_traffic_state,
                        style='Card.TRadiobutton').grid(row=0, column=0, sticky='w', padx=(0, 12))
        ttk.Radiobutton(traffic, text='接口权重文件', value='weights',
                        variable=self.v_traffic, command=self._apply_traffic_state,
                        style='Card.TRadiobutton').grid(row=0, column=1, sticky='w', padx=(0, 8))
        self.e_weights = ttk.Entry(traffic, textvariable=self.v_weights)
        self.e_weights.grid(row=0, column=2, sticky='ew', padx=(0, 6))
        self.btn_weights = ttk.Button(traffic, text='浏览…', command=self._browse_weights)
        self.btn_weights.grid(row=0, column=3, sticky='e')
        log_row = ttk.Frame(traffic, style='Card.TFrame')
        log_row.grid(row=1, column=0, columnspan=4, sticky='w', pady=(10, 0))
        self.cb_learn = ttk.Checkbutton(
            log_row, text='从网络日志学习真实流量（近', variable=self.v_learn_logs,
            command=self._apply_traffic_state, style='Card.TCheckbutton')
        self.cb_learn.pack(side='left')
        self.e_log_days = ttk.Entry(log_row, textvariable=self.v_log_days, width=5)
        self.e_log_days.pack(side='left', padx=6)
        ttk.Label(log_row, text='天，最多', style='Card.TLabel').pack(side='left')
        self.e_log_rows = ttk.Entry(log_row, textvariable=self.v_log_rows, width=7)
        self.e_log_rows.pack(side='left', padx=6)
        ttk.Label(log_row, text='条）', style='Card.TLabel').pack(side='left')
        ttk.Label(traffic, text='勾选学习 = 按浏览器访问占比重排接口权重；「分析网络日志」= 生成分析报告（天数/行数共用）',
                  style='Muted.TLabel', wraplength=980, justify='left').grid(
            row=2, column=0, columnspan=4, sticky='w', pady=(6, 0))

        phase_frame = ttk.LabelFrame(
            tab, text='多阶段压力曲线（可选，仅按时长 / 固定 RPS 模式生效）', style='Card.TLabelframe')
        phase_frame.grid(row=1, column=0, sticky='ew')
        phase_frame.columnconfigure(0, weight=1)
        self.phase_tree = ttk.Treeview(
            phase_frame, columns=('name', 'seconds', 'from', 'to'), show='headings', height=3)
        for col, text, width in (
                ('name', '阶段', 170), ('seconds', '秒数', 80),
                ('from', '起始倍率', 90), ('to', '结束倍率', 90)):
            self.phase_tree.heading(col, text=text)
            self.phase_tree.column(col, width=width, anchor='center' if col != 'name' else 'w')
        self.phase_tree.grid(row=0, column=0, sticky='ew', padx=(0, 8))
        phase_btns = ttk.Frame(phase_frame, style='Card.TFrame')
        phase_btns.grid(row=0, column=1, sticky='n')
        self.btn_phase_del = ttk.Button(phase_btns, text='删除选中', command=self._delete_phase)
        self.btn_phase_del.pack(fill='x', pady=(0, 4))
        self.btn_phase_sample = ttk.Button(phase_btns, text='填入示例', command=self._sample_phases)
        self.btn_phase_sample.pack(fill='x')
        phase_add = ttk.Frame(phase_frame, style='Card.TFrame')
        phase_add.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        ttk.Label(phase_add, text='名称', style='Card.TLabel').pack(side='left')
        self.e_p_name = ttk.Entry(phase_add, textvariable=self.v_p_name, width=12)
        self.e_p_name.pack(side='left', padx=(4, 10))
        ttk.Label(phase_add, text='秒数', style='Card.TLabel').pack(side='left')
        self.e_p_seconds = ttk.Entry(phase_add, textvariable=self.v_p_seconds, width=7)
        self.e_p_seconds.pack(side='left', padx=(4, 10))
        ttk.Label(phase_add, text='起始倍率', style='Card.TLabel').pack(side='left')
        self.e_p_from = ttk.Entry(phase_add, textvariable=self.v_p_from, width=6)
        self.e_p_from.pack(side='left', padx=(4, 10))
        ttk.Label(phase_add, text='结束倍率', style='Card.TLabel').pack(side='left')
        self.e_p_to = ttk.Entry(phase_add, textvariable=self.v_p_to, width=6)
        self.e_p_to.pack(side='left', padx=(4, 10))
        self.btn_phase_add = ttk.Button(phase_add, text='添加阶段', command=self._add_phase)
        self.btn_phase_add.pack(side='left')
        self.phase_input_widgets = [
            self.e_p_name, self.e_p_seconds, self.e_p_from, self.e_p_to, self.btn_phase_add]
        self.lbl_phase_note = ttk.Label(phase_frame, text='', style='Muted.TLabel')
        self.lbl_phase_note.grid(row=2, column=0, columnspan=2, sticky='w', pady=(6, 0))

    def _build_tab_auto(self, tab):
        tk, ttk = self.tk, self.ttk
        tab.columnconfigure(0, weight=1)
        auto_frame = ttk.LabelFrame(
            tab, text='自动容量探测（预热 → 逐档升压粗扫 → 临界细化 → 上限复测）',
            style='Card.TLabelframe')
        auto_frame.grid(row=0, column=0, sticky='ew')
        auto_frame.columnconfigure(0, weight=1)
        dim_row = ttk.Frame(auto_frame, style='Card.TFrame')
        dim_row.grid(row=0, column=0, sticky='w', pady=(0, 10))
        ttk.Label(dim_row, text='加压方式', style='Card.TLabel').pack(side='left', padx=(0, 6))
        self.cb_auto_dim = ttk.Combobox(
            dim_row, textvariable=self.v_auto_dim, state='readonly', width=22,
            values=[label for _, label in self.auto_dims])
        self.cb_auto_dim.pack(side='left')
        self.cb_auto_confirm = ttk.Checkbutton(
            dim_row, text='上限档复测确认', variable=self.v_auto_confirm,
            style='Card.TCheckbutton')
        self.cb_auto_confirm.pack(side='left', padx=(16, 0))
        grid = ttk.Frame(auto_frame, style='Card.TFrame')
        grid.grid(row=1, column=0, sticky='ew')
        self.auto_entries = []
        specs = (
            ('起始档位', self.v_auto_start, 7), ('每档倍率', self.v_auto_factor, 7),
            ('最高档位', self.v_auto_max, 7), ('每档秒数', self.v_auto_step, 7),
            ('细化次数', self.v_auto_refine, 6), ('预热秒数', self.v_auto_warmup, 6),
            ('P95阈值(空=自动)', self.v_slo_p95, 8), ('错误率阈值(%)', self.v_slo_err, 7),
        )
        for index, (label, var, width) in enumerate(specs):
            entry = self._grid_labeled_entry(grid, label, var, width, index // 4, index % 4)
            self.auto_entries.append(entry)
        ttk.Label(auto_frame, style='Muted.TLabel', wraplength=980, justify='left',
                  text='加压方式=目标 RPS：上方「并发用户」作 worker 上限；加压方式=并发用户：'
                       '按上方并发/思考时间跑真实页面行为流，起始/最高档位即用户数；'
                       'P95 阈值留空则按基线 P95×3（≥200ms）自动推导').grid(
            row=2, column=0, sticky='w', pady=(8, 0))

    def _build_tab_advanced(self, tab):
        tk, ttk = self.tk, self.ttk
        tab.columnconfigure(0, weight=1)
        adv = ttk.LabelFrame(tab, text='多账号 / 静态资源 / WebSocket / 写路径',
                             style='Card.TLabelframe')
        adv.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        adv.columnconfigure(1, weight=1)
        ttk.Label(adv, text='账号池文件', style='Card.TLabel').grid(
            row=0, column=0, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(adv, textvariable=self.v_accounts).grid(
            row=0, column=1, sticky='ew', padx=(0, 6), pady=(0, 7))
        ttk.Button(adv, text='浏览…', command=self._browse_accounts).grid(
            row=0, column=2, sticky='e', pady=(0, 7))
        ttk.Label(adv, text='静态资源路径', style='Card.TLabel').grid(
            row=1, column=0, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(adv, textvariable=self.v_static_paths).grid(
            row=1, column=1, columnspan=2, sticky='ew', pady=(0, 7))
        ttk.Label(adv, text='WS 路径', style='Card.TLabel').grid(
            row=2, column=0, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(adv, textvariable=self.v_ws_path, width=36).grid(
            row=2, column=1, sticky='w', pady=(0, 7))
        ttk.Label(adv, text='/ws/notifications（WebSocket 模式）', style='Muted.TLabel').grid(
            row=2, column=2, sticky='w', pady=(0, 7))
        opts = ttk.Frame(adv, style='Card.TFrame')
        opts.grid(row=3, column=0, columnspan=3, sticky='w', pady=(2, 0))
        ttk.Checkbutton(opts, text='开启写路径（股票资金账户 CRUD，自动清理）',
                        variable=self.v_writes, style='Card.TCheckbutton').pack(
            side='left', padx=(0, 18))
        ttk.Checkbutton(opts, text='报告匿名化（隐藏账号/用户名）', variable=self.v_anonymize,
                        style='Card.TCheckbutton').pack(side='left')

        output = ttk.LabelFrame(tab, text='输出与报告', style='Card.TLabelframe')
        output.grid(row=1, column=0, sticky='ew')
        output.columnconfigure(1, weight=1)
        ttk.Label(output, text='报告目录', style='Card.TLabel').grid(
            row=0, column=0, sticky='w', padx=(0, 8), pady=(0, 7))
        ttk.Entry(output, textvariable=self.v_report_dir).grid(
            row=0, column=1, sticky='ew', pady=(0, 7))
        ttk.Button(output, text='浏览…', command=self._browse_report_dir).grid(
            row=0, column=2, padx=(6, 0), pady=(0, 7))
        checks = ttk.Frame(output, style='Card.TFrame')
        checks.grid(row=1, column=0, columnspan=3, sticky='w')
        ttk.Checkbutton(checks, text='生成 HTML 报告', variable=self.v_html,
                        style='Card.TCheckbutton').pack(side='left', padx=(0, 18))
        ttk.Checkbutton(checks, text='与上次同模式报告对比', variable=self.v_compare,
                        style='Card.TCheckbutton').pack(side='left')

    def _labeled_entry(self, parent, label, var, width):
        wrap = self.ttk.Frame(parent, style='Card.TFrame')
        wrap.pack(side='left', padx=(0, 14))
        self.ttk.Label(wrap, text=label, style='Card.TLabel').pack(side='left', padx=(0, 5))
        entry = self.ttk.Entry(wrap, textvariable=var, width=width)
        entry.pack(side='left')
        return entry

    def _grid_labeled_entry(self, parent, label, var, width, row, col):
        wrap = self.ttk.Frame(parent, style='Card.TFrame')
        wrap.grid(row=row, column=col, sticky='w', padx=(0, 20), pady=(0, 8))
        self.ttk.Label(wrap, text=label, style='Card.TLabel').pack(side='left', padx=(0, 5))
        entry = self.ttk.Entry(wrap, textvariable=var, width=width)
        entry.pack(side='left')
        return entry

    @staticmethod
    def _set_enabled(widget, enabled: bool):
        try:
            widget.configure(state='normal' if enabled else 'disabled')
        except Exception:
            pass

    # ------------------------------------------------------------ 状态切换
    def _apply_mode_state(self, *args):
        mode = self.v_mode.get()
        auto = mode == 'auto'
        has_phases = bool(self.phases)
        phases_ok = mode in ('duration', 'rps')
        self._set_enabled(self.e_duration, mode in ('duration', 'rps', 'ws') and not has_phases)
        self._set_enabled(self.e_requests, mode == 'requests')
        self._set_enabled(self.e_rps, mode == 'rps')
        think_ok = mode in ('duration', 'requests')
        self._set_enabled(self.e_think, think_ok)
        try:
            self.cb_think_dist.configure(state='readonly' if think_ok else 'disabled')
        except Exception:
            pass
        for entry in self.auto_entries:
            self._set_enabled(entry, auto)
        self._set_enabled(self.e_client_procs, mode in ('rps', 'auto'))
        try:
            self.cb_auto_dim.configure(state='readonly' if auto else 'disabled')
        except Exception:
            pass
        phase_state = phases_ok
        for widget in self.phase_input_widgets:
            self._set_enabled(widget, phase_state)
        self._set_enabled(self.btn_phase_del, phase_state)
        self._set_enabled(self.btn_phase_sample, phase_state)
        if not phases_ok:
            self.lbl_phase_note.configure(text='当前模式不使用阶段曲线（仅按时长 / 固定 RPS 模式生效）')
        elif has_phases:
            total = sum(float(p['seconds']) for p in self.phases)
            self.lbl_phase_note.configure(
                text=f'已设置 {len(self.phases)} 个阶段，总时长 {_fmt_num(total)}s（持续秒数不生效）')
        else:
            self.lbl_phase_note.configure(
                text='未设置阶段：按「持续秒数」稳态压测；倍率相对基准并发 / 基准 RPS（如 0-1 渐增）')

    def _apply_traffic_state(self, *args):
        weights_mode = self.v_traffic.get() == 'weights'
        self._set_enabled(self.e_weights, weights_mode)
        self._set_enabled(self.btn_weights, weights_mode)
        try:
            self.cb_learn.configure(state='disabled' if weights_mode else 'normal')
        except Exception:
            pass
        learn_on = (not weights_mode) and bool(self.v_learn_logs.get())
        self._set_enabled(self.e_log_days, True)
        self._set_enabled(self.e_log_rows, True)

    # ------------------------------------------------------------ 阶段编辑
    def _refresh_phase_tree(self):
        tree = self.phase_tree
        for item in tree.get_children():
            tree.delete(item)
        for phase in self.phases:
            tree.insert('', 'end', values=(
                phase['name'], _fmt_num(float(phase['seconds'])),
                _fmt_num(float(phase['from'])), _fmt_num(float(phase['to']))))

    def _add_phase(self):
        name = self.v_p_name.get().strip() or f'阶段{len(self.phases) + 1}'
        raw_seconds = self.v_p_seconds.get().strip()
        try:
            seconds = float(raw_seconds)
            if seconds <= 0:
                raise ValueError
        except ValueError:
            self.messagebox.showwarning('参数有误', '阶段秒数必须是大于 0 的数字')
            return
        try:
            start = float(self.v_p_from.get().strip() or 0)
            end = float(self.v_p_to.get().strip() or start)
            if start < 0 or end < 0:
                raise ValueError
        except ValueError:
            self.messagebox.showwarning('参数有误', '起始/结束倍率必须是非负数字')
            return
        self.phases.append({'name': name, 'seconds': seconds, 'from': start, 'to': end})
        self.v_p_name.set('')
        self.v_p_seconds.set('')
        self.v_p_from.set('0')
        self.v_p_to.set('1')
        self._refresh_phase_tree()
        self._apply_mode_state()

    def _delete_phase(self):
        selection = self.phase_tree.selection()
        if not selection:
            return
        rows = list(self.phase_tree.get_children())
        indexes = sorted((rows.index(item) for item in selection), reverse=True)
        for index in indexes:
            if 0 <= index < len(self.phases):
                self.phases.pop(index)
        self._refresh_phase_tree()
        self._apply_mode_state()

    def _sample_phases(self):
        try:
            self.phases = self.core.parse_phases(SAMPLE_PHASES)
        except ValueError as exc:
            self.messagebox.showerror('示例无效', str(exc))
            return
        self._refresh_phase_tree()
        self._apply_mode_state()

    # ------------------------------------------------------------ 文件选择
    def _browse_weights(self):
        path = self.filedialog.askopenfilename(
            title='选择接口权重 JSON', filetypes=[('JSON 文件', '*.json'), ('所有文件', '*.*')])
        if path:
            self.v_weights.set(path)
            self.v_traffic.set('weights')
            self._apply_traffic_state()

    def _browse_report_dir(self):
        path = self.filedialog.askdirectory(
            title='选择报告目录', initialdir=self.v_report_dir.get() or '.')
        if path:
            self.v_report_dir.set(path)

    def _browse_accounts(self):
        path = self.filedialog.askopenfilename(
            title='选择账号池 JSON', filetypes=[('JSON 文件', '*.json'), ('所有文件', '*.*')])
        if path:
            self.v_accounts.set(path)

    # ------------------------------------------------------------ 开始 / 停止
    def _collect_args(self) -> types.SimpleNamespace:
        def num(var, label, cast=float, allow_empty=False):
            raw = var.get().strip()
            if raw == '':
                if allow_empty:
                    return None
                raise ValueError(f'「{label}」不能为空')
            try:
                return cast(raw)
            except ValueError:
                raise ValueError(f'「{label}」必须是数字：{raw}') from None

        mode = self.v_mode.get()
        base_url = self.v_base_url.get().strip()
        username = self.v_username.get().strip()
        password = self.v_password.get()
        if not base_url or not username or not password:
            raise ValueError('目标网址、账号、密码都必须填写')
        cid_raw = self.v_cid.get().strip()
        cid = None
        if cid_raw:
            try:
                cid = int(cid_raw)
            except ValueError:
                raise ValueError('「比赛 ID」必须是整数（或留空自动选择）') from None
        phases_spec = None
        if self.phases and mode in ('duration', 'rps'):
            phases_spec = self.core.format_phase_spec(self.phases)
        weights = self.v_weights.get().strip() if self.v_traffic.get() == 'weights' else ''
        if self.v_traffic.get() == 'weights' and not weights:
            raise ValueError('选择了「接口权重文件」但还没有选择文件')
        learn_days = None
        if self.v_traffic.get() != 'weights' and self.v_learn_logs.get():
            learn_days = num(self.v_log_days, '学习日志天数', int)
        args = types.SimpleNamespace(
            base_url=base_url,
            username=username,
            password=password,
            cid=cid,
            insecure=bool(self.v_insecure.get()),
            mode=mode,
            users=num(self.v_users, '并发用户', int),
            duration=num(self.v_duration, '持续秒数', float, allow_empty=True),
            requests=num(self.v_requests, '请求总数', int) if mode == 'requests' else None,
            rps=num(self.v_rps, '目标 RPS', float) if mode == 'rps' else None,
            think=num(self.v_think, '思考均值', float),
            think_dist=self.think_labels.get(self.v_think_dist.get(), 'lognormal'),
            timeout=num(self.v_timeout, '单请求超时', float),
            phases=phases_spec,
            weights=weights or None,
            journeys=None,
            profile=None,
            learn_logs=learn_days,
            log_max_rows=num(self.v_log_rows, '日志采样行数', int) if learn_days else 3000,
            profile_out=None,
            auto_start=num(self.v_auto_start, '起始 RPS', float),
            auto_factor=num(self.v_auto_factor, '每档倍率', float),
            auto_max=num(self.v_auto_max, '最高 RPS', float),
            auto_step_seconds=num(self.v_auto_step, '每档秒数', float),
            slo_p95=num(self.v_slo_p95, 'P95 阈值', float, allow_empty=True),
            slo_error_rate=num(self.v_slo_err, '错误率阈值', float),
            auto_dimension=self.auto_dim_labels.get(self.v_auto_dim.get(), 'rps'),
            auto_refine=num(self.v_auto_refine, '细化次数', int),
            auto_warmup_seconds=num(self.v_auto_warmup, '预热秒数', float),
            auto_confirm=bool(self.v_auto_confirm.get()),
            auto_baseline_seconds=2.0,
            client_procs=num(self.v_client_procs, '发压进程', int),
            accounts=self.v_accounts.get().strip() or None,
            static_paths=self.v_static_paths.get().strip() or None,
            ws_path=self.v_ws_path.get().strip() or '/ws/notifications',
            ws_url=None,
            writes=bool(self.v_writes.get()),
            write_ratio=0.1,
            anonymize=bool(self.v_anonymize.get()),
            baseline=None,
            no_compare=not bool(self.v_compare.get()),
            report_dir=self.v_report_dir.get().strip() or 'reports/loadtest',
            no_html=not bool(self.v_html.get()),
            fail_on_error=False,
            yes=True,
            no_save=True,
        )
        return args

    def _start(self):
        if self.running:
            return
        try:
            args = self._collect_args()
        except ValueError as exc:
            self.messagebox.showerror('参数有误', str(exc))
            return
        error = self.core.validate_args(args)
        if error:
            self.messagebox.showerror('参数有误', error)
            return
        try:
            self.core.save_run_config(
                args, self.core.DEFAULT_CONFIG, log=self._append_log, merge=True)
        except Exception:
            pass
        self._clear_log()
        self._append_log(f'目标：{args.base_url}　账号：{args.username}')
        for line in self.core.describe_plan(args):
            self._append_log(line)

        self.running = True
        self.live_holder = {}
        self.last_result = None
        self.report_paths = {}
        self.stop_event = threading.Event()
        self.btn_start.configure(state='disabled')
        self.btn_stop.configure(state='normal')
        self.btn_open.configure(state='disabled')
        self.btn_analyze.configure(state='disabled')
        self.progress.configure(value=0, maximum=100)
        self.lbl_status.configure(text='准备中…')
        self._reset_chart()
        run_queue: queue.Queue = queue.Queue()
        self.event_queue = run_queue

        def worker():
            reporter = GuiReporter(run_queue)
            try:
                session = self.core.prepare_session(args, reporter, self.stop_event)
                if self.stop_event.is_set():
                    run_queue.put(('done', {'cancelled': True}))
                    return
                result = self.core.run_loadtest(
                    session, args, reporter, self.stop_event, self.live_holder)
                info = self.core.finalize_run(session, args, result, reporter)
                run_queue.put(('done', info))
            except SystemExit as exc:
                run_queue.put(('error', str(exc) or '已终止'))
            except Exception:
                run_queue.put(('error', traceback.format_exc()))

        self.worker = threading.Thread(target=worker, daemon=True)
        self.worker.start()

    def _start_analysis(self):
        """智能分析网络日志（复用连接区与流量区的天数/采样行数/报告目录设置）。"""
        if self.running:
            return
        base_url = self.v_base_url.get().strip()
        username = self.v_username.get().strip()
        password = self.v_password.get()
        if not base_url or not username or not password:
            self.messagebox.showerror('参数有误', '目标网址、账号、密码都必须填写')
            return
        try:
            days = int(self.v_log_days.get().strip() or 7)
            max_rows = int(self.v_log_rows.get().strip() or 3000)
            timeout = float(self.v_timeout.get().strip() or 60)
            cid_raw = self.v_cid.get().strip()
            cid = int(cid_raw) if cid_raw else None
        except ValueError:
            self.messagebox.showerror('参数有误', '日志天数 / 采样行数 / 超时 / 比赛 ID 必须是数字')
            return
        if days < 1 or max_rows < 20:
            self.messagebox.showerror('参数有误', '日志天数需 ≥ 1，采样行数需 ≥ 20')
            return
        args = types.SimpleNamespace(
            base_url=base_url, username=username, password=password, cid=cid,
            insecure=bool(self.v_insecure.get()), timeout=timeout,
            analyze_logs=days, analyze_max_rows=max_rows, slow_threshold_ms=1000.0,
            analyze_sample='uniform',
            anonymize=bool(self.v_anonymize.get()),
            report_dir=self.v_report_dir.get().strip() or 'reports/loadtest',
            no_html=not bool(self.v_html.get()))
        self._clear_log()
        self._append_log(
            f'开始分析近 {days} 天网络日志（目标 {base_url}，最多 {max_rows} 条）…')
        self.running = True
        self.last_result = None
        self.report_paths = {}
        self.stop_event = threading.Event()
        self.btn_start.configure(state='disabled')
        self.btn_analyze.configure(state='disabled')
        self.btn_stop.configure(state='normal')
        self.btn_open.configure(state='disabled')
        self.progress.configure(value=0, maximum=100)
        self.lbl_status.configure(text='日志分析中…')
        self._reset_chart()
        run_queue: queue.Queue = queue.Queue()
        self.event_queue = run_queue

        def worker():
            reporter = GuiReporter(run_queue)
            try:
                info = self.core.run_log_analysis(args, reporter, self.stop_event)
                run_queue.put(('done', info))
            except SystemExit as exc:
                message = str(exc) or '已终止'
                if message == '已取消分析':
                    run_queue.put(('done', {'cancelled': True}))
                else:
                    run_queue.put(('error', message))
            except Exception:
                run_queue.put(('error', traceback.format_exc()))

        self.worker = threading.Thread(target=worker, daemon=True)
        self.worker.start()

    def _stop(self):
        if not self.running or self.stop_event is None:
            return
        self.stop_event.set()
        self.btn_stop.configure(state='disabled')
        self.lbl_status.configure(text='正在停止（等待在途请求结束）…')
        self._append_log('正在停止…')

    # ------------------------------------------------------------ 队列 / 界面刷新
    def _poll_queue(self):
        try:
            while True:
                event = self.event_queue.get_nowait()
                kind = event[0]
                if kind == 'log':
                    self._append_log(event[1])
                elif kind == 'progress':
                    _, current, total, detail, label = event
                    if total > 0:
                        self.progress.configure(maximum=total, value=min(current, total))
                    self.lbl_status.configure(text=f'{label}：{detail}')
                elif kind == 'progress_done':
                    if event[1]:
                        self.lbl_status.configure(text=event[1])
                elif kind == 'status':
                    pass
                elif kind == 'done':
                    self._on_done(event[1])
                elif kind == 'error':
                    self._on_error(event[1])
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _load_analysis_suggestion(self):
        """从 logs_analysis_*.json 载入峰值 QPS / P95 建议，填入自动容量探测参数。"""
        if self.running:
            return
        path = self.filedialog.askopenfilename(
            title='选择日志分析报告（logs_analysis_*.json）',
            filetypes=[('JSON 文件', '*.json'), ('所有文件', '*.*')])
        if not path:
            return
        data = self.core.load_analysis_json(path)
        if not data:
            self.messagebox.showerror('报告不可用', '不是有效的 logs_analysis_*.json 分析报告')
            return
        analysis = data.get('analysis') or {}
        cfg = data.get('config') or {}
        ov = analysis.get('overview') or {}
        latency = analysis.get('latency') or {}
        peak = ov.get('peak_minute') or {}
        if cfg.get('base_url'):
            self.v_base_url.set(str(cfg['base_url']))
        if cfg.get('username'):
            self.v_username.set(str(cfg['username']))
        if cfg.get('cid') is not None:
            self.v_cid.set(str(cfg['cid']))
        self.v_mode.set('auto')
        self.v_auto_dim.set(self.auto_dim_keys['rps'])
        peak_qps = float(peak.get('qps') or 0)
        start = max(1, int(round(peak_qps / 2.0))) if peak_qps >= 2 else 1
        target_max = max(10, int(math.ceil(peak_qps * 2))) if peak_qps > 0 else 100
        self.v_auto_start.set(str(start))
        self.v_auto_max.set(str(target_max))
        if float(latency.get('p95') or 0) > 0:
            self.v_slo_p95.set(str(max(200, int(math.ceil(float(latency['p95']))))))
        self._apply_mode_state()
        self._apply_traffic_state()
        self._append_log(
            f'已从分析报告载入建议：峰值分钟 {peak_qps:.1f} QPS，'
            f'P95 {float(latency.get("p95") or 0):.0f}ms → 模式=自动容量探测，'
            f'起始 {start} RPS，最高 {target_max} RPS，P95 阈值 {self.v_slo_p95.get()}ms')
        self.lbl_status.configure(text='已载入日志分析建议，填好密码后点击「开始压测」')

    def _on_done(self, info):
        self.running = False
        self.btn_start.configure(state='normal')
        self.btn_analyze.configure(state='normal')
        self.btn_stop.configure(state='disabled')
        if not isinstance(info, dict) or info.get('cancelled'):
            self.lbl_status.configure(text='已停止')
            self._append_log('已停止')
            return
        self.last_result = info
        self.report_paths = info.get('paths') or {}
        self.progress.configure(value=self.progress['maximum'])
        if info.get('kind') == 'analyze':
            self.lbl_status.configure(
                text=f'分析完成：{info.get("analysis", {}).get("samples", 0)} 条样本')
            if self.report_paths.get('markdown') or self.report_paths.get('html'):
                self.btn_open.configure(state='normal')
            self._append_log('日志分析完成')
            return
        self.lbl_status.configure(
            text=f'完成：{info.get("summary", {}).get("total", 0)} 请求')
        if self.report_paths.get('markdown') or self.report_paths.get('html'):
            self.btn_open.configure(state='normal')
        self._append_log('压测完成')

    def _on_error(self, message):
        self.running = False
        self.btn_start.configure(state='normal')
        self.btn_analyze.configure(state='normal')
        self.btn_stop.configure(state='disabled')
        self.lbl_status.configure(text='失败')
        text = str(message)
        self._append_log(f'[错误] {text}')
        self.messagebox.showerror('操作失败', text[:2000])

    def _poll_live(self):
        try:
            stats = self.live_holder.get('stats')
            if self.running and stats is not None:
                series = stats.live_series(window=90)
                self._last_series = series
                self._draw_live_chart(series)
        except Exception:
            pass
        self.root.after(400, self._poll_live)

    def _on_canvas_configure(self, event=None):
        try:
            if getattr(self, '_last_series', None):
                self._draw_live_chart(self._last_series)
            elif not self._chart_drawn:
                self._reset_chart()
        except Exception:
            pass

    def _reset_chart(self):
        self._last_series = []
        self._chart_drawn = False
        self._draw_chart_message('实时吞吐曲线（开始压测后显示）')

    def _draw_chart_message(self, text):
        canvas = self.canvas
        canvas.delete('all')
        w = max(canvas.winfo_width(), 240)
        h = max(canvas.winfo_height(), 100)
        canvas.create_text(w // 2, h // 2, text=text, fill='#94a3b8',
                           font=('Microsoft YaHei UI', 9))

    @staticmethod
    def _nice_axis_top(value: float) -> float:
        value = max(1.0, float(value))
        magnitude = 10 ** math.floor(math.log10(value))
        for mult in (1, 2, 2.5, 4, 5, 8, 10):
            top = mult * magnitude
            if top >= value * 1.05:
                return top
        return 10 * magnitude

    def _draw_live_chart(self, series):
        canvas = self.canvas
        canvas.delete('all')
        w = max(canvas.winfo_width(), 240)
        h = max(canvas.winfo_height(), 110)
        if not series:
            self._draw_chart_message('等待请求…')
            return
        left, right, top, bottom = 40, 12, 26, 22
        plot_w = max(60, w - left - right)
        plot_h = max(40, h - top - bottom)
        counts = [c for _, c, _ in series]
        max_count = max(counts) or 1
        y_max = self._nice_axis_top(max_count)
        canvas.create_text(left, 12, anchor='w', text='实时吞吐（每秒请求数，最近 90s）',
                           fill='#475569', font=('Microsoft YaHei UI', 9))
        recent_err = sum(e for _, _, e in series[-10:])
        if recent_err:
            canvas.create_text(w - right, 12, anchor='e', text=f'近 10s 错误 {recent_err}',
                               fill='#dc2626', font=('Microsoft YaHei UI', 9, 'bold'))
        for frac in (0.0, 0.5, 1.0):
            y = top + plot_h * (1 - frac)
            canvas.create_line(left, y, left + plot_w, y, fill='#eef2f7')
            canvas.create_text(left - 6, y, anchor='e', text=f'{y_max * frac:g}',
                               fill='#94a3b8', font=('Microsoft YaHei UI', 8))
        n = max(1, len(series))
        slot = plot_w / n
        bar_w = max(1.5, slot - 1.2)
        y_base = top + plot_h
        for index, (_, count, errors) in enumerate(series):
            x0 = left + index * slot
            bar_h = plot_h * min(1.0, count / y_max) if count else 0
            if bar_h > 0:
                canvas.create_rectangle(x0, y_base - bar_h, x0 + bar_w, y_base,
                                        fill='#3b82f6', outline='')
            if errors:
                err_h = max(2.0, plot_h * min(1.0, errors / y_max))
                canvas.create_rectangle(x0, y_base - err_h, x0 + bar_w, y_base,
                                        fill='#ef4444', outline='')
        canvas.create_line(left, y_base, left + plot_w, y_base, fill='#cbd5e1')
        canvas.create_text(left + plot_w, y_base + 10, anchor='se',
                           text=f'峰值 {max_count}/s', fill='#64748b',
                           font=('Microsoft YaHei UI', 8))
        self._chart_drawn = True

    # ------------------------------------------------------------ 日志 / 报告
    def _append_log(self, message):
        self.root.after(0, self._append_log_main, str(message))

    def _append_log_main(self, message):
        text = self.log_text
        text.configure(state='normal')
        text.insert('end', message + '\n')
        text.see('end')
        text.configure(state='disabled')

    def _clear_log(self):
        text = self.log_text
        text.configure(state='normal')
        text.delete('1.0', 'end')
        text.configure(state='disabled')

    def _open_report(self):
        paths = self.report_paths or {}
        target = paths.get('html') or paths.get('markdown') or paths.get('dir')
        if not target:
            return
        try:
            if hasattr(os, 'startfile'):
                os.startfile(target)  # type: ignore[attr-defined]
            else:
                import webbrowser
                webbrowser.open(Path(target).resolve().as_uri())
        except Exception as exc:
            self.messagebox.showwarning('打开报告失败', str(exc))

    def _on_close(self):
        if self.running:
            if not self.messagebox.askokcancel('退出', '压测进行中，确定停止并退出？'):
                return
            if self.stop_event is not None:
                self.stop_event.set()
        self.root.destroy()

    def mainloop(self):
        self.root.mainloop()
