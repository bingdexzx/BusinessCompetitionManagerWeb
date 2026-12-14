"""比赛包工坊：可视化测试用例与本地试跑。

测试文件固定为工作区里的 ``tests/cases.json``，格式就是 package-tools test / SDK runner
使用的用例格式，可以直接用命令行再跑一遍。
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import os
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import core
import editors
import plugin_source

APP_TITLE = 'BCM 比赛包工坊'
FONT_MONO = ('Consolas', 10)
FIELD_TYPES = ('NUMBER', 'TEXT', 'BOOL', 'DATE', 'DICT', 'LIST')
CASE_RESERVED = {'name', 'contract', 'parties', 'inputs', 'field_types'}


def _parse_number(text, label: str = '数值'):
    value = str(text).strip()
    if not value:
        raise ValueError(f'{label}不能为空')
    try:
        number = float(value)
    except ValueError as exc:
        raise ValueError(f'{label}不是数字：{text}') from exc
    if number.is_integer() and abs(number) < 1e15:
        return int(number)
    return number


def _bound_error(value, field: dict, label: str) -> str:
    for bound, word, less in (('min', '不能小于', True), ('max', '不能大于', False)):
        limit = field.get(bound)
        if isinstance(limit, bool) or not isinstance(limit, (int, float)):
            continue
        if (value < limit) if less else (value > limit):
            return f'{label}{word} {limit}'
    return ''


def _normalize_field_type(kind) -> str:
    kind = str(kind or '').strip().upper()
    if kind in ('BOOL', 'BOOLEAN'):
        return 'BOOL'
    if kind in FIELD_TYPES:
        return kind
    return ''


def _infer_field_type(value) -> str:
    if isinstance(value, bool):
        return 'BOOL'
    if isinstance(value, (int, float)):
        return 'NUMBER'
    if isinstance(value, dict):
        return 'DICT'
    if isinstance(value, list):
        return 'LIST'
    return 'TEXT'


def _case_field_type(field_types, role: str, company: str, field: str, value) -> str:
    if isinstance(field_types, dict):
        direct = field_types.get(field)
        if isinstance(direct, str):
            kind = _normalize_field_type(direct)
            if kind:
                return kind
        for key in (role, company):
            if not key:
                continue
            per = field_types.get(key)
            if isinstance(per, dict) and isinstance(per.get(field), str):
                kind = _normalize_field_type(per[field])
                if kind:
                    return kind
    return _infer_field_type(value)


def _value_to_text(kind: str, value) -> str:
    kind = str(kind or '').upper()
    if kind in ('DICT', 'LIST'):
        return json.dumps(value, ensure_ascii=False)
    if kind in ('BOOL', 'BOOLEAN'):
        return 'true' if value else 'false'
    if value is None:
        return ''
    return str(value)


def _parse_typed_value(kind: str, text: str):
    kind = str(kind or '').upper()
    if kind == 'NUMBER':
        return _parse_number(text, '字段值')
    if kind in ('BOOL', 'BOOLEAN'):
        value = str(text).strip().lower()
        if value in ('true', '1', 'yes', 'y', '是'):
            return True
        if value in ('false', '0', 'no', 'n', '否'):
            return False
        raise ValueError('BOOL 字段请填 true/false 或 是/否')
    if kind == 'DICT':
        try:
            value = json.loads(text)
        except ValueError as exc:
            raise ValueError(f'DICT 字段需写 JSON 对象：{exc}') from exc
        if not isinstance(value, dict):
            raise ValueError('DICT 字段的值必须是 JSON 对象')
        return value
    if kind == 'LIST':
        try:
            value = json.loads(text)
        except ValueError as exc:
            raise ValueError(f'LIST 字段需写 JSON 数组：{exc}') from exc
        if not isinstance(value, list):
            raise ValueError('LIST 字段的值必须是 JSON 数组')
        return value
    return '' if text is None else str(text)


def _brief(kind: str, value, limit: int = 70) -> str:
    text = _value_to_text(kind, value)
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _normalize_case_parties(case: dict) -> dict:
    """把 parties 的几种写法整理成 {role: {company, fields, industry}}。"""
    raw = case.get('parties')
    entries: dict[str, dict] = {}

    def add(role, spec):
        role = str(role).strip()
        if not role:
            return
        if isinstance(spec, str):
            company, fields, industry = spec or role, {}, ''
        elif isinstance(spec, dict):
            company = str(spec.get('company') or spec.get('name') or role)
            fields = spec.get('fields') if isinstance(spec.get('fields'), dict) else {}
            industry = str(spec.get('industry') or '')
        else:
            raise ValueError(f'参与方 {role} 必须是公司名或对象')
        item = entries.setdefault(role, {'company': role, 'fields': {}, 'industry': ''})
        item['company'] = company
        if industry:
            item['industry'] = industry
        item['fields'].update(fields)

    if isinstance(raw, dict):
        for role, spec in raw.items():
            add(role, spec)
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get('role'):
                add(item['role'], item)
    top_fields = case.get('fields') if isinstance(case.get('fields'), dict) else {}
    name_to_role = {
        data['company']: role for role, data in entries.items() if data.get('company')
    }
    for key, values in top_fields.items():
        if not isinstance(values, dict):
            continue
        role = key if key in entries else name_to_role.get(key, key)
        item = entries.setdefault(role, {'company': role, 'fields': {}, 'industry': ''})
        item['fields'].update(values)
    return entries


def _extract_company_field_refs(source: str) -> dict[str, list[str]]:
    """静态找出插件里 ctx.company_field('role', 'field') 的字面量引用。"""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    refs: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != 'company_field':
            continue
        role = field = ''
        if len(node.args) >= 2:
            first, second = node.args[0], node.args[1]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                role = first.value
            if isinstance(second, ast.Constant) and isinstance(second.value, str):
                field = second.value
        for keyword in node.keywords:
            if keyword.arg in ('role', 'party', 'company') and isinstance(
                    keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
                role = keyword.value.value
            if keyword.arg == 'field' and isinstance(
                    keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
                field = keyword.value.value
        if role and field:
            refs.setdefault(role, set()).add(field)
    return {role: sorted(fields) for role, fields in refs.items()}


class _ScrollFrame(ttk.Frame):
    """带纵向滚动条的容器；内容放进 self.body。"""

    def __init__(self, master):
        super().__init__(master)
        self.canvas = tk.Canvas(self, highlightthickness=0)
        scroll = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.body = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor='nw')
        self.body.bind('<Configure>', self._on_body)
        self.canvas.bind('<Configure>', self._on_canvas)
        self.canvas.bind('<Enter>', self._bind_wheel)
        self.canvas.bind('<Leave>', self._unbind_wheel)

    def _on_body(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox('all'))

    def _on_canvas(self, event):
        self.canvas.itemconfigure(self._window, width=event.width)

    def _bind_wheel(self, _event=None):
        self.canvas.bind_all('<MouseWheel>', self._on_wheel)

    def _unbind_wheel(self, _event=None):
        self.canvas.unbind_all('<MouseWheel>')

    def _on_wheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120), 'units')

    def clear(self):
        for child in self.body.winfo_children():
            child.destroy()


class _ListRowDialog(tk.Toplevel):
    """清单输入项的一行编辑对话框。"""

    def __init__(self, master, schema: dict, row: dict | None = None):
        super().__init__(master)
        self.schema = schema
        self.result: dict | None = None
        editing = row is not None
        self.title('编辑清单行' if editing else '添加清单行')
        self.transient(master.winfo_toplevel())
        self.resizable(False, False)
        row = row or {}
        self.fields = [{
            'key': 'item',
            'label': str(schema.get('itemLabel') or '条目'),
            'type': 'TEXT',
            'isItem': True,
        }]
        for sub in schema.get('fields') or []:
            if isinstance(sub, dict) and sub.get('key'):
                self.fields.append({
                    'key': str(sub['key']),
                    'label': str(sub.get('label') or sub['key']),
                    'type': str(sub.get('type') or 'NUMBER').upper(),
                    'min': sub.get('min'),
                    'max': sub.get('max'),
                })
        body = ttk.Frame(self, padding=12)
        body.pack(fill='both', expand=True)
        body.columnconfigure(1, weight=1)
        self.vars: dict[str, tk.StringVar] = {}
        for index, field in enumerate(self.fields):
            ttk.Label(body, text=f'{field["label"]}  [{field["key"]}]').grid(
                row=index, column=0, sticky='w', padx=(0, 8), pady=4)
            var = tk.StringVar()
            value = row.get(field['key'])
            var.set('' if value is None else str(value))
            entry = ttk.Entry(body, textvariable=var, width=32)
            entry.grid(row=index, column=1, sticky='we', pady=4)
            self.vars[field['key']] = var
            if index == 0:
                entry.focus_set()
        buttons = ttk.Frame(body)
        buttons.grid(row=len(self.fields), column=0, columnspan=2, sticky='e', pady=(10, 0))
        ttk.Button(buttons, text='确定', command=self._ok).pack(side='left')
        ttk.Button(buttons, text='取消', command=self._cancel).pack(side='left', padx=(6, 0))
        self.geometry(f'480x{110 + 38 * len(self.fields)}')
        self.bind('<Return>', lambda _e: self._ok())
        self.bind('<Escape>', lambda _e: self._cancel())
        self.grab_set()

    def _ok(self):
        row: dict = {}
        errors: list[str] = []
        for field in self.fields:
            text = self.vars[field['key']].get().strip()
            label = field['label']
            if field.get('isItem'):
                if not text:
                    errors.append(f'{label}不能为空')
                else:
                    row[field['key']] = text
                continue
            if str(field.get('type') or 'NUMBER').upper() in ('NUMBER', 'BOOL', 'BOOLEAN'):
                try:
                    value = _parse_number(text, label)
                except ValueError as exc:
                    errors.append(str(exc))
                    continue
                problem = _bound_error(value, field, label)
                if problem:
                    errors.append(problem)
                    continue
            else:
                value = text
            row[field['key']] = value
        if errors:
            messagebox.showerror(APP_TITLE, '\n'.join(errors), parent=self)
            return
        self.result = row
        self.destroy()

    def _cancel(self):
        self.result = None
        self.destroy()


class TestTab(ttk.Notebook):
    """测试页签：可视化编辑 + 测试文件 JSON 源码。"""

    file = core.TEST_FILE

    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.summary = None
        self._plugins_stale = False
        self.visual = _TestVisual(
            self, app, on_refresh=self.reload_from_disk, on_saved=self.sync_source)
        self.source = _TestSourceTab(self, app, self.file, on_saved=self.source_saved)
        self.add(self.visual, text='可视化')
        self.add(self.source, text='JSON 源码')
        self.select(0)

    def load(self, summary):
        self.summary = summary
        self._plugins_stale = False
        cases: list[dict] = []
        error = ''
        try:
            cases = core.read_test_cases(summary['path'])
        except Exception as exc:  # noqa: BLE001
            error = str(exc)
        self.visual.load(summary, cases)
        try:
            content, exists = core.read_text(summary['path'], self.file)
        except Exception:
            content, exists = '', False
        content = content.lstrip('\ufeff')
        if exists:
            self.source.set_text(content, saved=True)
        else:
            self.source.set_text(
                json.dumps({'cases': cases}, ensure_ascii=False, indent=2), saved=True)
        if error:
            self.visual.set_output(f'读取测试文件失败：{error}')

    def reload_from_disk(self):
        if self.summary is not None:
            self.load(self.summary)

    def sync_source(self, cases):
        self.source.set_text(
            json.dumps({'cases': cases}, ensure_ascii=False, indent=2), saved=True)

    def is_dirty(self) -> bool:
        return self.visual.is_dirty() or self.source.is_dirty()

    def mark_plugins_changed(self):
        self._plugins_stale = True
        self.visual.set_notice('合同插件已更新，请保存测试后点「重新读取」或重新打开比赛包')

    def needs_refresh(self) -> bool:
        return self._plugins_stale

    def source_saved(self):
        self.reload_from_disk()


class _TestSourceTab(editors.JsonTab):
    """tests/cases.json 的原始 JSON 编辑器。"""

    def __init__(self, master, app, file, on_saved=None):
        self._on_saved = on_saved
        super().__init__(master, app, file)

    def _example_text(self):
        return json.dumps({'cases': []}, ensure_ascii=False, indent=2)

    def save(self):
        content = self.text.get('1.0', 'end-1c').lstrip('\ufeff')
        try:
            parsed = json.loads(content or '{"cases": []}')
        except ValueError as exc:
            messagebox.showerror(APP_TITLE, f'JSON 不合法：{exc}')
            return
        try:
            core.write_text(self.app.summary['path'], self.file,
                            json.dumps(parsed, ensure_ascii=False, indent=2))
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return
        self.mark_saved()
        if self._on_saved:
            self._on_saved()
        messagebox.showinfo(APP_TITLE, '测试文件已保存')


class _TestVisual(ttk.Frame):
    def __init__(self, master, app, *, on_refresh, on_saved):
        super().__init__(master, padding=8)
        self.app = app
        self.on_refresh = on_refresh
        self.on_saved = on_saved
        self.summary = None
        self.root: Path | None = None
        self.cases: list[dict] = []
        self.selected_index = -1
        self.contracts: list[dict] = []
        self.contract_by_key: dict[str, dict] = {}
        self.contract_display_to_key: dict[str, str] = {}
        self.key_to_display: dict[str, str] = {}
        self.catalog_fields: dict[str, dict] = {}
        self.current_contract_key = ''
        self.current_contract_spec: dict | None = None
        self.role_order: list[str] = []
        self.role_states: dict[str, dict] = {}
        self.selected_role = ''
        self.input_states: dict[str, dict] = {}
        self.extra_inputs: dict = {}
        self.suppress = False
        self._trusted_signature = None
        self.dirty = False
        self._advanced_loading = False
        self._field_editor_loading = False
        self.extra_field_types: dict = {}
        self._build_ui()

    # ---------------------------------------------------------------- 界面
    def _build_ui(self):
        toolbar = ttk.Frame(self)
        toolbar.pack(fill='x', pady=(0, 6))
        ttk.Label(toolbar, text=f'测试文件：{core.TEST_FILE}',
                  foreground='#6b7280').pack(side='left')
        self.var_notice = tk.StringVar()
        ttk.Label(toolbar, textvariable=self.var_notice,
                  foreground='#b45309').pack(side='left', padx=(12, 0))
        ttk.Button(toolbar, text='重新读取', command=self._reload).pack(side='right')
        ttk.Button(toolbar, text='运行全部用例', command=self.run_all).pack(
            side='right', padx=(6, 0))
        ttk.Button(toolbar, text='运行当前用例', command=self.run_current).pack(
            side='right', padx=(6, 0))
        ttk.Button(toolbar, text='保存测试', command=self.save).pack(
            side='right', padx=(6, 0))

        paned = ttk.Panedwindow(self, orient='horizontal')
        paned.pack(fill='both', expand=True)
        left = ttk.Frame(paned)
        right = ttk.Frame(paned)
        paned.add(left, weight=0)
        paned.add(right, weight=1)

        ttk.Label(left, text='用例列表', font=('Microsoft YaHei', 10, 'bold')).pack(
            anchor='w', pady=(0, 4))
        tree_frame = ttk.Frame(left)
        tree_frame.pack(fill='both', expand=True)
        self.case_tree = ttk.Treeview(
            tree_frame, columns=('name', 'contract'), show='headings',
            height=18, selectmode='browse')
        self.case_tree.heading('name', text='用例名')
        self.case_tree.heading('contract', text='合同插件')
        self.case_tree.column('name', width=120, anchor='w')
        self.case_tree.column('contract', width=140, anchor='w')
        scroll = ttk.Scrollbar(tree_frame, orient='vertical', command=self.case_tree.yview)
        self.case_tree.configure(yscrollcommand=scroll.set)
        self.case_tree.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self.case_tree.bind('<<TreeviewSelect>>', self._on_case_select)
        buttons = ttk.Frame(left)
        buttons.pack(fill='x', pady=(6, 0))
        ttk.Button(buttons, text='新增用例', command=self.new_case).pack(
            side='left', fill='x', expand=True)
        ttk.Button(buttons, text='复制用例', command=self.copy_case).pack(
            side='left', fill='x', expand=True, padx=(4, 0))
        ttk.Button(buttons, text='删除用例', command=self.delete_case).pack(
            side='left', fill='x', expand=True, padx=(4, 0))

        vpane = ttk.Panedwindow(right, orient='vertical')
        vpane.pack(fill='both', expand=True)
        editor = ttk.Frame(vpane)
        output_frame = ttk.LabelFrame(
            vpane, text='运行结果 · 试跑会执行插件代码', padding=4)
        vpane.add(editor, weight=3)
        vpane.add(output_frame, weight=2)
        self._build_editor(editor)

        self.output = tk.Text(output_frame, font=FONT_MONO, wrap='word', height=10,
                              state='disabled')
        yscroll = ttk.Scrollbar(output_frame, orient='vertical', command=self.output.yview)
        self.output.configure(yscrollcommand=yscroll.set)
        self.output.pack(side='left', fill='both', expand=True)
        yscroll.pack(side='right', fill='y')

    def _build_editor(self, parent):
        top = ttk.Frame(parent)
        top.pack(fill='x', pady=(0, 6))
        top.columnconfigure(1, weight=1)
        top.columnconfigure(3, weight=1)
        ttk.Label(top, text='用例名称').grid(row=0, column=0, sticky='w', padx=(0, 6))
        self.var_case_name = tk.StringVar()
        self.var_case_name.trace_add('write', self._on_form_edit)
        ttk.Entry(top, textvariable=self.var_case_name).grid(
            row=0, column=1, sticky='we', padx=(0, 12))
        ttk.Label(top, text='合同插件').grid(row=0, column=2, sticky='w', padx=(0, 6))
        self.var_contract = tk.StringVar()
        self.contract_box = ttk.Combobox(
            top, textvariable=self.var_contract, state='readonly', width=40)
        self.contract_box.grid(row=0, column=3, sticky='we')
        self.contract_box.bind('<<ComboboxSelected>>', self._on_contract_change)

        self.case_tabs = ttk.Notebook(parent)
        self.case_tabs.pack(fill='both', expand=True)
        self.parties_tab = ttk.Frame(self.case_tabs, padding=4)
        self.inputs_tab = ttk.Frame(self.case_tabs, padding=4)
        self.advanced_tab = ttk.Frame(self.case_tabs, padding=4)
        self.case_tabs.add(self.parties_tab, text='参与方模拟数据')
        self.case_tabs.add(self.inputs_tab, text='输入项')
        self.case_tabs.add(self.advanced_tab, text='高级 JSON')
        self._build_parties_tab()
        self._build_inputs_tab()
        self._build_advanced_tab()

    def _build_parties_tab(self):
        paned = ttk.Panedwindow(self.parties_tab, orient='horizontal')
        paned.pack(fill='both', expand=True)
        left = ttk.Frame(paned)
        right = ttk.Frame(paned)
        paned.add(left, weight=0)
        paned.add(right, weight=1)
        self.role_tree = ttk.Treeview(
            left, columns=('role', 'label', 'company'), show='headings',
            height=12, selectmode='browse')
        for column, title, width in (
            ('role', '角色 key', 100), ('label', '显示名', 80), ('company', '公司名', 120)
        ):
            self.role_tree.heading(column, text=title)
            self.role_tree.column(column, width=width, anchor='w')
        self.role_tree.pack(fill='both', expand=True)
        self.role_tree.bind('<<TreeviewSelect>>', self._on_role_select)

        company_row = ttk.Frame(right)
        company_row.pack(fill='x', pady=(0, 6))
        ttk.Label(company_row, text='公司名').pack(side='left')
        self.var_company = tk.StringVar()
        self.var_company.trace_add('write', self._on_form_edit)
        company_entry = ttk.Entry(company_row, textvariable=self.var_company, width=30)
        company_entry.pack(side='left', padx=(6, 0))
        company_entry.bind('<FocusOut>', self._on_company_focus_out)
        self.var_role_hint = tk.StringVar()
        ttk.Label(company_row, textvariable=self.var_role_hint,
                  foreground='#1d4ed8').pack(side='left', padx=(10, 0))

        fields_frame = ttk.LabelFrame(right, text='参与方字段模拟数据', padding=4)
        fields_frame.pack(fill='both', expand=True)
        fields_tree_frame = ttk.Frame(fields_frame)
        fields_tree_frame.pack(fill='both', expand=True)
        self.fields_tree = ttk.Treeview(
            fields_tree_frame, columns=('key', 'type', 'value'), show='headings',
            height=7, selectmode='browse')
        for column, title, width in (
            ('key', '字段 key', 130), ('type', '类型', 70), ('value', '值', 280)
        ):
            self.fields_tree.heading(column, text=title)
            self.fields_tree.column(column, width=width, anchor='w')
        scroll = ttk.Scrollbar(fields_tree_frame, orient='vertical',
                               command=self.fields_tree.yview)
        self.fields_tree.configure(yscrollcommand=scroll.set)
        self.fields_tree.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self.fields_tree.bind('<<TreeviewSelect>>', self._on_field_select)

        editor = ttk.Frame(fields_frame)
        editor.pack(fill='x', pady=(6, 0))
        ttk.Label(editor, text='字段 key').grid(row=0, column=0, sticky='w', padx=(0, 4))
        self.var_field_key = tk.StringVar()
        self.field_key_box = ttk.Combobox(
            editor, textvariable=self.var_field_key, width=18)
        self.field_key_box.grid(row=0, column=1, sticky='w', padx=(0, 8))
        self.field_key_box.bind('<<ComboboxSelected>>', self._on_field_key_pick)
        ttk.Label(editor, text='类型').grid(row=0, column=2, sticky='w', padx=(0, 4))
        self.var_field_type = tk.StringVar(value='NUMBER')
        self.field_type_box = ttk.Combobox(
            editor, textvariable=self.var_field_type, state='readonly',
            values=FIELD_TYPES, width=8)
        self.field_type_box.grid(row=0, column=3, sticky='w', padx=(0, 8))
        self.field_type_box.bind('<<ComboboxSelected>>', self._on_field_type_change)
        ttk.Label(editor, text='值').grid(row=0, column=4, sticky='w', padx=(0, 4))
        self.var_field_value = tk.StringVar()
        ttk.Entry(editor, textvariable=self.var_field_value).grid(
            row=0, column=5, sticky='we')
        for var in (self.var_field_key, self.var_field_type, self.var_field_value):
            var.trace_add('write', self._on_field_editor_change)
        editor.columnconfigure(5, weight=1)
        buttons = ttk.Frame(fields_frame)
        buttons.pack(fill='x', pady=(6, 0))
        ttk.Button(buttons, text='保存字段', command=self._save_field).pack(side='left')
        ttk.Button(buttons, text='删除字段', command=self._delete_field).pack(
            side='left', padx=(6, 0))
        ttk.Button(buttons, text='清空', command=self._clear_field_editor).pack(
            side='left', padx=(6, 0))
        self.var_field_hint = tk.StringVar(
            value='DICT/LIST 的值写 JSON，例如 {"铁": 10} 或 [1, 2]')
        ttk.Label(fields_frame, textvariable=self.var_field_hint,
                  foreground='#6b7280', wraplength=650, justify='left').pack(
            fill='x', pady=(4, 0))

    def _build_inputs_tab(self):
        self.var_inputs_notice = tk.StringVar()
        ttk.Label(self.inputs_tab, textvariable=self.var_inputs_notice,
                  foreground='#6b7280', wraplength=760, justify='left').pack(
            fill='x', pady=(0, 4))
        self.inputs_scroll = _ScrollFrame(self.inputs_tab)
        self.inputs_scroll.pack(fill='both', expand=True)

    def _build_advanced_tab(self):
        ttk.Label(
            self.advanced_tab,
            text='参与方、输入项、字段类型以外的用例字段写在这里，例如 items、basedata、'
                 'material_prices、node_regions、node_cities、region_fields。',
            foreground='#6b7280', wraplength=760, justify='left',
        ).pack(fill='x', pady=(0, 4))
        body = ttk.Frame(self.advanced_tab)
        body.pack(fill='both', expand=True)
        self.advanced_text = tk.Text(body, font=FONT_MONO, wrap='none', undo=True)
        yscroll = ttk.Scrollbar(body, orient='vertical', command=self.advanced_text.yview)
        xscroll = ttk.Scrollbar(body, orient='horizontal', command=self.advanced_text.xview)
        self.advanced_text.configure(yscrollcommand=yscroll.set,
                                     xscrollcommand=xscroll.set)
        self.advanced_text.bind('<<Modified>>', self._on_advanced_modified)
        self.advanced_text.grid(row=0, column=0, sticky='nsew')
        yscroll.grid(row=0, column=1, sticky='ns')
        xscroll.grid(row=1, column=0, sticky='ew')
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)

    # ---------------------------------------------------------------- 数据加载
    def _load_contract_specs(self):
        self.contracts = []
        self.contract_by_key = {}
        self.contract_display_to_key = {}
        self.key_to_display = {}
        self.catalog_fields = {}
        try:
            catalog = core.plugin_catalog(self.root)
        except Exception:
            catalog = {}
        for field in catalog.get('fields') or []:
            key = str(field.get('key') or '')
            if key and key not in self.catalog_fields:
                self.catalog_fields[key] = field
        for entry in (self.summary or {}).get('plugins') or []:
            if str(entry.get('kind') or '').upper() != 'CONTRACT':
                continue
            key = str(entry.get('key') or '')
            rel = str(entry.get('file') or '')
            try:
                path = core.package_path(self.root, rel, '合同插件')
            except Exception:
                continue
            if not key or not path.is_file():
                continue
            try:
                source = path.read_text(encoding='utf-8')
            except OSError:
                continue
            try:
                spec = plugin_source.parse_plugin_source(source, 'CONTRACT')
            except Exception as exc:  # noqa: BLE001
                spec = {'key': key, 'name': str(entry.get('name') or key),
                        'roles': [], 'fields': [], 'error': str(exc)}
            spec = dict(spec)
            spec['key'] = key
            spec['name'] = str(entry.get('name') or spec.get('name') or key)
            spec['file'] = rel
            spec['version'] = str(entry.get('version') or '')
            spec['source'] = source
            spec['field_refs'] = _extract_company_field_refs(source)
            self.contracts.append(spec)
            self.contract_by_key[key] = spec
        for spec in sorted(self.contracts, key=lambda item: (item.get('name') or '', item.get('key') or '')):
            display = f'{spec.get("name") or spec["key"]}  ·  {spec["key"]}'
            self.contract_display_to_key[display] = spec['key']
            self.key_to_display[spec['key']] = display
        self.contract_box.configure(values=list(self.contract_display_to_key))

    def _display_for_contract(self, key: str) -> str:
        if not key:
            return ''
        if key in self.key_to_display:
            return self.key_to_display[key]
        display = f'{key}  ·  未找到合同插件'
        self.contract_display_to_key[display] = key
        self.key_to_display[key] = display
        self.contract_box.configure(values=list(self.contract_display_to_key))
        return display

    def _mark_dirty(self, *_args):
        if not self.suppress:
            self.dirty = True

    def _on_form_edit(self, *_args):
        self._mark_dirty()

    def _on_field_editor_change(self, *_args):
        if self.suppress or self._field_editor_loading:
            return
        self.dirty = True

    def _on_advanced_modified(self, _event=None):
        modified = self.advanced_text.edit_modified()
        self.advanced_text.edit_modified(False)
        if modified and not self.suppress and not self._advanced_loading:
            self.dirty = True

    def is_dirty(self) -> bool:
        return bool(self.dirty)

    def set_notice(self, text: str):
        self.var_notice.set(text or '')

    def load(self, summary, cases):
        self.summary = summary
        self.root = Path(summary['path'])
        self.cases = [copy.deepcopy(case) for case in (cases or []) if isinstance(case, dict)]
        self._load_contract_specs()
        self.suppress = True
        try:
            if self.cases:
                self.selected_index = 0
                self._refresh_case_list(select=0)
                self._populate_case(self.cases[0])
            else:
                self.selected_index = -1
                self._refresh_case_list(select=None)
                self._populate_empty()
        finally:
            self.suppress = False
        self.dirty = False
        self.set_notice('')
        self.set_output('')

    def _refresh_case_list(self, select=None):
        previous = self.suppress
        self.suppress = True
        try:
            self.case_tree.delete(*self.case_tree.get_children())
            for index, case in enumerate(self.cases):
                name = str(case.get('name') or '未命名用例')
                contract = str(case.get('contract') or '未指定合同')
                self.case_tree.insert('', 'end', iid=str(index), values=(name, contract))
            if select is not None and 0 <= select < len(self.cases):
                self.case_tree.selection_set(str(select))
                self.case_tree.see(str(select))
                self.selected_index = select
            elif not self.cases:
                self.selected_index = -1
        finally:
            self.suppress = previous

    def _populate_empty(self):
        previous = self.suppress
        self.suppress = True
        try:
            self.var_case_name.set('')
            self.var_contract.set('')
            self.current_contract_key = ''
            self.current_contract_spec = None
            self.role_order = []
            self.role_states = {}
            self.selected_role = ''
            self.role_tree.delete(*self.role_tree.get_children())
            self.fields_tree.delete(*self.fields_tree.get_children())
            self.var_company.set('')
            self.var_role_hint.set('')
            self.var_field_key.set('')
            self.var_field_type.set('NUMBER')
            self.var_field_value.set('')
            self.input_states = {}
            self.extra_inputs = {}
            self.extra_field_types = {}
            self.inputs_scroll.clear()
            self.var_inputs_notice.set('')
            self.advanced_text.delete('1.0', 'end')
            self.advanced_text.insert('1.0', '{}')
            self.advanced_text.edit_modified(False)
        finally:
            self.suppress = previous

    def _populate_case(self, case: dict):
        previous = self.suppress
        self.suppress = True
        try:
            contract_key = str(case.get('contract') or '')
            spec = self.contract_by_key.get(contract_key)
            self.current_contract_key = contract_key
            self.current_contract_spec = spec
            self.var_case_name.set(str(case.get('name') or ''))
            self.var_contract.set(self._display_for_contract(contract_key))
            try:
                parties = _normalize_case_parties(case)
            except Exception as exc:  # noqa: BLE001
                self.set_output(f'用例 parties 格式有误：{exc}')
                parties = {}
            roles = []
            if spec:
                for item in spec.get('roles') or []:
                    role = str(item.get('role') or '').strip()
                    if role:
                        roles.append((role, str(item.get('label') or role)))
                        if role not in parties:
                            parties[role] = {'company': role, 'fields': {}, 'industry': ''}
            for role, data in parties.items():
                if not any(existing == role for existing, _label in roles):
                    roles.append((role, ''))
            self.role_order = []
            self.role_states = {}
            field_types = case.get('field_types')
            for role, label in roles:
                data = parties.get(role) or {}
                company = str(data.get('company') or role)
                fields = {}
                for field, value in (data.get('fields') or {}).items():
                    field = str(field)
                    kind = _case_field_type(field_types, role, company, field, value)
                    fields[field] = {'type': kind, 'value': value}
                self.role_order.append(role)
                self.role_states[role] = {
                    'role': role,
                    'label': label,
                    'company': company,
                    'industry': str(data.get('industry') or ''),
                    'fields': fields,
                }
            original_types = (case.get('field_types')
                              if isinstance(case.get('field_types'), dict) else {})
            used_by_role = {
                role: set(state['fields']) for role, state in self.role_states.items()
            }
            all_used = set().union(*used_by_role.values()) if used_by_role else set()
            self.extra_field_types = {}
            for key, value in original_types.items():
                key = str(key)
                if isinstance(value, dict):
                    used = used_by_role.get(key, set())
                    kept = {
                        str(field): field_type for field, field_type in value.items()
                        if str(field) not in used
                    }
                    if kept:
                        self.extra_field_types[key] = kept
                elif isinstance(value, str):
                    if key not in all_used:
                        self.extra_field_types[key] = value
                else:
                    self.extra_field_types[key] = value
            self.selected_role = ''
            self._clear_field_editor()
            self._refresh_roles_tree(select_role=self.role_order[0] if self.role_order else None)
            case_inputs = case.get('inputs') if isinstance(case.get('inputs'), dict) else {}
            self._build_inputs_ui(spec, case_inputs)
            extras = {key: value for key, value in case.items() if key not in CASE_RESERVED}
            self._advanced_loading = True
            try:
                self.advanced_text.delete('1.0', 'end')
                self.advanced_text.insert(
                    '1.0', json.dumps(extras, ensure_ascii=False, indent=2) if extras else '{}')
                self.advanced_text.edit_modified(False)
            finally:
                self._advanced_loading = False
            if spec and spec.get('error'):
                self.set_output(
                    f'插件源码无法解析：{spec["error"]}\n'
                    '可到「插件」页签修正后点「重新读取」。')
            else:
                self.set_output('')
        finally:
            self.suppress = previous

    # ---------------------------------------------------------------- 参与方
    def _refresh_roles_tree(self, select_role=None):
        previous = self.suppress
        self.suppress = True
        try:
            self.role_tree.delete(*self.role_tree.get_children())
            for role in self.role_order:
                state = self.role_states[role]
                self.role_tree.insert(
                    '', 'end', iid=role,
                    values=(role, state.get('label') or '', state.get('company') or ''))
            if select_role:
                self.role_tree.selection_set(select_role)
                self.role_tree.see(select_role)
                self.selected_role = select_role
                self._show_role(select_role)
            else:
                self.selected_role = ''
                self.var_company.set('')
                self.var_role_hint.set('')
                self.fields_tree.delete(*self.fields_tree.get_children())
        finally:
            self.suppress = previous

    def _show_role(self, role: str):
        state = self.role_states.get(role)
        if state is None:
            return
        self.var_company.set(str(state.get('company') or ''))
        label = state.get('label') or ''
        self.var_role_hint.set(f'{label} · {role}' if label and label != role else role)
        self._refresh_fields_tree()
        suggestions = []
        spec = self.current_contract_spec
        if spec:
            suggestions.extend((spec.get('field_refs') or {}).get(role, []))
        for field in state['fields']:
            if field not in suggestions:
                suggestions.append(field)
        for field in self.catalog_fields:
            if field not in suggestions:
                suggestions.append(field)
        self.field_key_box.configure(values=suggestions)
        refs = (spec.get('field_refs') or {}).get(role, []) if spec else []
        if refs:
            self.var_field_hint.set(
                '插件 check/apply 直接读取的字段：' + '、'.join(refs)
                + '；DICT/LIST 的值写 JSON，例如 {"铁": 10} 或 [1, 2]')
        else:
            self.var_field_hint.set(
                '没有解析到该参与方直接读取的字段，可手动填写；'
                'DICT/LIST 的值写 JSON，例如 {"铁": 10} 或 [1, 2]')

    def _on_role_select(self, _event=None):
        if self.suppress:
            return
        selection = self.role_tree.selection()
        if not selection:
            return
        role = selection[0]
        if role == self.selected_role:
            return
        self._sync_company()
        previous = self.suppress
        self.suppress = True
        try:
            self.selected_role = role
            self._clear_field_editor()
            self._show_role(role)
        finally:
            self.suppress = previous

    def _on_company_focus_out(self, _event=None):
        if self.suppress:
            return
        self._sync_company()

    def _sync_company(self):
        role = self.selected_role
        if role not in self.role_states:
            return
        company = self.var_company.get().strip() or role
        self.role_states[role]['company'] = company
        if self.role_tree.exists(role):
            state = self.role_states[role]
            self.role_tree.item(
                role, values=(role, state.get('label') or '', company))

    def _refresh_fields_tree(self, select_field=None):
        previous = self.suppress
        self.suppress = True
        try:
            self.fields_tree.delete(*self.fields_tree.get_children())
            state = self.role_states.get(self.selected_role)
            if state:
                for field, row in state['fields'].items():
                    self.fields_tree.insert(
                        '', 'end', iid=field,
                        values=(field, row.get('type') or '',
                                _brief(row.get('type') or 'TEXT', row.get('value'))))
            if select_field and self.fields_tree.exists(select_field):
                self.fields_tree.selection_set(select_field)
                self.fields_tree.see(select_field)
        finally:
            self.suppress = previous

    def _on_field_select(self, _event=None):
        if self.suppress:
            return
        selection = self.fields_tree.selection()
        if not selection:
            return
        field = selection[0]
        state = self.role_states.get(self.selected_role)
        if not state or field not in state['fields']:
            return
        row = state['fields'][field]
        kind = row.get('type') or 'TEXT'
        self._field_editor_loading = True
        try:
            self.var_field_key.set(field)
            self.var_field_type.set(kind)
            self.var_field_value.set(_value_to_text(kind, row.get('value')))
        finally:
            self._field_editor_loading = False

    def _on_field_key_pick(self, _event=None):
        if self.suppress:
            return
        key = self.var_field_key.get().strip()
        if not key:
            return
        state = self.role_states.get(self.selected_role)
        if state and key in state['fields']:
            self.var_field_type.set(state['fields'][key].get('type') or 'NUMBER')
            return
        info = self.catalog_fields.get(key) or {}
        kind = _normalize_field_type(info.get('type'))
        if kind:
            self.var_field_type.set(kind)

    def _on_field_type_change(self, _event=None):
        if self.suppress:
            return
        if self.var_field_value.get().strip():
            return
        kind = self.var_field_type.get().upper()
        default = {'DICT': '{}', 'LIST': '[]', 'BOOL': 'false', 'NUMBER': '0'}.get(kind)
        if default is not None:
            self.var_field_value.set(default)

    def _save_field(self):
        if self.suppress:
            return
        role = self.selected_role
        if role not in self.role_states:
            messagebox.showinfo(APP_TITLE, '先在左侧选择一个参与方', parent=self)
            return
        key = self.var_field_key.get().strip()
        if not key:
            messagebox.showinfo(APP_TITLE, '字段 key 不能为空', parent=self)
            return
        kind = self.var_field_type.get().upper()
        if _normalize_field_type(kind) == '':
            messagebox.showinfo(APP_TITLE, '先选择字段类型', parent=self)
            return
        try:
            value = _parse_typed_value(kind, self.var_field_value.get())
        except ValueError as exc:
            messagebox.showerror(APP_TITLE, str(exc), parent=self)
            return
        self.role_states[role]['fields'][key] = {'type': kind, 'value': value}
        self._refresh_fields_tree(select_field=key)
        self._mark_dirty()

    def _delete_field(self):
        if self.suppress:
            return
        selection = self.fields_tree.selection()
        if not selection:
            messagebox.showinfo(APP_TITLE, '先在字段列表里选择一个字段', parent=self)
            return
        state = self.role_states.get(self.selected_role)
        if not state:
            return
        state['fields'].pop(selection[0], None)
        self._clear_field_editor()
        self._refresh_fields_tree()
        self._mark_dirty()

    def _clear_field_editor(self):
        self._field_editor_loading = True
        try:
            self.var_field_key.set('')
            self.var_field_type.set('NUMBER')
            self.var_field_value.set('')
        finally:
            self._field_editor_loading = False
        if self.fields_tree.selection():
            try:
                self.fields_tree.selection_remove(self.fields_tree.selection())
            except Exception:
                pass

    # ---------------------------------------------------------------- 输入项
    def _build_inputs_ui(self, spec, case_inputs: dict):
        self.input_states = {}
        self.inputs_scroll.clear()
        schema = spec.get('fields') if spec and not spec.get('error') else []
        schema = schema if isinstance(schema, list) else []
        schema_keys = {str(item.get('key')) for item in schema if isinstance(item, dict)}
        self.extra_inputs = {
            key: value for key, value in case_inputs.items() if key not in schema_keys
        }
        notices = []
        if spec and spec.get('error'):
            notices.append(f'插件 INPUT_SCHEMA 解析失败：{spec["error"]}')
        if self.extra_inputs:
            notices.append(
                '以下输入项不在 INPUT_SCHEMA 中，已原样保留：' + '、'.join(self.extra_inputs))
        if not schema and not self.extra_inputs:
            notices.append('该合同没有输入项' if spec else '没有合同插件信息')
        if any(str(item.get('type') or '').upper().startswith(('REF', 'LIST'))
               for item in schema):
            notices.append('本地试跑不校验 REF/LIST 引用的基础数据是否存在')
        self.var_inputs_notice.set('；'.join(notices))
        for field in schema:
            if not isinstance(field, dict) or not field.get('key'):
                continue
            key = str(field['key'])
            label = str(field.get('label') or key)
            field_type = str(field.get('type') or 'TEXT').upper()
            optional = bool(field.get('optional')) and field_type.startswith('LIST')
            title = f'{label}  [{key}]  {field_type}  ' + ('可选' if optional else '必填')
            frame = ttk.LabelFrame(self.inputs_scroll.body, text=title, padding=6)
            frame.pack(fill='x', pady=(0, 6))
            if field_type.startswith('LIST'):
                self.input_states[key] = self._build_list_input(frame, field, case_inputs.get(key))
            elif field_type in ('BOOL', 'BOOLEAN'):
                var = tk.StringVar(value=self._bool_display(case_inputs, key))
                var.trace_add('write', self._on_form_edit)
                box = ttk.Combobox(frame, textvariable=var, state='readonly',
                                   values=('未设置', '是', '否'), width=12)
                box.pack(side='left')
                self.input_states[key] = {
                    'kind': 'BOOL', 'schema': field, 'var': var,
                }
            else:
                var = tk.StringVar()
                raw = case_inputs.get(key)
                if raw is not None:
                    var.set(str(raw))
                var.trace_add('write', self._on_form_edit)
                width = 60 if field_type.startswith('REF') else 40
                entry = ttk.Entry(frame, textvariable=var, width=width)
                entry.pack(side='left', fill='x', expand=True)
                hint = self._number_hint(field) if field_type.startswith('NUMBER') else ''
                if hint:
                    ttk.Label(frame, text=hint, foreground='#6b7280').pack(
                        side='left', padx=(8, 0))
                self.input_states[key] = {
                    'kind': field_type, 'schema': field, 'var': var,
                }

    @staticmethod
    def _bool_display(case_inputs: dict, key: str) -> str:
        if key not in case_inputs:
            return '未设置'
        value = case_inputs.get(key)
        if value is True:
            return '是'
        if value is False:
            return '否'
        text = str(value).strip().lower()
        if text in ('true', '1', 'yes', '是'):
            return '是'
        if text in ('false', '0', 'no', '否'):
            return '否'
        return '未设置'

    @staticmethod
    def _number_hint(field: dict) -> str:
        parts = []
        if isinstance(field.get('min'), (int, float)) and not isinstance(field.get('min'), bool):
            parts.append(f'最小 {field["min"]}')
        if isinstance(field.get('max'), (int, float)) and not isinstance(field.get('max'), bool):
            parts.append(f'最大 {field["max"]}')
        return '，'.join(parts)

    def _build_list_input(self, frame, field: dict, initial) -> dict:
        subs = [sub for sub in (field.get('fields') or [])
                if isinstance(sub, dict) and sub.get('key')]
        keys = ['item'] + [str(sub['key']) for sub in subs]
        headings = [str(field.get('itemLabel') or '条目')] + [
            str(sub.get('label') or sub['key']) for sub in subs
        ]
        tree_frame = ttk.Frame(frame)
        tree_frame.pack(fill='x')
        tree = ttk.Treeview(tree_frame, columns=keys, show='headings', height=3,
                            selectmode='browse')
        for key, title in zip(keys, headings, strict=False):
            tree.heading(key, text=title)
            tree.column(key, width=140 if key == 'item' else 100, anchor='w')
        scroll = ttk.Scrollbar(tree_frame, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side='left', fill='x', expand=True)
        scroll.pack(side='right', fill='y')
        rows = [dict(row) for row in initial if isinstance(row, dict)] if isinstance(initial, list) else []
        row_buttons = ttk.Frame(frame)
        row_buttons.pack(fill='x', pady=(4, 0))
        state = {'kind': 'LIST', 'schema': field, 'rows': rows, 'tree': tree, 'keys': keys}
        ttk.Button(row_buttons, text='添加行',
                   command=lambda: self._add_list_row(state)).pack(side='left')
        ttk.Button(row_buttons, text='编辑行',
                   command=lambda: self._edit_list_row(state)).pack(side='left', padx=(6, 0))
        ttk.Button(row_buttons, text='删除行',
                   command=lambda: self._delete_list_row(state)).pack(side='left', padx=(6, 0))
        self._refresh_list_tree(state)
        tree.bind('<Double-1>', lambda _e: self._edit_list_row(state))
        return state

    def _refresh_list_tree(self, state):
        tree = state['tree']
        keys = state['keys']
        previous = self.suppress
        self.suppress = True
        try:
            tree.delete(*tree.get_children())
            for index, row in enumerate(state['rows']):
                tree.insert('', 'end', iid=str(index), values=tuple(
                    '' if row.get(key) is None else row.get(key) for key in keys))
        finally:
            self.suppress = previous

    def _selected_list_row(self, state):
        selection = state['tree'].selection()
        if not selection:
            return None
        try:
            index = int(selection[0])
        except ValueError:
            return None
        if 0 <= index < len(state['rows']):
            return index
        return None

    def _add_list_row(self, state):
        dialog = _ListRowDialog(self, state['schema'])
        self.wait_window(dialog)
        if dialog.result is None:
            return
        state['rows'].append(dialog.result)
        self._refresh_list_tree(state)
        self._mark_dirty()

    def _edit_list_row(self, state):
        index = self._selected_list_row(state)
        if index is None:
            messagebox.showinfo(APP_TITLE, '先在清单里选择一行', parent=self)
            return
        dialog = _ListRowDialog(self, state['schema'], state['rows'][index])
        self.wait_window(dialog)
        if dialog.result is None:
            return
        state['rows'][index] = dialog.result
        self._refresh_list_tree(state)
        self._mark_dirty()

    def _delete_list_row(self, state):
        index = self._selected_list_row(state)
        if index is None:
            messagebox.showinfo(APP_TITLE, '先在清单里选择一行', parent=self)
            return
        del state['rows'][index]
        self._refresh_list_tree(state)
        self._mark_dirty()

    def _collect_inputs(self, validate_required: bool) -> tuple[dict, list[str]]:
        errors: list[str] = []
        values: dict = dict(self.extra_inputs)
        for key, state in self.input_states.items():
            field = state.get('schema') or {}
            label = str(field.get('label') or key)
            kind = state['kind']
            optional = bool(field.get('optional')) and kind == 'LIST'
            if kind == 'LIST':
                rows = []
                for row in state['rows']:
                    item = str(row.get('item') or '').strip()
                    if not item:
                        if not optional or validate_required:
                            errors.append(f'输入项 {label} 的清单行缺少条目')
                        continue
                    clean = {'item': item}
                    bad = False
                    for sub in field.get('fields') or []:
                        if not isinstance(sub, dict) or not sub.get('key'):
                            continue
                        sub_key = str(sub['key'])
                        sub_label = f'{label}.{sub.get("label") or sub_key}'
                        raw = row.get(sub_key)
                        if raw is None or str(raw).strip() == '':
                            errors.append(f'{sub_label} 不能为空')
                            bad = True
                            continue
                        try:
                            number = _parse_number(raw, sub_label)
                        except ValueError as exc:
                            errors.append(str(exc))
                            bad = True
                            continue
                        problem = _bound_error(number, sub, sub_label)
                        if problem:
                            errors.append(problem)
                            bad = True
                            continue
                        clean[sub_key] = number
                    if not bad:
                        rows.append(clean)
                if not rows:
                    if not optional and validate_required:
                        errors.append(f'输入项 {label} 必填')
                else:
                    values[key] = rows
                continue
            text = state['var'].get()
            if kind == 'BOOL':
                if text == '是':
                    values[key] = True
                elif text == '否':
                    values[key] = False
                else:
                    if not optional and validate_required:
                        errors.append(f'输入项 {label} 必填')
                continue
            text = text.strip() if isinstance(text, str) else text
            if kind.startswith('NUMBER'):
                if text == '':
                    if not optional and validate_required:
                        errors.append(f'输入项 {label} 必填')
                    continue
                try:
                    number = _parse_number(text, label)
                except ValueError as exc:
                    errors.append(str(exc))
                    continue
                problem = _bound_error(number, field, label)
                if problem:
                    errors.append(problem)
                    continue
                values[key] = number
            else:
                if text == '':
                    if not optional and validate_required:
                        errors.append(f'输入项 {label} 必填')
                    continue
                values[key] = text
        return values, errors

    # ---------------------------------------------------------------- 用例收集
    def _collect_case(self, *, validate_required: bool, contract_key: str | None = None):
        errors: list[str] = []
        self._sync_company()
        contract_key = self.current_contract_key if contract_key is None else contract_key
        if validate_required and not contract_key:
            errors.append('请选择合同插件')
        name = self.var_case_name.get().strip()
        if validate_required and not name:
            errors.append('请填写用例名称')
        parties = {}
        field_types_by_field: dict[str, set[str]] = {}
        for role in self.role_order:
            state = self.role_states[role]
            company = str(state.get('company') or role).strip() or role
            fields = {
                field: row.get('value') for field, row in state['fields'].items()
            }
            party = {'company': company}
            if fields:
                party['fields'] = fields
            if state.get('industry'):
                party['industry'] = state['industry']
            parties[role] = party
            for field, row in state['fields'].items():
                field_types_by_field.setdefault(field, set()).add(
                    _normalize_field_type(row.get('type')) or 'TEXT')
        inputs, input_errors = self._collect_inputs(validate_required)
        errors.extend(input_errors)
        extras, extra_errors = self._collect_extras()
        errors.extend(extra_errors)
        field_types: dict = {}
        if field_types_by_field:
            if any(len(types) > 1 for types in field_types_by_field.values()):
                for role in self.role_order:
                    row_types = {
                        field: _normalize_field_type(row.get('type')) or 'TEXT'
                        for field, row in self.role_states[role]['fields'].items()
                    }
                    if row_types:
                        field_types[role] = row_types
            else:
                for field, types in field_types_by_field.items():
                    field_types[field] = next(iter(types))
        for key, value in self.extra_field_types.items():
            if isinstance(value, dict):
                current = field_types.get(key)
                if isinstance(current, dict):
                    current.update(value)
                elif current is None:
                    field_types[key] = dict(value)
            elif key not in field_types:
                field_types[key] = value
        case = dict(extras)
        if contract_key:
            case['contract'] = contract_key
        case['name'] = name
        case['parties'] = parties
        case['inputs'] = inputs
        if field_types:
            case['field_types'] = field_types
        return case, errors

    def _collect_extras(self) -> tuple[dict, list[str]]:
        raw = self.advanced_text.get('1.0', 'end-1c').strip() or '{}'
        try:
            extras = json.loads(raw)
        except ValueError as exc:
            return {}, [f'高级 JSON 不合法：{exc}']
        if not isinstance(extras, dict):
            return {}, ['高级 JSON 顶层必须是对象']
        reserved = sorted(CASE_RESERVED & set(extras))
        if reserved:
            return {}, [
                '高级 JSON 不能包含由表单管理的字段：' + '、'.join(reserved)]
        return extras, []

    def _on_case_select(self, _event=None):
        if self.suppress:
            return
        selection = self.case_tree.selection()
        if not selection:
            return
        try:
            new_index = int(selection[0])
        except ValueError:
            return
        if new_index == self.selected_index:
            return
        if not self._commit_current(validate_required=False, show_errors=True):
            self._select_case_row(self.selected_index)
            return
        self.selected_index = new_index
        self._populate_case(self.cases[new_index])

    def _select_case_row(self, index: int):
        previous = self.suppress
        self.suppress = True
        try:
            if index is not None and 0 <= index < len(self.cases):
                self.case_tree.selection_set(str(index))
                self.case_tree.see(str(index))
            else:
                self.case_tree.selection_remove(self.case_tree.selection())
        finally:
            self.suppress = previous

    def _commit_current(self, *, validate_required: bool, show_errors: bool) -> bool:
        if not (0 <= self.selected_index < len(self.cases)):
            return True
        case, errors = self._collect_case(validate_required=validate_required)
        if errors:
            if show_errors:
                messagebox.showwarning(APP_TITLE, '用例校验失败：\n\n' + '\n'.join(errors),
                                       parent=self)
            return False
        self.cases[self.selected_index] = case
        iid = str(self.selected_index)
        if self.case_tree.exists(iid):
            self.case_tree.item(iid, values=(
                str(case.get('name') or '未命名用例'),
                str(case.get('contract') or '未指定合同'),
            ))
        return True

    def _on_contract_change(self, _event=None):
        if self.suppress:
            return
        display = self.var_contract.get()
        new_key = self.contract_display_to_key.get(display, '')
        if not new_key or new_key == self.current_contract_key:
            return
        old_display = self._display_for_contract(self.current_contract_key)
        case, errors = self._collect_case(
            validate_required=False, contract_key=new_key)
        if errors:
            messagebox.showwarning(APP_TITLE, '切换合同前无法收集当前用例：\n\n'
                                   + '\n'.join(errors), parent=self)
            previous = self.suppress
            self.suppress = True
            try:
                self.var_contract.set(old_display)
            finally:
                self.suppress = previous
            return
        self.current_contract_key = new_key
        new_spec = self.contract_by_key.get(new_key)
        if new_spec and not new_spec.get('error') and new_spec.get('roles'):
            new_roles = {
                str(item.get('role')) for item in new_spec.get('roles') or []
                if isinstance(item, dict) and item.get('role')
            }
            raw_parties = case.get('parties') if isinstance(case.get('parties'), dict) else {}
            case['parties'] = {
                role: data for role, data in raw_parties.items() if role in new_roles
            }
        self._populate_case(case)
        self.dirty = True

    # ---------------------------------------------------------------- 工具栏操作
    def _require_workspace(self) -> bool:
        if self.summary is None:
            messagebox.showinfo(APP_TITLE, '请先打开或新建一个比赛包')
            return False
        return True

    def _reload(self):
        if not self._require_workspace():
            return
        if not messagebox.askyesno(
                APP_TITLE, '重新读取测试文件和合同插件？未保存的修改会丢失。'):
            return
        self.on_refresh()

    def _new_case_dict(self) -> dict:
        contract_key = self.current_contract_key
        if contract_key not in self.contract_by_key:
            contract_key = next(iter(self.contract_by_key), '')
        number = len(self.cases) + 1
        return {'name': f'用例 {number}', 'contract': contract_key,
                'parties': {}, 'inputs': {}}

    def new_case(self):
        if not self._require_workspace():
            return
        if not self.contract_by_key:
            messagebox.showinfo(APP_TITLE, '比赛包里还没有合同插件，先到「插件」页签新建。')
            return
        if not self._commit_current(validate_required=False, show_errors=True):
            return
        case = self._new_case_dict()
        self.cases.append(case)
        self.selected_index = len(self.cases) - 1
        self._refresh_case_list(select=self.selected_index)
        self._populate_case(case)
        self.dirty = True
        self.case_tree.focus_set()

    def copy_case(self):
        if not self._require_workspace():
            return
        if self.selected_index < 0 or not self.cases:
            messagebox.showinfo(APP_TITLE, '先选择一个用例')
            return
        if not self._commit_current(validate_required=False, show_errors=True):
            return
        case = copy.deepcopy(self.cases[self.selected_index])
        case['name'] = (str(case.get('name') or '未命名用例') + ' 副本')
        self.cases.append(case)
        self.selected_index = len(self.cases) - 1
        self._refresh_case_list(select=self.selected_index)
        self._populate_case(case)
        self.dirty = True

    def delete_case(self):
        if not self._require_workspace():
            return
        if self.selected_index < 0 or not self.cases:
            messagebox.showinfo(APP_TITLE, '先选择一个用例')
            return
        name = str(self.cases[self.selected_index].get('name') or '未命名用例')
        if not messagebox.askyesno(APP_TITLE, f'确定删除用例「{name}」？'):
            return
        del self.cases[self.selected_index]
        self.selected_index = min(self.selected_index, len(self.cases) - 1)
        self._refresh_case_list(select=self.selected_index if self.cases else None)
        if self.cases:
            self._populate_case(self.cases[self.selected_index])
        else:
            self._populate_empty()
        self.dirty = True

    def save(self):
        if not self._require_workspace():
            return
        if self.selected_index >= 0 and not self._commit_current(
                validate_required=True, show_errors=True):
            return
        try:
            core.write_test_cases(self.summary['path'], self.cases)
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return
        self.on_saved(self.cases)
        self.dirty = False
        messagebox.showinfo(APP_TITLE, f'测试文件已保存：{core.TEST_FILE}')

    def _run(self, func):
        if hasattr(self.app, 'set_busy'):
            self.app.set_busy(True)
        try:
            ok, output = func()
        except Exception as exc:  # noqa: BLE001
            ok, output = False, f'试跑失败：{type(exc).__name__}: {exc}'
        finally:
            if hasattr(self.app, 'set_busy'):
                self.app.set_busy(False)
        self.set_output(output or ('试跑成功' if ok else '试跑失败'))
        return ok

    def _plugin_signature(self):
        try:
            manifest = core._read_manifest(self.root)
        except Exception:
            manifest = {}
        parts = [str(self.root)]
        for entry in manifest.get('plugins') or []:
            if str(entry.get('kind') or '').upper() != 'CONTRACT':
                continue
            rel = str(entry.get('file') or '')
            try:
                path = core.package_path(self.root, rel, '合同插件')
            except Exception:
                path = None
            digest = ''
            try:
                if path is not None and path.is_file():
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                digest = '读取失败'
            parts.append(f'{rel}:{digest}')
        return tuple(sorted(parts))

    def _execution_allowed(self) -> bool:
        if os.name == 'nt' and core.integrity_level() in ('high', 'system', 'unknown'):
            messagebox.showwarning(
                APP_TITLE,
                '当前工坊以管理员/高完整性运行，或无法确认当前权限级别。'
                '为避免本地试跑把插件代码以管理员权限执行，试跑已禁用。\n\n'
                '请关闭工坊后用普通权限重新启动，再运行测试。',
                parent=self)
            return False
        signature = self._plugin_signature()
        if signature == self._trusted_signature:
            return True
        try:
            manifest = core._read_manifest(self.root)
        except Exception:
            manifest = {}
        files = [
            str(entry.get('file') or '')
            for entry in manifest.get('plugins') or []
            if str(entry.get('kind') or '').upper() == 'CONTRACT'
        ]
        listing = '\n'.join(f'  {item}' for item in files) or '  （没有合同插件）'
        if not messagebox.askyesno(
                APP_TITLE,
                '本地试跑会在工坊进程内执行以下插件文件中的 Python 代码：\n\n'
                f'{listing}\n\n'
                '请只对确认可信的比赛包继续。确定运行？',
                icon='warning', parent=self):
            return False
        self._trusted_signature = signature
        return True

    def run_current(self):
        if not self._require_workspace():
            return
        if self.selected_index < 0 or not self.cases:
            messagebox.showinfo(APP_TITLE, '先新增一个用例')
            return
        if not self._commit_current(validate_required=True, show_errors=True):
            return
        if not self._execution_allowed():
            return
        case = self.cases[self.selected_index]
        contract_key = str(case.get('contract') or '')
        if not contract_key:
            messagebox.showinfo(APP_TITLE, '请选择合同插件')
            return
        self._run(lambda: core.test_contract_case(
            self.summary['path'], contract_key, case))

    def run_all(self):
        if not self._require_workspace():
            return
        if not self.cases:
            messagebox.showinfo(APP_TITLE, '先新增一个用例')
            return
        if self.selected_index >= 0 and not self._commit_current(
                validate_required=True, show_errors=True):
            return
        if not self._execution_allowed():
            return
        if not self.cases:
            return
        try:
            core.write_test_cases(self.summary['path'], self.cases)
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return
        self.on_saved(self.cases)
        self.dirty = False
        self._run(lambda: core.test_package(self.summary['path']))

    # ---------------------------------------------------------------- 输出
    def set_output(self, text: str):
        self.output.configure(state='normal')
        self.output.delete('1.0', 'end')
        self.output.insert('1.0', text or '')
        self.output.configure(state='disabled')
