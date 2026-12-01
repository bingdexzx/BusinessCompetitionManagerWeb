"""BCM 比赛包工坊：Python/Tkinter 图形化工具（不依赖浏览器/后端服务）。

启动：
    uv run python app.py
"""

from __future__ import annotations

import argparse
import copy
import ctypes
import json
import re
import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import core
import editors
import plugin_builder

APP_TITLE = 'BCM 比赛包工坊'
EDITOR_FONT = ('Consolas', 10)

LOW_INTEGRITY_HINT = (
    '工坊当前以「低完整性级别」运行，无法在桌面、文档等目录创建文件夹。\n\n'
    '常见原因：由 DSH/沙箱、受限终端或计划任务拉起。\n'
    '解决办法：在资源管理器里双击\n'
    '    tools\\package-studio\\start.bat\n'
    '启动后状态栏会显示「管理员 · 高」，此时才能新建比赛包文件夹。\n\n'
    '现在仍可打开已有比赛包查看，但新建/保存可能被拒绝。')


def is_admin() -> bool:
    if os.name != 'nt':
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return True


def needs_elevation() -> bool:
    """是否需要提权：非管理员，或虽然是管理员但完整性级别不足以写目录。

    UAC 关闭时 `IsUserAnAdmin()` 会对低完整性进程返回 True，只看它会误判为「已提权」。
    """
    if os.name != 'nt':
        return False
    return (not is_admin()) or core.is_low_integrity()


def role_text() -> str:
    admin = '管理员' if is_admin() else '普通用户'
    level = core.integrity_level()
    return f'{admin} · {core.INTEGRITY_TEXT.get(level, level)}'


def relaunch_as_admin(workspace: str = '') -> int:
    """通过 UAC 以管理员身份重启自己；返回 ShellExecuteW 结果码（>32 视为已拉起）。"""
    if os.name != 'nt':
        return 0
    script = Path(__file__).resolve()
    args = [str(script)]
    if workspace:
        args.extend(['--workspace', workspace])
    params = subprocess.list2cmdline(args)
    try:
        return int(ctypes.windll.shell32.ShellExecuteW(
            None, 'runas', sys.executable, params, str(script.parent), 1))
    except Exception:  # noqa: BLE001
        return 0


class ManifestTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app = app
        self.vars = {
            'packageVersion': tk.StringVar(),
            'name': tk.StringVar(),
            'coverImage': tk.StringVar(),
            'staffingInfo': tk.StringVar(),
            'dashboard': tk.StringVar(),
            'regionFields': tk.StringVar(),
        }
        self.combos: dict[str, ttk.Combobox] = {}
        form = ttk.Frame(self)
        form.pack(fill='x')
        fields = [
            ('包格式版本', 'packageVersion'),
            ('比赛名称', 'name'),
            ('封面图 URL', 'coverImage'),
            ('主席团信息', 'staffingInfo'),
            ('仪表盘文件', 'dashboard'),
            ('区域字段文件', 'regionFields'),
        ]
        for row, (label, key) in enumerate(fields):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky='w', pady=4)
            if key in ('dashboard', 'regionFields'):
                # 包内已有 json 直接下拉选，避免手打文件名
                self.combos[key] = ttk.Combobox(
                    form, textvariable=self.vars[key], width=70, values=[])
                self.combos[key].grid(row=row, column=1, sticky='we', pady=4, padx=(8, 0))
            else:
                ttk.Entry(form, textvariable=self.vars[key], width=72).grid(
                    row=row, column=1, sticky='we', pady=4, padx=(8, 0))
        form.columnconfigure(1, weight=1)
        ttk.Label(self, text='比赛信息只随包记录，导入时系统不读取（名称等请在系统里维护）',
                  foreground='#6b7280').pack(anchor='w', pady=(8, 0))

        toolbar = ttk.Frame(self)
        toolbar.pack(fill='x', pady=(12, 6))
        ttk.Button(toolbar, text='保存 manifest', command=self.save).pack(side='left')
        ttk.Button(toolbar, text='修改插件版本…', command=self.edit_version).pack(
            side='left', padx=(8, 0))
        ttk.Label(toolbar, text='插件清单', font=('Microsoft YaHei', 10, 'bold')).pack(
            side='left', padx=(18, 0))

        columns = ('kind', 'key', 'name', 'version', 'file', 'sha')
        self.tree = ttk.Treeview(self, columns=columns, show='headings', height=10)
        for column, title, width in (
            ('kind', '类型', 90), ('key', 'key', 140), ('name', '名称', 180),
            ('version', '版本', 80), ('file', '文件', 300), ('sha', '哈希', 90),
        ):
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width, anchor='w')
        scroll = ttk.Scrollbar(self, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')

    def edit_version(self):
        """改选中插件的 version（重导入时 key+version+sha256 唯一）。"""
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo(APP_TITLE, '先在插件清单里选一个插件')
            return
        values = self.tree.item(selection[0], 'values')
        file, version = str(values[4]), str(values[3])
        new = simpledialog.askstring(
            APP_TITLE, f'版本号（当前 {version}，例如 1.0.1）：', initialvalue=version,
            parent=self)
        if not new or new.strip() == version:
            return
        try:
            core.set_plugin_version(self.app.summary['path'], file, new)
            self.app.refresh(('manifest',))
            messagebox.showinfo(APP_TITLE, f'{file} 版本已改为 {new.strip()}')
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc))

    def _reload_file_options(self, summary):
        """把比赛包根目录的 json 文件放进下拉，避免手打文件名。"""
        try:
            files = sorted(p.name for p in Path(summary['path']).glob('*.json')
                           if p.name != 'pyrightconfig.json')
        except OSError:
            files = []
        for key, fallback in (('dashboard', 'dashboard.json'),
                              ('regionFields', 'region-fields.json')):
            box = self.combos.get(key)
            if box is not None:
                box.configure(values=files or [fallback])

    def load(self, summary):
        manifest = summary['manifest']
        competition = manifest.get('competition') or {}
        self._reload_file_options(summary)
        self.vars['packageVersion'].set(manifest.get('packageVersion') or '1.0')
        self.vars['name'].set(competition.get('name') or '')
        self.vars['coverImage'].set(competition.get('coverImage') or '')
        self.vars['staffingInfo'].set(competition.get('staffingInfo') or '')
        self.vars['dashboard'].set(manifest.get('dashboard') or 'dashboard.json')
        self.vars['regionFields'].set(manifest.get('regionFields') or 'region-fields.json')
        for item in self.tree.get_children():
            self.tree.delete(item)
        for plugin in summary['plugins']:
            if not plugin.get('exists'):
                sha = '缺失'
            elif plugin.get('sha256') == plugin.get('actualSha256'):
                sha = '一致'
            else:
                sha = '待构建'
            self.tree.insert('', 'end', values=(
                plugin.get('kind'), plugin.get('key'), plugin.get('name'),
                plugin.get('version'), plugin.get('file'), sha))

    def save(self):
        summary = self.app.summary
        if not summary:
            return
        manifest = copy.deepcopy(summary['manifest'])
        competition = manifest.get('competition') or {}
        manifest['competition'] = competition
        manifest['packageVersion'] = self.vars['packageVersion'].get().strip() or '1.0'
        competition['name'] = self.vars['name'].get().strip()
        competition['coverImage'] = self.vars['coverImage'].get().strip()
        competition['staffingInfo'] = self.vars['staffingInfo'].get().strip()
        manifest['dashboard'] = self.vars['dashboard'].get().strip() or 'dashboard.json'
        manifest['regionFields'] = self.vars['regionFields'].get().strip() or 'region-fields.json'
        try:
            core.save_manifest(summary['path'], manifest)
            self.app.refresh(('manifest',))
            messagebox.showinfo(APP_TITLE, 'manifest 已保存')
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc))


class PluginTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app = app
        self.files = []
        self.current_file = ''
        self.original = ''
        self._loading = False

        paned = ttk.Panedwindow(self, orient='horizontal')
        paned.pack(fill='both', expand=True)
        left = ttk.Frame(paned, width=260)
        right = ttk.Frame(paned)
        paned.add(left, weight=0)
        paned.add(right, weight=1)

        self.listbox = tk.Listbox(left, exportselection=False)
        self.listbox.pack(fill='both', expand=True)
        self.listbox.bind('<<ListboxSelect>>', self._select)
        buttons = ttk.Frame(left)
        buttons.pack(fill='x', pady=(6, 0))
        ttk.Button(buttons, text='新建合同插件…', command=lambda: self.create('CONTRACT')).pack(
            side='left', fill='x', expand=True)
        ttk.Button(buttons, text='新建产业插件…', command=lambda: self.create('INDUSTRY')).pack(
            side='left', fill='x', expand=True)

        toolbar = ttk.Frame(right)
        toolbar.pack(fill='x', pady=(0, 6))
        ttk.Button(toolbar, text='保存当前文件', command=self.save).pack(side='left')
        ttk.Button(toolbar, text='删除当前文件', command=self.delete).pack(
            side='left', padx=(6, 0))
        self.dirty_label = ttk.Label(toolbar, text='', foreground='#b45309')
        self.dirty_label.pack(side='left', padx=(12, 0))

        editor_frame = ttk.Frame(right)
        editor_frame.pack(fill='both', expand=True)
        self.text = tk.Text(editor_frame, font=EDITOR_FONT, undo=True, wrap='none')
        yscroll = ttk.Scrollbar(editor_frame, orient='vertical', command=self.text.yview)
        xscroll = ttk.Scrollbar(editor_frame, orient='horizontal', command=self.text.xview)
        self.text.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.text.grid(row=0, column=0, sticky='nsew')
        yscroll.grid(row=0, column=1, sticky='ns')
        xscroll.grid(row=1, column=0, sticky='ew')
        editor_frame.rowconfigure(0, weight=1)
        editor_frame.columnconfigure(0, weight=1)
        self.text.bind('<<Modified>>', self._modified)
        self.text.bind('<Control-s>', lambda _event: self.save())

    def load(self, summary):
        self._loading = True
        self.files = core.list_plugins(summary['path'])
        self.listbox.delete(0, 'end')
        for plugin in self.files:
            self.listbox.insert('end', plugin['file'].replace('plugins/', ''))
        self._loading = False
        if self.files:
            self.listbox.selection_set(0)
            self._show(self.files[0])
        else:
            self.current_file = ''
            self.original = ''
            self.text.delete('1.0', 'end')
            self.dirty_label.configure(text='')

    def _show(self, plugin):
        self.current_file = plugin['file']
        self.original = plugin['content']
        self._loading = True
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', plugin['content'])
        self.text.edit_modified(False)
        self._loading = False
        self.dirty_label.configure(text='')

    def _select(self, _event=None):
        selection = self.listbox.curselection()
        if not selection or self._loading:
            return
        if self.is_dirty() and not messagebox.askyesno(
                APP_TITLE, '当前文件有未保存修改，确定切换？'):
            return
        self._show(self.files[selection[0]])

    def _modified(self, _event=None):
        if self._loading:
            return
        self.text.edit_modified(False)
        self.dirty_label.configure(text='未保存修改' if self.is_dirty() else '')

    def is_dirty(self):
        return bool(self.current_file) and self.text.get('1.0', 'end-1c') != self.original

    def save(self):
        if not self.current_file:
            return
        content = self.text.get('1.0', 'end-1c')
        try:
            core.save_plugin(self.app.summary['path'], self.current_file, content)
            self.original = content
            self.dirty_label.configure(text='')
            current = self.current_file
            self.app.refresh(('manifest', 'plugins'))
            self.select_file(current)
            messagebox.showinfo(APP_TITLE, '插件已保存')
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc))

    def create(self, kind):
        """打开可视化插件创建器（合同/产业）。"""
        if not self.app.summary:
            messagebox.showinfo(APP_TITLE, '请先打开或新建一个比赛包目录')
            return
        builder = (plugin_builder.ContractBuilder if kind == 'CONTRACT'
                   else plugin_builder.IndustryBuilder)
        try:
            builder(self, self.app)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc))

    def select_file(self, file):
        """按相对路径选中插件（可视化创建后定位到新文件）。"""
        for index, plugin in enumerate(self.files):
            if plugin['file'] == file:
                self.listbox.selection_clear(0, 'end')
                self.listbox.selection_set(index)
                self.listbox.see(index)
                self._show(plugin)
                return

    def delete(self):
        if not self.current_file:
            return
        if not messagebox.askyesno(APP_TITLE, f'确定删除 {self.current_file}？'):
            return
        try:
            core.delete_plugin(self.app.summary['path'], self.current_file)
            self.app.refresh(('manifest', 'plugins'))
            messagebox.showinfo(APP_TITLE, '已删除')
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc))


class SheetTab(ttk.Frame):
    def __init__(self, master, app, mode='core'):
        super().__init__(master, padding=12)
        self.app = app
        self.mode = mode
        self.files = []
        self.headers = []
        self.rows = []
        self.current_file = ''
        self.current_sheet = ''
        self.catalog: dict = {}
        self.plugin_files: list[dict] = []

        top = ttk.Frame(self)
        top.pack(fill='x', pady=(0, 8))
        ttk.Label(top, text='文件').pack(side='left')
        self.file_var = tk.StringVar()
        self.file_box = ttk.Combobox(top, textvariable=self.file_var, state='readonly', width=32)
        self.file_box.pack(side='left', padx=(6, 12))
        self.file_box.bind('<<ComboboxSelected>>', lambda _event: self.select_file())
        ttk.Label(top, text='工作表').pack(side='left')
        self.sheet_var = tk.StringVar()
        self.sheet_box = ttk.Combobox(top, textvariable=self.sheet_var, state='readonly', width=20)
        self.sheet_box.pack(side='left', padx=(6, 12))
        self.sheet_box.bind('<<ComboboxSelected>>', lambda _event: self.select_sheet())
        ttk.Button(top, text='保存表格', command=self.save).pack(side='left')
        ttk.Button(top, text='添加行', command=self.add_row).pack(side='left', padx=(6, 0))
        ttk.Button(top, text='添加列', command=self.add_column).pack(side='left', padx=(6, 0))
        ttk.Button(top, text='删除行', command=self.delete_row).pack(side='left', padx=(6, 0))

        self.new_table_var = tk.StringVar()
        self.new_table_box = ttk.Combobox(top, textvariable=self.new_table_var,
                                          state='readonly', width=18)
        self.new_table_button = ttk.Button(top, text='新建基础表', command=self.create_basedata)
        if self.mode == 'basedata':
            ttk.Label(top, text='缺失表').pack(side='left', padx=(18, 4))
            self.new_table_box.pack(side='left')
            self.new_table_button.pack(side='left', padx=(6, 0))

        body = ttk.Frame(self)
        body.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(body, show='headings', height=18)
        yscroll = ttk.Scrollbar(body, orient='vertical', command=self.tree.yview)
        xscroll = ttk.Scrollbar(body, orient='horizontal', command=self.tree.xview)
        self.tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        yscroll.grid(row=0, column=1, sticky='ns')
        xscroll.grid(row=1, column=0, sticky='ew')
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.tree.bind('<Double-1>', self.begin_edit)
        self._editor = None
        self.hint = ttk.Label(self, text='', foreground='#6b7280')
        self.hint.pack(fill='x', pady=(6, 0))

    def load(self, summary):
        self.files = core.list_sheets(summary['path'])
        try:
            self.catalog = core.plugin_catalog(summary['path'])
            self.plugin_files = core.list_plugins(summary['path'])
        except Exception:  # noqa: BLE001
            self.catalog, self.plugin_files = {}, []
        files = [item['file'] for item in self.files]
        if self.mode == 'basedata':
            files = [item for item in files if Path(item).stem in core.BASEDATA_TABLES]
        self.file_box['values'] = files
        if self.mode == 'basedata':
            present = {Path(f).stem for f in files}
            missing = [key for key in core.BASEDATA_TABLES if key not in present]
            self.new_table_box['values'] = missing
            self.new_table_var.set(missing[0] if missing else '')
        if not files:
            self.current_file = ''
            self.current_sheet = ''
            self.headers, self.rows = [], []
            self.render()
            self.hint.configure(
                text='还没有基础数据表：在上面选「缺失表」后点「新建基础表」创建。'
                if self.mode == 'basedata' else '')
            return
        preferred = ''
        if self.mode == 'core':
            preferred = next((f for f in files if f.endswith('industries.xlsx')), '')
            preferred = preferred or next((f for f in files if f.endswith('contracts.xlsx')), '')
        preferred = preferred or self.current_file or files[0]
        if preferred not in files:
            preferred = files[0]
        self.file_var.set(preferred)
        self.select_file(preferred)

    def select_file(self, file=None):
        file = file or self.file_var.get()
        item = next((entry for entry in self.files if entry['file'] == file), None)
        if not item:
            return
        self.current_file = file
        self._update_hint(file)
        sheets = list((item.get('sheets') or {}).keys())
        self.sheet_box['values'] = sheets
        if sheets:
            self.sheet_var.set(sheets[0])
            self.select_sheet(sheets[0])
        else:
            self.current_sheet = ''
            self.headers, self.rows = [], []
            self.render()

    def _update_hint(self, file):
        name = Path(file).name
        if self.mode == 'basedata':
            text = ('基础数据：code/name 必填、code 唯一；fuelCode→fuels、regionCode/adjacentCodes→maps、'
                    'prerequisiteCodes→tech_tree 必须存在；inputs/outputs 必须合法 JSON。')
        elif name.endswith('contracts.xlsx'):
            text = ('合同实例由系统在比赛期产生（组队/落账后生成），这里通常留空；'
                    '确需预置时按 partiesJSON=[{"role","companyName"}]、inputsJSON={key:value} 填。')
        elif name.endswith('industries.xlsx'):
            text = '产业清单与字段对账表由插件自动生成（保存插件或点「同步清单/表格」）；新增产业插件后无需手填。'
        else:
            text = ''
        self.hint.configure(text=text)

    def select_sheet(self, sheet=None):
        sheet = sheet or self.sheet_var.get()
        item = next((entry for entry in self.files if entry['file'] == self.current_file), None)
        data = (item or {}).get('sheets', {}).get(sheet)
        if not data:
            self.current_sheet = ''
            self.headers, self.rows = [], []
        else:
            self.current_sheet = sheet
            self.headers = [str(value) for value in data['headers']]
            self.rows = [[self._display(value) for value in row] for row in data['rows']]
        self.render()

    @staticmethod
    def _display(value):
        if value is None:
            return ''
        if isinstance(value, bool):
            return 'TRUE' if value else 'FALSE'
        return str(value)

    def render(self):
        if self._editor is not None:
            self._editor.destroy()
            self._editor = None
        for item in self.tree.get_children():
            self.tree.delete(item)
        columns = [f'c{index}' for index in range(len(self.headers))]
        self.tree['columns'] = columns
        for index, column in enumerate(columns):
            self.tree.heading(column, text=self.headers[index] or f'列 {index + 1}')
            self.tree.column(column, width=150, anchor='w')
        for row in self.rows:
            padded = list(row) + [''] * (len(columns) - len(row))
            self.tree.insert('', 'end', values=padded[:len(columns)])

    def begin_edit(self, event):
        if not self.headers:
            return
        row_id = self.tree.identify_row(event.y)
        column = self.tree.identify_column(event.x)
        if not row_id or not column:
            return
        col_index = int(column.lstrip('#')) - 1
        row_index = self.tree.index(row_id)
        bbox = self.tree.bbox(row_id, column)
        if not bbox:
            return
        x, y, width, height = bbox
        if self._editor is not None:
            self._editor.destroy()
        value = self.rows[row_index][col_index] if col_index < len(self.rows[row_index]) else ''
        options = self._cell_options(col_index)
        header = str(self.headers[col_index]) if col_index < len(self.headers) else ''
        if options:
            editor = ttk.Combobox(self.tree, font=EDITOR_FONT, values=options)
            editor.set(value)
            editor.bind('<<ComboboxSelected>>', lambda _e: commit())
        else:
            editor = tk.Entry(self.tree, font=EDITOR_FONT)
            editor.insert(0, value)
            editor.select_range(0, 'end')
        editor.place(x=x, y=y, width=width, height=height)
        editor.focus_set()
        self._editor = editor

        def commit(_event=None):
            if self._editor is None:
                return
            text = self._cell_storage(header, self._editor.get())
            self._editor.destroy()
            self._editor = None
            while len(self.rows[row_index]) < len(self.headers):
                self.rows[row_index].append('')
            self.rows[row_index][col_index] = text
            self.tree.set(row_id, column, text)

        def cancel(_event=None):
            if self._editor is not None:
                self._editor.destroy()
                self._editor = None

        editor.bind('<Return>', commit)
        editor.bind('<FocusOut>', commit)
        editor.bind('<Escape>', cancel)

    def _cell_options(self, col_index):
        """按列名给出下拉选项；空列表表示自由输入。显示名称，落盘键值。"""
        if col_index >= len(self.headers):
            return []
        header = str(self.headers[col_index])
        catalog = getattr(self, 'catalog', None) or {}
        pairs: list[tuple[str, str]] = []
        if header == 'industryKey':
            pairs = [(item['name'] or item['key'], item['key'])
                     for item in catalog.get('industries') or []]
        elif header == 'contractTypeKey':
            pairs = [(item['name'] or item['key'], item['key'])
                     for item in catalog.get('contracts') or []]
        elif header == 'fieldKey':
            pairs = [(field['name'] or field['key'], field['key'])
                     for field in catalog.get('fields') or []]
        elif header == 'pluginFile':
            return [p['file'].split('/')[-1] for p in getattr(self, 'plugin_files', [])
                    if p['file'].split('/')[-1].startswith('industry_')]
        elif header == 'type':
            return ['NUMBER', 'TEXT', 'BOOL', 'BOOLEAN']
        elif header == 'table':
            return ['entity', 'finance']
        elif header in ('isCalculated', 'timerEnabled'):
            return ['true', 'false', 'True', 'False']
        elif header == 'timerTrigger':
            return ['FY_START', 'FY_END']
        elif header == 'fuelCode':
            return self._table_codes('fuels')
        elif header in ('regionCode', 'adjacentCodes'):
            return self._table_codes('maps')
        elif header == 'prerequisiteCodes':
            return self._table_codes('tech_tree')
        if not pairs:
            return []
        maps = getattr(self, '_cell_maps', None)
        if maps is None:
            maps = self._cell_maps = {}
        mapping: dict[str, str] = {}
        displays: list[str] = []
        for display, value in pairs:
            if value in mapping.values():
                continue
            unique = display
            suffix = 2
            while unique in mapping:
                unique = f'{display} {suffix}'
                suffix += 1
            mapping[unique] = value
            displays.append(unique)
        maps[header] = mapping
        return displays

    def _table_codes(self, table: str) -> list[str]:
        """取同包某张基础表的 code 列值（用于引用列下拉）。"""
        for item in getattr(self, 'files', []) or []:
            stem = Path(item['file']).stem
            if stem != table:
                continue
            sheets = item.get('sheets') or {}
            data = sheets.get(table) or next(iter(sheets.values()), None)
            if not data:
                return []
            headers = [str(value) for value in data.get('headers') or []]
            if 'code' not in headers:
                return []
            index = headers.index('code')
            codes = []
            for row in data.get('rows') or []:
                if index < len(row) and str(row[index] or '').strip():
                    codes.append(str(row[index]).strip())
            return codes
        return []

    def _basedata_problems(self) -> list[str]:
        """基础数据保存前检查：code/name 必填、code 唯一、引用存在、JSON 合法。"""
        problems: list[str] = []
        table = self.sheet_var.get() or Path(self.current_file).stem
        headers = self.headers
        try:
            code_index = headers.index('code')
        except ValueError:
            return [f'{table} 缺少 code 列']
        name_index = headers.index('name') if 'name' in headers else -1
        ref_columns = {
            'fuelCode': ('fuels', False),
            'regionCode': ('maps', False),
            'adjacentCodes': ('maps', True),
            'prerequisiteCodes': ('tech_tree', True),
        }
        seen: set[str] = set()
        for row_no, row in enumerate(self.rows, start=2):
            code = str(row[code_index] if code_index < len(row) else '').strip()
            if not code:
                problems.append(f'第 {row_no} 行：code 不能为空')
                continue
            if code in seen:
                problems.append(f'第 {row_no} 行：code 重复（{code}）')
            seen.add(code)
            if name_index >= 0:
                name = str(row[name_index] if name_index < len(row) else '').strip()
                if not name:
                    problems.append(f'第 {row_no} 行（{code}）：name 不能为空')
            for header, (target, multi) in ref_columns.items():
                if header not in headers:
                    continue
                index = headers.index(header)
                raw = str(row[index] if index < len(row) else '').strip()
                if not raw:
                    continue
                tokens = ([token.strip() for token in re.split(r'[,，、;；/|]+', raw)
                           if token.strip()] if multi else [raw])
                codes = self._table_codes(target)
                if not codes:
                    problems.append(
                        f'第 {row_no} 行（{code}）：引用了 {target} 表，但包里没有 sheets/{target}.xlsx')
                    continue
                unknown = [token for token in tokens if token not in codes]
                if unknown:
                    problems.append(
                        f'第 {row_no} 行（{code}）：{header} 引用了不存在的 {target} 条目 {unknown}')
            for header in ('inputs', 'outputs'):
                if header not in headers:
                    continue
                index = headers.index(header)
                raw = str(row[index] if index < len(row) else '').strip()
                if not raw:
                    continue
                try:
                    json.loads(raw)
                except ValueError as exc:
                    problems.append(f'第 {row_no} 行（{code}）：{header} 不是合法 JSON（{exc}）')
        return problems

    def _cell_storage(self, header, text):
        """把下拉里选的显示名换回要写入表格的键值。"""
        mapping = (getattr(self, '_cell_maps', None) or {}).get(header) or {}
        return mapping.get(text, text)

    def save(self):
        if not self.current_file or not self.current_sheet:
            messagebox.showwarning(APP_TITLE, '请先选择文件和 sheet')
            return
        if self.mode == 'basedata':
            problems = self._basedata_problems()
            if problems:
                messagebox.showerror(
                    APP_TITLE, '保存前请先修正：\n\n' + '\n'.join(problems[:20])
                    + ('\n…' if len(problems) > 20 else ''))
                return
        try:
            core.save_sheet(self.app.summary['path'], self.current_file,
                            self.current_sheet, self.headers, self.rows)
            self.app.refresh(('basedata',) if self.mode == 'basedata' else ('sheets',))
            messagebox.showinfo(APP_TITLE, '表格已保存')
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc))

    def add_row(self):
        self.rows.append([''] * len(self.headers))
        self.render()

    def add_column(self):
        name = simpledialog.askstring(APP_TITLE, '新列名：', parent=self)
        if not name:
            return
        self.headers.append(name)
        for row in self.rows:
            row.append('')
        self.render()

    def delete_row(self):
        selection = self.tree.selection()
        if not selection:
            return
        index = self.tree.index(selection[0])
        if 0 <= index < len(self.rows):
            self.rows.pop(index)
            self.render()

    def create_basedata(self):
        key = self.new_table_var.get()
        if not key:
            return
        try:
            core.save_sheet(
                self.app.summary['path'], f'sheets/{key}.xlsx', key,
                core.BASEDATA_HEADERS.get(key, ['code', 'name']), [])
            self.app.refresh(('sheets',))
            messagebox.showinfo(APP_TITLE, f'已创建 sheets/{key}.xlsx')
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc))



class BuildTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=12)
        self.app = app
        toolbar = ttk.Frame(self)
        toolbar.pack(fill='x', pady=(0, 8))
        ttk.Button(toolbar, text='校验比赛包', command=self.validate).pack(side='left')
        ttk.Button(toolbar, text='打包并另存为…', command=self.build).pack(
            side='left', padx=(8, 0))
        ttk.Label(
            toolbar,
            text='打包会重新计算 manifest 中的 sha256，不会修改 BCM 系统。',
            foreground='#6b7280',
        ).pack(side='left', padx=(16, 0))
        self.text = tk.Text(self, font=EDITOR_FONT, wrap='word', state='disabled')
        scroll = ttk.Scrollbar(self, orient='vertical', command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        self.text.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')

    def _write(self, content):
        self.text.configure(state='normal')
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', content)
        self.text.configure(state='disabled')

    def validate(self):
        try:
            ok, output = core.validate(self.app.summary['path'])
            self._write(output or ('校验通过' if ok else '校验失败'))
            if ok:
                messagebox.showinfo(APP_TITLE, '校验通过')
            else:
                messagebox.showwarning(APP_TITLE, '校验未通过，请看输出')
        except Exception as exc:  # noqa: BLE001
            self._write(str(exc))
            messagebox.showerror(APP_TITLE, str(exc))

    def build(self):
        summary = self.app.summary
        name = (summary['manifest'].get('competition') or {}).get('name') or 'package'
        destination = filedialog.asksaveasfilename(
            parent=self, title='保存比赛包', initialdir=summary['path'],
            initialfile=f'{name}.zip', defaultextension='.zip',
            filetypes=[('比赛包 zip', '*.zip')],
        )
        if not destination:
            return
        try:
            self._write('校验并打包中…')
            self.update_idletasks()
            saved = core.build(summary['path'], destination)
            self.app.refresh(('manifest',))  # 打包会重算 manifest 里的 sha256
            self._write(f'打包成功：{saved}')
            messagebox.showinfo(APP_TITLE, f'打包成功：\n{saved}')
        except Exception as exc:  # noqa: BLE001
            self._write(str(exc))
            messagebox.showerror(APP_TITLE, str(exc))


class App:
    def __init__(self, root):
        self.root = root
        self.summary = None
        root.title(APP_TITLE)
        root.geometry('1200x820')
        root.minsize(980, 680)
        style = ttk.Style()
        if 'vista' in style.theme_names():
            style.theme_use('vista')

        toolbar = ttk.Frame(root, padding=(12, 10))
        toolbar.pack(fill='x')
        ttk.Label(toolbar, text='工作区：').pack(side='left')
        self.path_var = tk.StringVar(value='未选择')
        ttk.Entry(toolbar, textvariable=self.path_var, state='readonly', width=70).pack(
            side='left', fill='x', expand=True, padx=(0, 8))
        ttk.Button(toolbar, text='打开目录…', command=self.open_workspace).pack(side='left')
        ttk.Button(toolbar, text='新建…', command=self.new_workspace).pack(
            side='left', padx=(6, 0))
        ttk.Button(toolbar, text='导入 zip…', command=self.import_zip).pack(
            side='left', padx=(6, 0))
        self.recent_button = ttk.Menubutton(toolbar, text='最近打开')
        self.recent_menu = tk.Menu(self.recent_button, tearoff=0)
        self.recent_button.configure(menu=self.recent_menu)
        self.recent_button.pack(side='left', padx=(6, 0))
        self._refresh_recent_menu()
        ttk.Button(toolbar, text='提权重启', command=self.elevate).pack(
            side='left', padx=(6, 0))
        ttk.Button(toolbar, text='修复权限…', command=self.repair_permissions).pack(
            side='left', padx=(6, 0))

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill='both', expand=True, padx=12, pady=(0, 12))
        self.manifest_tab = ManifestTab(self.notebook, self)
        self.plugin_tab = PluginTab(self.notebook, self)
        self.sheet_tab = SheetTab(self.notebook, self, mode='core')
        self.basedata_tab = SheetTab(self.notebook, self, mode='basedata')
        self.dashboard_tab = editors.DashboardTab(self.notebook, self)
        self.regions_tab = editors.RegionsTab(self.notebook, self)
        self.build_tab = BuildTab(self.notebook, self)
        for tab, title in (
            (self.manifest_tab, '包信息'), (self.plugin_tab, '插件'),
            (self.sheet_tab, '产业 / 合同表'), (self.basedata_tab, '基础数据'),
            (self.dashboard_tab, '仪表盘'), (self.regions_tab, '区域字段'),
            (self.build_tab, '校验 / 打包'),
        ):
            self.notebook.add(tab, text=title)
        self.status = ttk.Label(
            root, text=f'{role_text()} · 请选择或新建一个比赛包目录', padding=(12, 4))
        self.status.pack(fill='x')

    def set_busy(self, busy):
        self.root.config(cursor='watch' if busy else '')
        self.root.update_idletasks()

    def open_workspace(self):
        path = filedialog.askdirectory(parent=self.root, title='选择比赛包目录')
        if path:
            self.load(path)

    def new_workspace(self):
        parent = filedialog.askdirectory(
            parent=self.root, title='选择上级目录（比赛包文件夹将在其中创建）')
        if not parent:
            return
        name = simpledialog.askstring(
            APP_TITLE, '比赛包文件夹名（例如 S17）：', parent=self.root)
        if not name:
            return
        self.set_busy(True)
        try:
            path = core.create_package_folder(parent, name)
        except Exception as exc:  # noqa: BLE001
            self.report_error(exc, parent)
            return
        finally:
            self.set_busy(False)
        self.load(path, create=True)

    def elevate(self):
        """以管理员/高完整性重启自己，并重新打开当前比赛包。"""
        path = self.summary['path'] if self.summary else ''
        if not needs_elevation():
            messagebox.showinfo(APP_TITLE, f'当前已经是最高权限。\n{role_text()}')
            return
        if relaunch_as_admin(path) > 32:
            self.root.destroy()
            return
        messagebox.showerror(
            APP_TITLE,
            '提权没有成功（UAC 被取消，或当前环境不允许提权）。\n\n'
            '请关闭工坊，改为双击：\n'
            '    tools\\package-studio\\start.bat')

    def import_zip(self):
        zip_path = filedialog.askopenfilename(
            parent=self.root, title='选择比赛包 zip',
            filetypes=[('比赛包 zip', '*.zip'), ('所有文件', '*.*')])
        if not zip_path:
            return
        target = filedialog.askdirectory(
            parent=self.root, title='选择解压目标目录（空目录）', mustexist=False)
        if not target:
            return
        self.set_busy(True)
        try:
            self.apply_summary(core.import_zip(zip_path, target))
            messagebox.showinfo(APP_TITLE, 'zip 已导入')
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc))
        finally:
            self.set_busy(False)

    def repair_permissions(self):
        path = filedialog.askdirectory(
            parent=self.root,
            title='选择需要修复写入权限的比赛包目录')
        if not path:
            return
        if not messagebox.askyesno(
                APP_TITLE,
                f'将授予当前用户对以下目录的完全控制：\n{path}\n\n'
                '并尝试把 python.exe 加入 Windows 受控文件夹访问允许列表。继续？'):
            return
        self.set_busy(True)
        try:
            log = core.repair_permissions(path)
            self.show_log('权限修复结果', log)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc))
        finally:
            self.set_busy(False)

    def show_log(self, title, content):
        window = tk.Toplevel(self.root)
        window.title(title)
        window.geometry('760x520')
        text = tk.Text(window, font=EDITOR_FONT, wrap='word')
        scroll = ttk.Scrollbar(window, orient='vertical', command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        text.insert('1.0', content)
        text.configure(state='disabled')
        ttk.Button(window, text='关闭', command=window.destroy).pack(side='bottom', pady=8)

    def load(self, path, create=False):
        self.set_busy(True)
        try:
            data = core.create_workspace(path) if create else core.open_workspace(path)
            self.apply_summary(data)
            self.status.configure(text=f'已打开：{data["path"]}')
            try:
                core.remember_workspace(data['path'])  # 下次启动自动打开
            except Exception:  # noqa: BLE001
                pass
            self._refresh_recent_menu()
        except Exception as exc:  # noqa: BLE001
            self.report_error(exc, path)
        finally:
            self.set_busy(False)

    def report_error(self, error, path=''):
        text = str(error)
        denied = os.name == 'nt' and (
            '拒绝访问' in text or 'Permission' in text or '不可写' in text
            or 'WinError 5' in text or '无法创建文件夹' in text)
        if denied and core.is_low_integrity():
            if messagebox.askyesno(
                    APP_TITLE,
                    f'{text}\n\n{core.privilege_summary()}\n\n'
                    '当前是低完整性进程，写不了桌面等目录。是否尝试提权重启？'):
                if relaunch_as_admin(self.summary['path'] if self.summary else path) > 32:
                    self.root.destroy()
                    return
                messagebox.showerror(
                    APP_TITLE, '提权没有成功。\n\n' + LOW_INTEGRITY_HINT)
            return
        if denied and not is_admin():
            if messagebox.askyesno(
                    APP_TITLE,
                    f'{text}\n\n当前不是管理员。是否申请管理员权限并重新启动？'):
                if relaunch_as_admin(self.summary['path'] if self.summary else path) > 32:
                    self.root.destroy()
                    return
                messagebox.showerror(APP_TITLE, '提权被取消，无法写入该目录。')
                return
        if denied:
            if messagebox.askyesno(
                    APP_TITLE,
                    text + '\n\n是否现在尝试修复该目录权限？'):
                try:
                    self.show_log('权限修复结果', core.repair_permissions(path))
                except Exception as repair_error:  # noqa: BLE001
                    messagebox.showerror(APP_TITLE, str(repair_error))
                return
        messagebox.showerror(APP_TITLE, text)

    def sync_package(self, silent=False):
        """按插件对齐 manifest 与 industries.xlsx（industries + fields 两张表）。"""
        if not self.summary:
            return []
        try:
            log = core.sync_workspace(self.summary['path'])
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f'同步失败：{exc}')
            return []
        self.refresh(('manifest', 'plugins'))
        if not silent:
            self.refresh(('sheets',))
            self.show_log('同步结果', '\n'.join(log) if log else '已经是最新，无需同步')
        return log

    def _refresh_recent_menu(self):
        self.recent_menu.delete(0, 'end')
        items = [path for path in core.recent_workspaces()
                 if (Path(path) / 'manifest.yaml').is_file()]
        if not items:
            self.recent_menu.add_command(label='（暂无记录）', state='disabled')
            return
        for path in items:
            name = os.path.basename(path.rstrip('\\/')) or path
            self.recent_menu.add_command(
                label=f'{name}    {path}', command=lambda p=path: self.load(p))

    def hint_last_workspace(self):
        if self.summary is None:
            self.status.configure(text='请选择或新建一个比赛包目录（下次会记住）')

    def on_close(self):
        if self.plugin_tab.is_dirty() and not messagebox.askyesno(
                APP_TITLE, '插件编辑区有未保存修改，退出会丢失。确定退出？'):
            return
        self.root.destroy()

    def refresh(self, parts=None):
        """重新读取工作区。parts 指定要刷新的页签，避免冲掉其它页签里未保存的编辑。"""
        if not self.summary:
            return
        try:
            data = core.open_workspace(self.summary['path'])
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc))
            return
        wanted = set(parts) if parts else {
            'manifest', 'plugins', 'sheets', 'basedata', 'dashboard', 'regions'}
        self.summary = data
        self.path_var.set(data['path'])
        if 'manifest' in wanted:
            self.manifest_tab.load(data)
        if 'plugins' in wanted:
            self.plugin_tab.load(data)
        if 'sheets' in wanted:
            self.sheet_tab.load(data)
        if 'basedata' in wanted:
            self.basedata_tab.load(data)
        if 'dashboard' in wanted:
            self.dashboard_tab.load(data)
        if 'regions' in wanted:
            self.regions_tab.load(data)
        self.status.configure(
            text=f'{role_text()} · 共 {len(data["plugins"])} 个插件 · '
                 f'{len(data["sheetFiles"])} 个表格')

    def apply_summary(self, data):
        self.summary = data
        self.path_var.set(data['path'])
        self.manifest_tab.load(data)
        self.plugin_tab.load(data)
        self.sheet_tab.load(data)
        self.basedata_tab.load(data)
        self.dashboard_tab.load(data)
        self.regions_tab.load(data)
        role = role_text()
        self.status.configure(
            text=f'{role} · 共 {len(data["plugins"])} 个插件 · {len(data["sheetFiles"])} 个表格')


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--workspace', default='')
    args, _unknown = parser.parse_known_args()

    if os.name == 'nt' and not is_admin():
        if relaunch_as_admin(args.workspace) > 32:
            return
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            APP_TITLE,
            '需要管理员权限才能写比赛包目录；UAC 提权被取消。\n'
            '请重新双击 start.bat，或在 UAC 窗口选择「是」。')
        root.destroy()
        sys.exit(1)

    root = tk.Tk()
    if os.name == 'nt' and core.is_low_integrity():
        # 低完整性进程（例如被 DSH 沙箱拉起）无法写桌面等目录，且 UAC 关闭时提权也没用。
        root.withdraw()
        messagebox.showwarning(APP_TITLE, LOW_INTEGRITY_HINT)
        root.deiconify()
    app = App(root)
    workspace = args.workspace or core.last_workspace()
    if workspace:
        root.after(100, lambda: app.load(workspace))
    else:
        root.after(100, app.hint_last_workspace)
    root.mainloop()


if __name__ == '__main__':
    main()
