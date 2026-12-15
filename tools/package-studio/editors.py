"""可视化编辑器：仪表盘 dashboard.json 与区域字段 region-fields.json。

两个编辑器都是「表单 + 预览」，同时保留原始 JSON 子页签（JsonTab）方便直接改文本。
"""

from __future__ import annotations

import ast
import json
import logging
import re
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import core
from plugin_builder import (
    TIMER_OP_CODES,
    TIMER_OP_LABELS,
    TIMER_TRIGGER_CODES,
    TIMER_TRIGGER_LABELS,
    FormulaEditor,
    _parse_field_literal,
    _timer_problem,
    slug_key,
)

logger = logging.getLogger(__name__)

APP_TITLE = 'BCM 比赛包工坊'
FONT_BOLD = ('Microsoft YaHei', 10, 'bold')
CARD_BG = '#ffffff'
CARD_LINE = '#c9ced6'
CARD_TITLE = '#374151'
CARD_VALUE = '#1d4ed8'

COMPONENT_TYPES = ('number', 'gauge', 'table', 'text')
COMPONENT_LABELS = {
    'number': '数值 number',
    'gauge': '仪表 gauge',
    'table': '表格 table',
    'text': '文本 text',
}
ZONES = ('top', 'bottom')
ZONE_LABELS = {'top': '顶部 top', 'bottom': '底部 bottom'}
BIND_TABLES = ('entity', 'finance')
BIND_LABELS = {'entity': '实体信息 entity', 'finance': '财务报表 finance'}
AGGREGATES = ('sum', 'latest', 'average')
AGG_LABELS = {'sum': '求和 sum', 'latest': '最新 latest', 'average': '平均 average'}
FIELD_TYPES = ('NUMBER', 'TEXT', 'BOOL', 'DATE')


def _parse_literal(text: str):
    text = (text or '').strip()
    if text == '':
        return ''
    lowered = text.lower()
    if lowered == 'true':
        return True
    if lowered == 'false':
        return False
    if lowered == 'null':
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


def _fmt(value) -> str:
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if value is None:
        return ''
    return str(value)


def _json_signature(data) -> str:
    try:
        return json.dumps(data, ensure_ascii=False, sort_keys=True)
    except Exception:
        return repr(data)


class _SourceMixin:
    """可视化页签 + 原始 JSON 页签的组合。"""

    file = ''

    def build(self, app):
        self.app = app
        self.source = JsonTab(self, app, self.file)
        self.add(self.source, text='JSON 源码')

    def load(self, summary):
        self.summary = summary
        self.source.load(summary)
        self.load_visual(summary)

    def save(self):
        """统一走可视化页签的保存（含结构校验）。"""
        self.visual.save()

    def sync_source(self):
        """把可视化页签的当前内容同步到 JSON 源码页签。"""
        self.source.set_text(
            json.dumps(self.collect(), ensure_ascii=False, indent=2), saved=True)

    def is_dirty(self) -> bool:
        visual = getattr(self, 'visual', None)
        source = getattr(self, 'source', None)
        visual_dirty = bool(
            visual is not None and hasattr(visual, 'is_dirty') and visual.is_dirty())
        source_dirty = bool(
            source is not None and hasattr(source, 'is_dirty') and source.is_dirty())
        return visual_dirty or source_dirty


class JsonTab(ttk.Frame):
    """原始 JSON 编辑器（保留给高级用法）。"""

    def __init__(self, master, app, file):
        super().__init__(master, padding=12)
        self.app = app
        self.file = file
        self._baseline = ''
        toolbar = ttk.Frame(self)
        toolbar.pack(fill='x', pady=(0, 6))
        ttk.Button(toolbar, text='保存 JSON', command=self.save).pack(side='left')
        ttk.Button(toolbar, text='插入示例', command=self.example).pack(
            side='left', padx=(6, 0))
        ttk.Label(toolbar, text=file, foreground='#6b7280').pack(side='right')
        body = ttk.Frame(self)
        body.pack(fill='both', expand=True)
        self.text = tk.Text(body, font=('Consolas', 10), undo=True, wrap='none')
        yscroll = ttk.Scrollbar(body, orient='vertical', command=self.text.yview)
        xscroll = ttk.Scrollbar(body, orient='horizontal', command=self.text.xview)
        self.text.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.text.grid(row=0, column=0, sticky='nsew')
        yscroll.grid(row=0, column=1, sticky='ns')
        xscroll.grid(row=1, column=0, sticky='ew')
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)

    def set_text(self, content: str, *, saved: bool = False) -> None:
        self.text.delete('1.0', 'end')
        self.text.insert('1.0', content)
        if saved:
            self._baseline = content

    def mark_saved(self) -> None:
        self._baseline = self.text.get('1.0', 'end-1c')

    def is_dirty(self) -> bool:
        return self.text.get('1.0', 'end-1c') != self._baseline

    def load(self, summary):
        try:
            content, exists = core.read_text(summary['path'], self.file)
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return
        self.set_text(content if exists else self._example_text(), saved=True)

    def _example_text(self):
        if 'dashboard' in self.file:
            data = {
                'title': '经营看板',
                'components': [
                    {
                        'id': 'cash', 'type': 'number', 'title': '现金合计',
                        'bind': {'table': 'finance', 'fieldKey': 'cash', 'aggregate': 'sum'},
                    },
                    {'id': 'note', 'type': 'text', 'title': '说明', 'text': '在这里写看板说明'},
                ],
                'industries': {},
            }
        else:
            data = {
                'fields': [
                    {
                        'key': 'market_capacity', 'name': '市场容量', 'type': 'NUMBER',
                        'default': 100,
                    },
                ],
            }
        return json.dumps(data, ensure_ascii=False, indent=2)

    def example(self):
        self.set_text(self._example_text())

    def save(self):
        content = self.text.get('1.0', 'end-1c')
        try:
            parsed = json.loads(content or '{}')
        except ValueError as exc:
            messagebox.showerror(APP_TITLE, f'JSON 不合法：{exc}')
            return
        try:
            core.write_text(self.app.summary['path'], self.file,
                            json.dumps(parsed, ensure_ascii=False, indent=2))
            messagebox.showinfo(APP_TITLE, '已保存')
            self._baseline = content
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))


# ---------------------------------------------------------------- 仪表盘


class DashboardTab(ttk.Notebook, _SourceMixin):
    file = 'dashboard.json'

    def __init__(self, master, app):
        super().__init__(master)
        self.visual = _DashboardVisual(self, app)
        self.add(self.visual, text='可视化')
        self.build(app)
        self.select(0)

    def load_visual(self, summary):
        self.visual.load(summary)

    def collect(self):
        return self.visual.collect()


class _DashboardVisual(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=10)
        self.app = app
        self.summary = None
        self.data: dict = {'title': '', 'components': [], 'industries': {}}
        self.page = '通用'
        self.index: int | None = None
        self._loading = False
        self._saved_signature = ''

        top = ttk.Frame(self)
        top.pack(fill='x')
        ttk.Label(top, text='页面：').pack(side='left')
        self.page_var = tk.StringVar(value='通用')
        self.page_box = ttk.Combobox(top, textvariable=self.page_var, width=18,
                                     state='readonly')
        self.page_box.pack(side='left')
        self.page_box.bind('<<ComboboxSelected>>', lambda e: self._load_page())
        ttk.Button(top, text='新增产业页…', command=self._add_page).pack(
            side='left', padx=(8, 0))
        ttk.Button(top, text='删除产业页', command=self._del_page).pack(
            side='left', padx=(4, 0))
        ttk.Button(top, text='刷新字段', command=self._reload_catalog).pack(
            side='left', padx=(8, 0))
        ttk.Label(top, text='看板标题：').pack(side='left', padx=(16, 0))
        self.title_var = tk.StringVar()
        self.title_var.trace_add('write', lambda *a: self._on_title())
        ttk.Entry(top, textvariable=self.title_var, width=28).pack(side='left')

        body = ttk.Frame(self)
        body.pack(fill='both', expand=True, pady=(8, 6))
        body.columnconfigure(0, weight=0, minsize=640)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky='nsew')
        columns = ('id', 'type', 'title', 'zone', 'bind')
        self.tree = ttk.Treeview(left, columns=columns, show='headings', height=12)
        for column, title, width in (
            ('id', '组件 ID', 110), ('type', '类型', 80),
            ('title', '标题', 130), ('zone', '区域', 60), ('bind', '绑定', 190),
        ):
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width, anchor='w')
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', lambda e: self._on_select())
        buttons = ttk.Frame(left)
        buttons.pack(fill='x', pady=(6, 0))
        for text, command in (
                ('新增', self._add_component), ('复制', self._dup_component),
                ('删除', self._del_component), ('上移', lambda: self._move(-1)),
                ('下移', lambda: self._move(1))):
            ttk.Button(buttons, text=text, width=6, command=command).pack(
                side='left', padx=(0, 4))
        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky='nsew', padx=(10, 0))
        form = ttk.LabelFrame(right, text='组件属性', padding=8)
        form.pack(fill='x')
        self.var_id = tk.StringVar()
        self.var_title = tk.StringVar()
        self.var_type = tk.StringVar(value='number')
        self.var_zone = tk.StringVar(value='top')
        self.var_table = tk.StringVar(value='finance')
        self.var_field = tk.StringVar()
        self.var_field_display = tk.StringVar()
        self.field_display_map: dict[str, str] = {}
        self.field_key_display: dict[str, str] = {}
        self.var_agg = tk.StringVar(value='latest')
        self.var_max = tk.StringVar()
        self.var_suffix = tk.StringVar()
        self.var_desc = tk.StringVar()
        self.catalog: dict = {'fields': [], 'entityFields': [], 'financeFields': []}
        self.rows: dict[str, tuple[ttk.Frame, tk.Widget]] = {}

        def add_row(key, label, factory):
            row = ttk.Frame(form)
            row.pack(fill='x', pady=2)
            ttk.Label(row, text=label, width=12).pack(side='left')
            widget = factory(row)
            widget.pack(side='left', fill='x', expand=True)
            self.rows[key] = (row, widget)

        add_row('id', '组件 ID', lambda p: ttk.Entry(p, textvariable=self.var_id))
        add_row('title', '标题', lambda p: ttk.Entry(p, textvariable=self.var_title))
        add_row('type', '类型', lambda p: ttk.Combobox(
            p, textvariable=self.var_type, state='readonly',
            values=[COMPONENT_LABELS[t] for t in COMPONENT_TYPES]))
        add_row('zone', '区域', lambda p: ttk.Combobox(
            p, textvariable=self.var_zone, state='readonly',
            values=[ZONE_LABELS[z] for z in ZONES]))
        add_row('table', '数据表', lambda p: ttk.Combobox(
            p, textvariable=self.var_table, state='readonly',
            values=[BIND_LABELS[t] for t in BIND_TABLES]))
        add_row('field', '字段键', lambda p: ttk.Combobox(
            p, textvariable=self.var_field_display))
        add_row('agg', '聚合', lambda p: ttk.Combobox(
            p, textvariable=self.var_agg, state='readonly',
            values=[AGG_LABELS[a] for a in AGGREGATES]))
        add_row('max', '上限（gauge）', lambda p: ttk.Entry(p, textvariable=self.var_max))
        add_row('suffix', '单位后缀', lambda p: ttk.Entry(p, textvariable=self.var_suffix))
        add_row('desc', '说明', lambda p: ttk.Entry(p, textvariable=self.var_desc))
        self.text_row = ttk.Frame(form)
        self.text_row.pack(fill='both', expand=True, pady=2)
        ttk.Label(self.text_row, text='文本内容', width=12).pack(side='left', anchor='n')
        self.txt_text = tk.Text(self.text_row, height=4, wrap='word')
        self.txt_text.pack(side='left', fill='both', expand=True)

        for var in (self.var_id, self.var_title, self.var_type, self.var_zone,
                    self.var_table, self.var_field, self.var_agg, self.var_max,
                    self.var_suffix, self.var_desc):
            var.trace_add('write', lambda *a: self._commit_form())
        self.txt_text.bind('<KeyRelease>', lambda e: self._commit_form())
        self.field_box = self.rows['field'][1]
        self.field_box.bind('<<ComboboxSelected>>', lambda _e: self._on_field_pick())
        self.field_box.bind('<FocusOut>', lambda _e: self._on_field_pick())
        self.field_box.bind('<Return>', lambda _e: self._on_field_pick())

        ttk.Button(right, text='保存 dashboard.json', command=self.save).pack(
            anchor='e', pady=(6, 0))

        preview_frame = ttk.LabelFrame(self, text='预览（示意值）', padding=6)
        preview_frame.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(preview_frame, background='#eef1f5',
                                highlightthickness=0, height=190)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<Configure>', lambda e: self._draw_preview())

    # -- 数据访问 -------------------------------------------------
    def load(self, summary):
        self.summary = summary
        self._loading = True
        try:
            content, exists = core.read_text(summary['path'], 'dashboard.json')
            try:
                data = json.loads(content) if exists and content.strip() else {}
            except ValueError:
                data = {}
            if not isinstance(data, dict):
                data = {}
            self.data = {
                'title': str(data.get('title') or ''),
                'components': [c for c in (data.get('components') or [])
                               if isinstance(c, dict)],
                'industries': {
                    str(k): {'title': str((v or {}).get('title') or ''),
                             'components': [c for c in ((v or {}).get('components') or [])
                                            if isinstance(c, dict)]}
                    for k, v in (data.get('industries') or {}).items()
                    if isinstance(v, dict)
                },
            }
            self.title_var.set(self.data['title'])
            self.page = '通用'
            self._refresh_pages()
            self._load_page()
            self._reload_catalog()
        finally:
            self._loading = False
        self._saved_signature = _json_signature(self.collect())

    def is_dirty(self) -> bool:
        return _json_signature(self.collect()) != self._saved_signature

    def collect(self):
        return {
            'title': self.data.get('title') or '',
            'components': self.data.get('components') or [],
            'industries': {
                key: {'title': page.get('title') or '', 'components': page.get('components') or []}
                for key, page in (self.data.get('industries') or {}).items()
            },
        }

    def _components(self):
        if self.page == '通用':
            return self.data.setdefault('components', [])
        page = self.data.setdefault('industries', {}).setdefault(
            self.page, {'title': '', 'components': []})
        return page.setdefault('components', [])

    def _refresh_pages(self):
        values = ['通用'] + sorted(self.data.get('industries') or {})
        if self.page not in values:
            self.page = '通用'
        self.page_box.configure(values=values)
        self.page_var.set(self.page)
        industries = self.data.get('industries') or {}
        if self.page != '通用':
            industries.setdefault(self.page, {'title': '', 'components': []})
            self.title_var.set(industries[self.page].get('title') or '')
        else:
            self.title_var.set(self.data.get('title') or '')

    def _load_page(self):
        self.page = self.page_var.get() or '通用'
        self._loading = True
        try:
            if self.page == '通用':
                self.title_var.set(self.data.get('title') or '')
            else:
                page = (self.data.get('industries') or {}).get(self.page) or {}
                self.title_var.set(page.get('title') or '')
            self._refresh_tree()
            self._select_first()
        finally:
            self._loading = False

    def _refresh_tree(self):
        self.tree.delete(*self.tree.get_children())
        for i, component in enumerate(self._components()):
            bind = component.get('bind') or {}
            text = (f"{bind.get('table', '')} · {bind.get('fieldKey', '')} · "
                    f"{bind.get('aggregate', '')}" if component.get('type') != 'text' else '（文本）')
            self.tree.insert('', 'end', iid=str(i), values=(
                component.get('id', ''), component.get('type', ''),
                component.get('title', ''), component.get('zone', 'top'), text))

    def _select_first(self):
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children[0])
            self.tree.focus(children[0])
            self.index = 0
            self._load_form()
        else:
            self.index = None
            self._clear_form()
        self._draw_preview()

    def _on_select(self):
        selection = self.tree.selection()
        if not selection:
            return
        self.index = int(selection[0])
        self._load_form()

    def _current(self):
        components = self._components()
        if self.index is None or not (0 <= self.index < len(components)):
            return None
        return components[self.index]

    def _load_form(self):
        component = self._current()
        if component is None:
            return
        self._loading = True
        try:
            self.var_id.set(str(component.get('id') or ''))
            self.var_title.set(str(component.get('title') or ''))
            self.var_type.set(COMPONENT_LABELS.get(
                str(component.get('type') or 'number'), 'number'))
            self.var_zone.set(ZONE_LABELS.get(str(component.get('zone') or 'top'), '顶部 top'))
            bind = component.get('bind') or {}
            self.var_table.set(BIND_LABELS.get(str(bind.get('table') or 'finance'), '财务报表 finance'))
            field_key = str(bind.get('fieldKey') or '')
            self.var_field.set(field_key)
            self.var_field_display.set(
                self.field_key_display.get(field_key, field_key))
            self.var_agg.set(AGG_LABELS.get(str(bind.get('aggregate') or 'latest'), '最新 latest'))
            self.var_max.set(_fmt(bind.get('max')))
            self.var_suffix.set(str(component.get('suffix') or ''))
            self.var_desc.set(str(component.get('description') or ''))
            self.txt_text.delete('1.0', 'end')
            self.txt_text.insert('1.0', str(component.get('text') or ''))
            self._sync_visibility(str(component.get('type') or 'number'))
        finally:
            self._loading = False
        self._draw_preview()

    def _clear_form(self):
        self._loading = True
        try:
            for var in (self.var_id, self.var_title, self.var_field, self.var_max,
                        self.var_suffix, self.var_desc):
                var.set('')
            self.txt_text.delete('1.0', 'end')
            self._sync_visibility('number')
        finally:
            self._loading = False

    def _sync_visibility(self, component_type):
        """按组件类型显示/隐藏属性行，并保持固定顺序（pack 重新装回会排到末尾）。"""
        order = ('id', 'title', 'type', 'zone', 'table', 'field', 'agg',
                 'max', 'suffix', 'desc')
        for key in order:
            self.rows[key][0].pack_forget()
        self.text_row.pack_forget()
        for key in order:
            if key == 'max':
                visible = component_type == 'gauge'
            elif key in ('table', 'field', 'agg', 'suffix'):
                visible = component_type != 'text'
            else:
                visible = True
            if visible:
                self.rows[key][0].pack(fill='x', pady=2)
        if component_type == 'text':
            self.text_row.pack(fill='both', expand=True, pady=2)

    def _reload_catalog(self):
        """按当前比赛包的产业插件刷新「字段」下拉：列表显示字段名，存字段键。"""
        if not self.summary:
            return
        try:
            self.catalog = core.plugin_catalog(self.summary['path'])
        except Exception:
            self.catalog = {'fields': [], 'entityFields': [], 'financeFields': []}
        self.field_display_map = {}
        self.field_key_display = {}
        displays: list[str] = []
        fields = self.catalog.get('fields') or []
        name_count: dict[str, int] = {}
        for field in fields:
            name_count[field['name']] = name_count.get(field['name'], 0) + 1
        for field in fields:
            if field['key'] in self.field_key_display:
                continue
            display = field['name']
            if name_count.get(display, 0) > 1:
                display = f"{display}（{field['industryName'] or field['industryKey']}）"
            base = display
            suffix = 2
            while display in self.field_display_map:
                display = f'{base} {suffix}'
                suffix += 1
            self.field_display_map[display] = field['key']
            self.field_key_display[field['key']] = display
            displays.append(display)
        self.field_box.configure(values=displays)
        current = self.var_field.get().strip()
        self.var_field_display.set(self.field_key_display.get(current, current))

    def _field_info(self, key: str) -> dict | None:
        for field in self.catalog.get('fields') or []:
            if field['key'] == key:
                return field
        return None

    def _on_field_pick(self):
        text = self.var_field_display.get().strip()
        key = self.field_display_map.get(text, text)
        if key != self.var_field.get():
            self.var_field.set(key)
        info = self._field_info(key)
        if info:
            table = info.get('table') or 'entity'
            self.var_table.set(BIND_LABELS.get(table, BIND_LABELS['entity']))
        self._commit_form()

    def _on_title(self):
        if self._loading or self.summary is None:
            return
        if self.page == '通用':
            self.data['title'] = self.title_var.get()
        else:
            page = self.data.setdefault('industries', {}).setdefault(
                self.page, {'title': '', 'components': []})
            page['title'] = self.title_var.get()

    def _commit_form(self):
        if self._loading or self.summary is None:
            return
        component = self._current()
        if component is None:
            return
        component_type = {v: k for k, v in COMPONENT_LABELS.items()}.get(
            self.var_type.get(), 'number')
        component['title'] = self.var_title.get().strip()
        component_id = self.var_id.get().strip()
        if not component_id:
            base = slug_key(component['title'], 'component')
            taken = {str(item.get('id') or '') for item in self._components()
                     if item is not component}
            component_id = base
            suffix = 2
            while component_id in taken:
                component_id = f'{base}_{suffix}'
                suffix += 1
        component['id'] = component_id
        component['type'] = component_type
        component['zone'] = {v: k for k, v in ZONE_LABELS.items()}.get(self.var_zone.get(), 'top')
        if component_type == 'text':
            component.pop('bind', None)
            component['text'] = self.txt_text.get('1.0', 'end-1c')
        else:
            component.pop('text', None)
            bind = component.setdefault('bind', {})
            bind['table'] = {v: k for k, v in BIND_LABELS.items()}.get(
                self.var_table.get(), 'finance')
            bind['fieldKey'] = self.var_field.get().strip()
            bind['aggregate'] = {v: k for k, v in AGG_LABELS.items()}.get(
                self.var_agg.get(), 'latest')
            if component_type == 'gauge':
                raw_max = self.var_max.get().strip()
                if raw_max:
                    try:
                        value = float(raw_max)
                        bind['max'] = int(value) if value.is_integer() else value
                    except ValueError:
                        bind.pop('max', None)
                else:
                    bind.pop('max', None)
            else:
                bind.pop('max', None)
            suffix = self.var_suffix.get().strip()
            if suffix:
                component['suffix'] = suffix
            else:
                component.pop('suffix', None)
        description = self.var_desc.get().strip()
        if description:
            component['description'] = description
        else:
            component.pop('description', None)
        self._sync_visibility(component_type)
        self._refresh_tree()
        if self.index is not None and self.tree.exists(str(self.index)):
            self.tree.selection_set(str(self.index))
        self._draw_preview()

    # -- 组件操作 -------------------------------------------------
    def _add_component(self):
        components = self._components()
        suffix = 1
        existing = {str(c.get('id')) for c in components}
        while f'component_{suffix}' in existing:
            suffix += 1
        components.append({
            'id': '', 'type': 'number', 'title': '',
            'zone': 'top',
            'bind': {'table': 'finance', 'fieldKey': '', 'aggregate': 'latest'},
        })
        self.index = len(components) - 1
        self._refresh_tree()
        self.tree.selection_set(str(self.index))
        self.tree.see(str(self.index))
        self._load_form()

    def _dup_component(self):
        component = self._current()
        if component is None:
            return
        clone = json.loads(json.dumps(component))
        base = str(clone.get('id') or 'component') + '_copy'
        existing = {str(item.get('id') or '') for item in self._components()}
        candidate = base
        suffix = 2
        while candidate in existing:
            candidate = f'{base}{suffix}'
            suffix += 1
        clone['id'] = candidate
        self._components().insert(self.index + 1, clone)
        self.index += 1
        self._refresh_tree()
        self.tree.selection_set(str(self.index))
        self._load_form()

    def _del_component(self):
        if self.index is None:
            return
        components = self._components()
        components.pop(self.index)
        self.index = min(self.index, len(components) - 1) if components else None
        self._refresh_tree()
        self._select_first()

    def _move(self, delta):
        if self.index is None:
            return
        components = self._components()
        target = self.index + delta
        if 0 <= target < len(components):
            components[self.index], components[target] = (
                components[target], components[self.index])
            self.index = target
            self._refresh_tree()
            self.tree.selection_set(str(self.index))
            self.tree.see(str(self.index))
            self._draw_preview()

    def _add_page(self):
        options = [item['key'] for item in (core.plugin_catalog(self.summary['path'])
                                            .get('industries') or [])] if self.summary else []
        key = ask_choice(self, '新增产业页签',
                         '对应产业插件 INDUSTRY_KEY：', options)
        if not key:
            return
        key = key.strip()
        industries = self.data.setdefault('industries', {})
        industries.setdefault(key, {'title': key, 'components': []})
        self.page = key
        self._refresh_pages()
        self._load_page()

    def _del_page(self):
        if self.page == '通用':
            messagebox.showinfo(APP_TITLE, '「通用」页签不能删除')
            return
        if not messagebox.askyesno(APP_TITLE, f'删除产业页「{self.page}」？'):
            return
        (self.data.get('industries') or {}).pop(self.page, None)
        self.page = '通用'
        self._refresh_pages()
        self._load_page()

    def save(self):
        problems = self._problems()
        if problems:
            messagebox.showerror(APP_TITLE, '保存前请先修正：\n\n' + '\n'.join(problems))
            return
        try:
            core.write_text(self.app.summary['path'], 'dashboard.json',
                            json.dumps(self.collect(), ensure_ascii=False, indent=2))
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return
        self._saved_signature = _json_signature(self.collect())
        self.master.sync_source()
        messagebox.showinfo(APP_TITLE, 'dashboard.json 已保存')

    def _problems(self):
        """按比赛包规范检查 dashboard 结构（与 package-tools check 一致）。"""
        problems: list[str] = []
        scopes = [('通用', self.data.get('components') or [])]
        for key, page in (self.data.get('industries') or {}).items():
            scopes.append((f'产业 {key}', page.get('components') or []))
        seen_ids: set[str] = set()
        for scope, components in scopes:
            for component in components:
                component_id = str(component.get('id') or '').strip()
                label = component_id or '(无 id)'
                if not component_id:
                    problems.append(f'{scope}：有组件缺 id')
                elif component_id in seen_ids:
                    problems.append(f'{scope}：组件 id 重复 {component_id}')
                seen_ids.add(component_id)
                if not str(component.get('title') or '').strip():
                    problems.append(f'{scope}：组件 {label} 缺标题')
                component_type = str(component.get('type') or '')
                if component_type not in COMPONENT_TYPES:
                    problems.append(f'{scope}：组件 {label} 类型非法 {component_type}')
                elif component_type != 'text':
                    bind = component.get('bind') or {}
                    if bind.get('table') not in BIND_TABLES:
                        problems.append(f'{scope}：组件 {label} 的 bind.table 非法')
                    if not str(bind.get('fieldKey') or '').strip():
                        problems.append(f'{scope}：组件 {label} 未绑定字段键')
                    if bind.get('aggregate') not in AGGREGATES:
                        problems.append(f'{scope}：组件 {label} 的 bind.aggregate 非法')
                if str(component.get('zone') or 'top') not in ZONES:
                    problems.append(f'{scope}：组件 {label} 的 zone 非法')
        return problems


    # -- 预览 -----------------------------------------------------
    def _draw_preview(self):
        canvas = self.canvas
        canvas.delete('all')
        width = canvas.winfo_width() or 700
        components = self._components()
        top = [c for c in components if (c.get('zone') or 'top') == 'top']
        bottom = [c for c in components if (c.get('zone') or 'top') == 'bottom']
        y = 8
        canvas.create_text(12, y, anchor='nw', text=self.title_var.get() or '（未设置看板标题）',
                           font=FONT_BOLD, fill=CARD_TITLE)
        y += 26
        for zone, items in (('top', top), ('bottom', bottom)):
            if not items:
                continue
            canvas.create_text(12, y, anchor='nw', text=ZONE_LABELS[zone],
                               font=('Microsoft YaHei', 9), fill='#6b7280')
            y += 18
            x = 12
            for component in items:
                card_w, card_h = 168, 76
                if x + card_w > width - 12:
                    x = 12
                    y += card_h + 10
                self._draw_card(x, y, card_w, card_h, component)
                x += card_w + 10
            y += 76 + 14
        self.canvas.configure(scrollregion=(0, 0, width, y + 8))

    def _draw_card(self, x, y, w, h, component):
        canvas = self.canvas
        component_type = str(component.get('type') or 'number')
        canvas.create_rectangle(x, y, x + w, y + h, fill=CARD_BG, outline=CARD_LINE)
        canvas.create_text(x + 10, y + 8, anchor='nw', text=str(component.get('title') or '（无标题）'),
                           font=('Microsoft YaHei', 9), fill=CARD_TITLE)
        bind = component.get('bind') or {}
        if component_type == 'text':
            canvas.create_text(x + 10, y + 28, anchor='nw', width=w - 20,
                               text=str(component.get('text') or ''), font=('Microsoft YaHei', 8),
                               fill='#4b5563')
            return
        value = self._sample_value(component_type, bind)
        if component_type == 'number':
            canvas.create_text(x + 10, y + 46, anchor='w', text=value,
                               font=('Consolas', 16, 'bold'), fill=CARD_VALUE)
        elif component_type == 'gauge':
            max_value = float(bind.get('max') or 100) or 100
            ratio = float(bind.get('_ratio', 0.62))
            canvas.create_arc(x + 10, y + 26, x + 80, y + 66, start=180, extent=-180,
                              style='arc', outline=CARD_LINE, width=8)
            canvas.create_arc(x + 10, y + 26, x + 80, y + 66, start=180,
                              extent=-180 * ratio, style='arc', outline=CARD_VALUE, width=8)
            canvas.create_text(x + 46, y + 46, text=f'{ratio * max_value:.0f}',
                               font=('Consolas', 11, 'bold'), fill=CARD_VALUE)
            canvas.create_text(x + 88, y + 46, anchor='w', text=f'max {max_value:g}',
                               font=('Microsoft YaHei', 8), fill='#6b7280')
        else:
            for i in range(3):
                ty = y + 30 + i * 14
                canvas.create_line(x + 10, ty + 10, x + w - 10, ty + 10, fill='#e5e7eb')
                canvas.create_text(x + 10, ty, anchor='nw', text=f'公司 {i + 1}',
                                   font=('Microsoft YaHei', 8), fill='#6b7280')
                canvas.create_text(x + w - 10, ty, anchor='ne', text=f'{(i + 1) * 120 + 30}',
                                   font=('Consolas', 8), fill=CARD_VALUE)

    def _sample_value(self, component_type, bind):
        suffix = ''
        return '1,234' + (f' {suffix}' if suffix else '')


# ------------------------------------------------------------ 区域字段


class RegionsTab(ttk.Notebook, _SourceMixin):
    file = 'region-fields.json'

    def __init__(self, master, app):
        super().__init__(master)
        self.visual = _RegionsVisual(self, app)
        self.add(self.visual, text='可视化')
        self.build(app)
        self.select(0)

    def load_visual(self, summary):
        self.visual.load(summary)

    def collect(self):
        return self.visual.collect()


class _RegionsVisual(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=10)
        self.app = app
        self.summary = None
        self.data: dict = {'fields': []}
        self.index: int | None = None
        self._loading = False
        self._saved_signature = ''

        body = ttk.Frame(self)
        body.pack(fill='both', expand=True)
        body.columnconfigure(0, weight=0, minsize=680)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky='nsew')
        columns = ('key', 'name', 'type', 'default', 'visible')
        self.tree = ttk.Treeview(left, columns=columns, show='headings', height=14)
        for column, title, width in (
            ('key', '字段 key', 130), ('name', '名称', 110), ('type', '类型', 70),
            ('default', '默认值', 80), ('visible', '展示', 60),
        ):
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width, anchor='w')
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', lambda e: self._on_select())
        buttons = ttk.Frame(left)
        buttons.pack(fill='x', pady=(6, 0))
        for text, command in (('新增', self._add_field), ('删除', self._del_field),
                              ('上移', lambda: self._move(-1)),
                              ('下移', lambda: self._move(1))):
            ttk.Button(buttons, text=text, width=6, command=command).pack(
                side='left', padx=(0, 4))
        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky='nsew', padx=(10, 0))
        form = ttk.LabelFrame(right, text='字段属性', padding=8)
        form.pack(fill='x')

        self.var_key = tk.StringVar()
        self.var_name = tk.StringVar()
        self.var_type = tk.StringVar(value='NUMBER')
        self.var_default = tk.StringVar()
        self.var_formula = tk.StringVar()
        self.var_visible = tk.BooleanVar(value=True)
        self.var_timer = tk.BooleanVar(value=False)
        self.var_timer_trigger = tk.StringVar(value='财年开始')
        self.var_timer_op = tk.StringVar(value='设置为')
        self.var_timer_value = tk.StringVar()
        self.var_timer_field = tk.StringVar()
        self._auto_key = True
        key_row = ttk.Frame(form)
        key_row.pack(fill='x', pady=2)
        ttk.Label(key_row, text='字段 key', width=10).pack(side='left')
        ttk.Label(key_row, textvariable=self.var_key,
                  foreground='#1d4ed8').pack(side='left')
        ttk.Label(key_row, text='（按名称自动生成）',
                  foreground='#6b7280').pack(side='left', padx=(6, 0))
        for label, factory in (
            ('名称', lambda p: ttk.Entry(p, textvariable=self.var_name)),
            ('类型', lambda p: ttk.Combobox(
                p, textvariable=self.var_type, state='readonly', values=list(FIELD_TYPES))),
            ('默认值', lambda p: ttk.Combobox(p, textvariable=self.var_default)),
        ):
            row = ttk.Frame(form)
            row.pack(fill='x', pady=2)
            ttk.Label(row, text=label, width=10).pack(side='left')
            widget = factory(row)
            widget.pack(side='left', fill='x', expand=True)
            if label == '默认值':
                self.default_box = widget
            elif label == '类型':
                self.type_box = widget
        formula_row = ttk.Frame(form)
        formula_row.pack(fill='x', pady=2)
        ttk.Label(formula_row, text='公式', width=10).pack(side='left')
        ttk.Entry(formula_row, textvariable=self.var_formula, state='readonly').pack(
            side='left', fill='x', expand=True)
        ttk.Button(formula_row, text='可视化编辑…', command=self._open_formula).pack(
            side='left', padx=(6, 0))
        visible_row = ttk.Frame(form)
        visible_row.pack(fill='x', pady=2)
        ttk.Label(visible_row, text='展示', width=10).pack(side='left')
        ttk.Checkbutton(
            visible_row, text='在区域总览展示（取消勾选则不显示）',
            variable=self.var_visible,
        ).pack(side='left')
        timer_row = ttk.Frame(form)
        timer_row.pack(fill='x', pady=2)
        ttk.Label(timer_row, text='财年定时器', width=10).pack(side='left')
        ttk.Checkbutton(timer_row, text='启用', variable=self.var_timer).pack(side='left')
        ttk.Label(timer_row, text='触发时机').pack(side='left', padx=(10, 4))
        ttk.Combobox(
            timer_row, textvariable=self.var_timer_trigger, state='readonly',
            width=10, values=list(TIMER_TRIGGER_LABELS.values()),
        ).pack(side='left')
        timer_action_row = ttk.Frame(form)
        timer_action_row.pack(fill='x', pady=2)
        ttk.Label(timer_action_row, text='操作', width=10).pack(side='left')
        ttk.Combobox(
            timer_action_row, textvariable=self.var_timer_op, state='readonly',
            width=10, values=list(TIMER_OP_LABELS.values()),
        ).pack(side='left')
        ttk.Label(timer_action_row, text='值').pack(side='left', padx=(10, 4))
        ttk.Entry(timer_action_row, textvariable=self.var_timer_value).pack(
            side='left', fill='x', expand=True)
        timer_ref_row = ttk.Frame(form)
        timer_ref_row.pack(fill='x', pady=2)
        ttk.Label(timer_ref_row, text='引用字段', width=10).pack(side='left')
        self.timer_field_box = ttk.Combobox(
            timer_ref_row, textvariable=self.var_timer_field, state='readonly',
            values=[''])
        self.timer_field_box.pack(side='left', fill='x', expand=True)
        ttk.Label(form, text='默认值写法：布尔 true/false，数字 100，文本直接写，日期 2026-01-01；'
                             '定时器仅 NUMBER 可增加/减少，启用时值或引用字段必填；'
                             '引用字段优先于固定值，公式字段不能配置定时器',
                  foreground='#6b7280', wraplength=300).pack(anchor='w', pady=(2, 6))
        self.type_box.bind('<<ComboboxSelected>>', lambda _e: self._on_type_change())
        self.default_box.configure(state='normal')
        self.var_name.trace_add('write', lambda *a: self._auto_generate_key())

        ttk.Button(right, text='保存 region-fields.json', command=self.save).pack(
            anchor='e', pady=(10, 0))

        preview = ttk.LabelFrame(self, text='预览', padding=6)
        preview.pack(fill='x', pady=(8, 0))
        self.preview = tk.Text(preview, height=6, wrap='word', state='disabled',
                               font=('Microsoft YaHei', 9))
        self.preview.pack(fill='both', expand=True)

        for var in (self.var_key, self.var_name, self.var_type, self.var_default,
                    self.var_visible, self.var_timer, self.var_timer_trigger,
                    self.var_timer_op, self.var_timer_value, self.var_timer_field):
            var.trace_add('write', lambda *a: self._commit_form())

    # -- 数据 -----------------------------------------------------
    def load(self, summary):
        self.summary = summary
        self._loading = True
        try:
            content, exists = core.read_text(summary['path'], 'region-fields.json')
            try:
                data = json.loads(content) if exists and content.strip() else {}
            except ValueError:
                data = {}
            fields = [f for f in ((data or {}).get('fields') or []) if isinstance(f, dict)]
            for field in fields:
                field.pop('condition', None)
            self.data = {'fields': fields}
            self._refresh_tree()
            self.index = 0 if fields else None
            if self.index is not None:
                self.tree.selection_set('0')
                self._load_form()
            else:
                self._clear_form()
            self._draw_preview()
        finally:
            self._loading = False
        self._saved_signature = _json_signature(self.collect())

    def is_dirty(self) -> bool:
        return _json_signature(self.collect()) != self._saved_signature

    def collect(self):
        return {'fields': self.data.get('fields') or []}

    def _refresh_tree(self):
        self.tree.delete(*self.tree.get_children())
        for i, field in enumerate(self.data.get('fields') or []):
            self.tree.insert('', 'end', iid=str(i), values=(
                field.get('key', ''), field.get('name', ''), field.get('type', ''),
                _fmt(field.get('default')),
                '展示' if field.get('visible', True) is not False else '隐藏'))

    def _current(self):
        fields = self.data.get('fields') or []
        if self.index is None or not (0 <= self.index < len(fields)):
            return None
        return fields[self.index]

    def _on_select(self):
        selection = self.tree.selection()
        if not selection:
            return
        self.index = int(selection[0])
        self._load_form()

    def _load_form(self):
        field = self._current()
        if field is None:
            return
        self._loading = True
        try:
            self.var_key.set(str(field.get('key') or ''))
            self.var_name.set(str(field.get('name') or ''))
            self.var_type.set(str(field.get('type') or 'NUMBER'))
            self.var_default.set(_fmt(field.get('default')))
            self.var_formula.set(str(field.get('formula') or ''))
            self.var_visible.set(field.get('visible', True) is not False)
            self.var_timer.set(bool(field.get('timerEnabled')))
            trigger_code = str(field.get('timerTrigger') or 'FY_START').upper()
            self.var_timer_trigger.set(TIMER_TRIGGER_LABELS.get(trigger_code, trigger_code))
            op_code = str(field.get('timerOp') or '').upper()
            self.var_timer_op.set(TIMER_OP_LABELS.get(op_code, op_code) if op_code else '')
            self.var_timer_value.set(_fmt(field.get('timerValue')))
            self.var_timer_field.set(str(field.get('timerValueField') or ''))
            self._refresh_timer_field_choices()
            self._on_type_change()
            self._auto_key = not str(field.get('key') or '').strip()
        finally:
            self._loading = False

    def _refresh_timer_field_choices(self, index=None):
        box = getattr(self, 'timer_field_box', None)
        if box is None:
            return
        if index is None:
            index = self.index
        values = ['']
        for field_index, field in enumerate(self.data.get('fields') or []):
            key = str(field.get('key') or '').strip()
            if field_index != index and key:
                values.append(key)
        current = self.var_timer_field.get().strip()
        if current and current not in values:
            values.append(current)
        box.configure(values=values)

    def _clear_form(self):
        self._loading = True
        try:
            for var in (self.var_key, self.var_name, self.var_default,
                        self.var_formula, self.var_timer_value, self.var_timer_field):
                var.set('')
            self.var_timer.set(False)
            self.var_timer_trigger.set('财年开始')
            self.var_timer_op.set('设置为')
            self.var_visible.set(True)
            self._auto_key = True
        finally:
            self._loading = False

    def _open_formula(self):
        keys = [('consumerDemand', '消费者需求（自动聚合）')]
        keys += [(str(field.get('key') or ''), str(field.get('name') or ''))
                 for index, field in enumerate(self.data.get('fields') or [])
                 if index != self.index and field.get('key')]
        editor = FormulaEditor(self, keys, self.var_formula.get(), self.var_formula.set)
        self.wait_window(editor)
        self._commit_form()

    def _auto_generate_key(self):
        """名称变了就给新字段生成英文 key；已有字段保持原 key，避免引用失效。"""
        if self._loading or not self._auto_key:
            return
        base = slug_key(self.var_name.get(), 'field')
        taken = {str(field.get('key') or '') for index, field in enumerate(
            self.data.get('fields') or []) if index != self.index}
        key = base
        suffix = 2
        while key in taken:
            key = f'{base}_{suffix}'
            suffix += 1
        self.var_key.set(key)

    def _on_type_change(self):
        if str(self.var_type.get()).upper() == 'BOOL':
            self.default_box.configure(values=['true', 'false'], state='readonly')
        else:
            self.default_box.configure(values=[], state='normal')

    def _commit_form(self):
        if self._loading or self.summary is None:
            return
        field = self._current()
        if field is None:
            return
        field['key'] = self.var_key.get().strip()
        field['name'] = self.var_name.get().strip()
        field['type'] = self.var_type.get().strip() or 'NUMBER'
        default_text = self.var_default.get().strip()
        if default_text:
            field['default'] = _parse_literal(default_text)
        else:
            field.pop('default', None)
        formula = self.var_formula.get().strip()
        if formula:
            field['formula'] = formula
        else:
            field.pop('formula', None)
        if self.var_visible.get():
            field.pop('visible', None)
        else:
            field['visible'] = False
        if self.var_timer.get():
            field['timerEnabled'] = True
            trigger_label = self.var_timer_trigger.get()
            field['timerTrigger'] = (
                TIMER_TRIGGER_CODES.get(trigger_label, trigger_label) or 'FY_START')
            op_label = self.var_timer_op.get()
            op_code = TIMER_OP_CODES.get(op_label, op_label)
            if op_code:
                field['timerOp'] = op_code
            else:
                field.pop('timerOp', None)
            source_key = self.var_timer_field.get().strip()
            if source_key:
                field['timerValueField'] = source_key
                field.pop('timerValue', None)
            else:
                field.pop('timerValueField', None)
                timer_value = _parse_field_literal(
                    field.get('type') or 'NUMBER', self.var_timer_value.get())
                if timer_value is None:
                    field.pop('timerValue', None)
                else:
                    field['timerValue'] = timer_value
        else:
            for timer_key in (
                    'timerEnabled', 'timerTrigger', 'timerOp', 'timerValue',
                    'timerValueField'):
                field.pop(timer_key, None)
        field.pop('condition', None)
        self._refresh_tree()
        if self.index is not None and self.tree.exists(str(self.index)):
            self.tree.selection_set(str(self.index))
        self._draw_preview()

    def _add_field(self):
        self._commit_form()
        fields = self.data.setdefault('fields', [])
        fields.append({'key': '', 'name': '', 'type': 'NUMBER', 'default': 0})
        self.index = len(fields) - 1
        self._auto_key = True
        self._refresh_tree()
        self.tree.selection_set(str(self.index))
        self.tree.see(str(self.index))
        self._load_form()

    def _del_field(self):
        if self.index is None:
            return
        fields = self.data.get('fields') or []
        fields.pop(self.index)
        self.index = min(self.index, len(fields) - 1) if fields else None
        self._refresh_tree()
        if self.index is not None:
            self.tree.selection_set(str(self.index))
            self._load_form()
        else:
            self._clear_form()
        self._draw_preview()

    def _move(self, delta):
        if self.index is None:
            return
        fields = self.data.get('fields') or []
        target = self.index + delta
        if 0 <= target < len(fields):
            fields[self.index], fields[target] = fields[target], fields[self.index]
            self.index = target
            self._refresh_tree()
            self.tree.selection_set(str(self.index))
            self.tree.see(str(self.index))

    def save(self):
        fields = self.data.get('fields') or []
        problems = []
        seen = set()
        for field in fields:
            key = str(field.get('key') or '').strip()
            if not key:
                problems.append('有字段 key 为空')
            elif not re.fullmatch(r'[A-Za-z0-9_]+', key):
                problems.append(f'字段 key 只能字母/数字/下划线：{key}')
            elif key in seen:
                problems.append(f'字段 key 重复：{key}')
            seen.add(key)
            if not str(field.get('name') or '').strip():
                problems.append(f'字段 {key or "(空)"} 缺名称')
            if field.get('type') not in FIELD_TYPES:
                problems.append(f'字段 {key} 类型非法：{field.get("type")}')
            if 'visible' in field and not isinstance(field.get('visible'), bool):
                problems.append(f'字段 {key} 的 visible 必须是布尔值')
        problems.extend(_region_formula_problems(fields))
        problems.extend(_region_timer_problems(fields))
        if problems:
            messagebox.showerror(APP_TITLE, '保存前请先修正：\n\n' + '\n'.join(problems))
            return
        try:
            core.write_text(self.app.summary['path'], 'region-fields.json',
                            json.dumps(self.collect(), ensure_ascii=False, indent=2))
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return
        self._saved_signature = _json_signature(self.collect())
        self.master.sync_source()
        messagebox.showinfo(APP_TITLE, 'region-fields.json 已保存')


    def _draw_preview(self):
        fields = self.data.get('fields') or []
        lines = [f'共 {len(fields)} 个区域字段（比赛级，所有区域共用定义）',
                 '公式内置字段：consumerDemand = 该区域需求栏合计', '']
        for field in fields:
            formula = str(field.get('formula') or '').strip()
            timer_text = ''
            if field.get('timerEnabled'):
                trigger_code = str(field.get('timerTrigger') or 'FY_START').upper()
                trigger_label = TIMER_TRIGGER_LABELS.get(trigger_code, trigger_code)
                op_code = str(field.get('timerOp') or '').upper()
                op_label = TIMER_OP_LABELS.get(op_code, op_code or '未配置')
                source_field = str(field.get('timerValueField') or '').strip()
                timer_value = (f'引用 {source_field}' if source_field
                               else _fmt(field.get('timerValue')) or '—')
                timer_text = f"　定时：{trigger_label} {op_label} {timer_value}"
            lines.append(
                f"· {field.get('name') or '(未命名)'}（{field.get('key')}）"
                f"　{field.get('type')}　默认 {_fmt(field.get('default')) or '—'}"
                + (f"　公式：{formula}" if formula else '')
                + timer_text
                + ('　（隐藏）' if field.get('visible', True) is False else ''))
        self.preview.configure(state='normal')
        self.preview.delete('1.0', 'end')
        self.preview.insert('1.0', '\n'.join(lines))
        self.preview.configure(state='disabled')


FORMULA_FUNCTION_NAMES = {'IF', 'round', 'min', 'max', 'abs', 'sqrt', 'pow', 'log', 'ln'}
BUILTIN_FORMULA_FIELDS = {'consumerDemand': '消费者需求（自动聚合）'}


def _formula_references(expr: str) -> set[str]:
    tree = ast.parse(expr, mode='eval')
    return {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} - FORMULA_FUNCTION_NAMES


def _region_formula_problems(fields: list[dict]) -> list[str]:
    """保存前检查区域字段公式：只能 NUMBER、只引用已定义字段、不能循环。"""
    problems: list[str] = []
    keys = {str(field.get('key') or '') for field in fields if field.get('key')}
    formulas: dict[str, set[str]] = {}
    for field in fields:
        formula = str(field.get('formula') or '').strip()
        if not formula:
            continue
        key = str(field.get('key') or '')
        if str(field.get('type') or '').upper() != 'NUMBER':
            problems.append(f'字段 {key}：只有 NUMBER 字段可以写公式')
            continue
        try:
            refs = _formula_references(formula)
        except SyntaxError as exc:
            problems.append(f'字段 {key}：公式语法错误（{exc.msg}）')
            continue
        unknown = sorted(ref for ref in refs
                         if ref not in keys and ref not in BUILTIN_FORMULA_FIELDS)
        if unknown:
            problems.append(f'字段 {key}：公式引用了未定义字段 {unknown}')
        formulas[key] = refs
    # 循环检测
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(key: str, path: list[str]) -> None:
        if key in done:
            return
        if key in visiting:
            problems.append(f'公式循环引用：{" → ".join(path + [key])}')
            return
        visiting.add(key)
        for ref in formulas.get(key, set()):
            if ref in formulas:
                visit(ref, path + [key])
        visiting.discard(key)
        done.add(key)

    for key in list(formulas):
        visit(key, [])
    return problems


def _region_timer_problems(fields: list[dict]) -> list[str]:
    """保存前检查区域字段财年定时器配置。"""
    problems: list[str] = []
    field_types = {
        str(field.get('key') or '').strip(): str(field.get('type') or 'NUMBER').upper()
        for field in fields if str(field.get('key') or '').strip()
    }
    for field in fields:
        problem = _timer_problem(field, field_types)
        if problem:
            key = str(field.get('key') or '(空)')
            problems.append(f'字段 {key} {problem}')
    return problems


def ask_choice(master, title: str, prompt: str, options: list[str]) -> str:
    """下拉选择对话框：有候选时下拉（可手填），没有候选时退化为纯输入。"""
    if not options:
        return simpledialog.askstring(APP_TITLE, prompt, parent=master) or ''
    window = tk.Toplevel(master)
    window.title(title)
    window.transient(master.winfo_toplevel())
    try:
        window.grab_set()
    except Exception:
        logger.debug('grab_set 失败', exc_info=True)
    window.resizable(False, False)
    body = ttk.Frame(window, padding=12)
    body.pack(fill='both', expand=True)
    ttk.Label(body, text=prompt, wraplength=340, justify='left').pack(anchor='w')
    var = tk.StringVar(value=options[0])
    box = ttk.Combobox(body, textvariable=var, values=options, width=36)
    box.pack(fill='x', pady=(8, 0))
    box.focus_set()
    result = {'value': ''}

    def ok():
        result['value'] = var.get().strip()
        window.destroy()

    buttons = ttk.Frame(body)
    buttons.pack(fill='x', pady=(10, 0))
    ttk.Button(buttons, text='取消', command=window.destroy).pack(side='right', padx=(6, 0))
    ttk.Button(buttons, text='确定', command=ok).pack(side='right')
    window.bind('<Return>', lambda _e: ok())
    window.bind('<Escape>', lambda _e: window.destroy())
    master.wait_window(window)
    return result['value']
