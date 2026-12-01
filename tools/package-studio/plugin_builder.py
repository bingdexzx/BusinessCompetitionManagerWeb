"""可视化创建合同 / 产业插件：填表 → 实时生成插件源码 → 保存并登记 manifest。

生成的是「普通 dict 字面量」，不带 bcm_plugin_sdk 的构造函数依赖，
既能在 IDE 里补全（TYPE_CHECKING 导入），也符合 package-tools 的静态校验。
"""

from __future__ import annotations

import ast
import re

import tkinter as tk
from tkinter import messagebox, ttk

import core

APP_TITLE = 'BCM 比赛包工坊'
FONT_MONO = ('Consolas', 10)
FONT_BOLD = ('Microsoft YaHei', 10, 'bold')

TABLES = (
    'materials', 'parts', 'products', 'map_nodes', 'cities', 'vehicles',
    'companies', 'regions', 'fuels', 'tech_nodes', 'infrastructures',
    'warehouses', 'production_lines',
)
FIELD_KINDS = (
    ('NUMBER', '数值'), ('TEXT', '文本'), ('BOOLEAN', '开关'),
    ('REF', '下拉引用'), ('LIST', '清单'),
)
INDUSTRY_TYPES = (('NUMBER', '数值'), ('TEXT', '文本'), ('BOOL', '开关'))
INDUSTRY_TABLES = (('entity', '实体信息 entity'), ('finance', '财务报表 finance'))


def _pinyin(text: str) -> str:
    try:
        from pypinyin import lazy_pinyin  # type: ignore
    except Exception:  # noqa: BLE001
        return ''
    return ''.join(lazy_pinyin(text))


def slug_key(text: str, fallback: str = '') -> str:
    """显示名 -> 英文 key：中文转拼音、英文转小写，单词之间用下划线。"""
    text = (text or '').strip()
    if not text:
        return fallback
    pieces: list[str] = []
    buf = ''
    mode = ''
    for char in text:
        if '\u4e00' <= char <= '\u9fff':
            if mode != 'cn':
                if buf:
                    pieces.append(buf)
                buf = ''
                mode = 'cn'
            buf += char
        elif char.isascii() and char.isalnum():
            if mode != 'ascii':
                if buf:
                    pieces.append(buf)
                buf = ''
                mode = 'ascii'
            buf += char
        else:
            if buf:
                pieces.append(buf)
                buf = ''
            mode = ''
    if buf:
        pieces.append(buf)
    parts = []
    for piece in pieces:
        if '\u4e00' <= piece[0] <= '\u9fff':
            parts.append(_pinyin(piece))
        else:
            parts.append(piece.lower())
    key = '_'.join(part for part in parts if part)
    key = re.sub(r'[^0-9A-Za-z_]+', '_', key)
    key = re.sub(r'_+', '_', key).strip('_')
    if key and key[0].isdigit():
        key = 'k' + key
    return key[:64] or fallback


def _py(value):
    """把 Python 值写成源码字面量（字符串用单引号）。"""
    if isinstance(value, bool):
        return 'True' if value else 'False'
    if isinstance(value, str):
        return repr(value)
    if value is None:
        return 'None'
    return repr(value)


def _dict_item(pairs) -> str:
    return '{' + ', '.join(f'{_py(k)}: {_py(v)}' for k, v in pairs) + '}'


def generate_contract_code(spec: dict) -> str:
    key = spec.get('key', '').strip()
    name = spec.get('name', '').strip() or key
    lines = [
        f'"""{name}（合同插件，由比赛包工坊生成）。"""',
        '',
        'from __future__ import annotations',
        '',
        'from typing import TYPE_CHECKING',
        '',
        'if TYPE_CHECKING:  # 仅编辑器类型检查，运行时不 import',
        '    from bcm_plugin_sdk import ContractContext, Effect, InputSchema, PartyRoles',
        '',
        f'CONTRACT_KEY = {_py(key)}',
        f'CONTRACT_NAME = {_py(name)}',
        '',
        '# 参与方：role 会作为 ctx.party(role) / Effect(company=role) 的键',
        'PARTY_ROLES: PartyRoles = [',
    ]
    for role in spec.get('roles') or []:
        pairs = [('role', role['role']), ('label', role['label'])]
        if role.get('optional'):
            pairs.append(('optional', True))
        lines.append(f'    {_dict_item(pairs)},')
    lines += [']', '', '# 输入项：type 决定界面控件（NUMBER/TEXT/BOOLEAN/REF:<表>/LIST:<表>）',
              'INPUT_SCHEMA: InputSchema = [']
    for field in spec.get('fields') or []:
        field_type = str(field.get('type') or '')
        is_list = field_type.startswith('LIST')
        pairs = [('key', field['key']), ('label', field['label']), ('type', field_type)]
        if is_list:
            pairs.append(('itemLabel', field.get('itemLabel') or field['label']))
        if field.get('optional'):
            pairs.append(('optional', True))
        if field.get('min') not in (None, ''):
            pairs.append(('min', field['min']))
        if field.get('max') not in (None, ''):
            pairs.append(('max', field['max']))
        if is_list and field.get('fields'):
            subs = ', '.join(
                _dict_item([('key', s['key']), ('label', s['label']),
                            ('type', 'NUMBER'),
                            *([('min', s['min'])] if s.get('min') not in (None, '') else []),
                            *([('max', s['max'])] if s.get('max') not in (None, '') else [])])
                for s in field['fields'])
            body = ', '.join(f'{_py(k)}: {_py(v)}' for k, v in pairs)
            lines.append(f"    {{{body}, 'fields': [{subs}]}},")
        else:
            lines.append(f'    {_dict_item(pairs)},')
    lines += [
        ']',
        '',
        '',
        'def check(ctx: ContractContext) -> list[str]:',
        '    """前置检查：返回问题列表（空 = 通过）。"""',
        '    problems: list[str] = []',
        '    # TODO: 按需要补充校验，例如：',
        "    # if ctx.input_number('数量') <= 0:",
        "    #     problems.append('数量必须大于 0')",
        '    return problems',
        '',
        '',
        'def apply(ctx: ContractContext) -> list[Effect]:',
        '    """落账：返回 Effect 列表（Effect.add / .sub / .set）。"""',
        '    return [',
        '        # Effect.sub(\'买方\', \'现金\', 100),',
        '        # Effect.add(\'卖方\', \'现金\', 100),',
        '    ]',
        '',
    ]
    return '\n'.join(lines)


def generate_industry_code(spec: dict) -> str:
    key = spec.get('key', '').strip()
    name = spec.get('name', '').strip() or key
    lines = [
        f'"""{name}（产业插件，由比赛包工坊生成）。"""',
        '',
        'from __future__ import annotations',
        '',
        'from typing import TYPE_CHECKING',
        '',
        'if TYPE_CHECKING:  # 仅编辑器类型检查，运行时不 import',
        '    from bcm_plugin_sdk import IndustryContext, IndustryFieldSpec',
        '',
        f'INDUSTRY_KEY = {_py(key)}',
        f'INDUSTRY_NAME = {_py(name)}',
        '',
        '# 字段定义：table=entity（实体信息表）/ finance（财务报表）；formula 非空时由引擎重算',
        'FIELDS: list[IndustryFieldSpec] = [',
    ]
    for field in spec.get('fields') or []:
        pairs = [('key', field['key']), ('name', field['name']),
                 ('type', field.get('type') or 'NUMBER'),
                 ('table', field.get('table') or 'entity')]
        if field.get('default') not in (None, ''):
            pairs.append(('default', field['default']))
        if (field.get('formula') or '').strip():
            pairs.append(('formula', field['formula'].strip()))
        if (field.get('group') or '').strip():
            pairs.append(('group', field['group'].strip()))
        if field.get('timerEnabled'):
            pairs.append(('timerEnabled', True))
            pairs.append(('timerTrigger', field.get('timerTrigger') or 'FY_START'))
        lines.append(f'    {_dict_item(pairs)},')
    lines += [
        ']',
        '',
        '',
        'def timer_check(ctx: IndustryContext) -> list[str]:',
        '    """财年定时器检查（可选）：返回问题列表（空 = 通过）。"""',
        '    problems: list[str] = []',
        '    return problems',
        '',
    ]
    return '\n'.join(lines)


class _Builder(tk.Toplevel):
    kind = 'CONTRACT'
    file_prefix = 'contract'

    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.spec: dict = {}
        self._preview_job = None
        self.title(f'可视化新建{"合同" if self.kind == "CONTRACT" else "产业"}插件')
        self.transient(master.winfo_toplevel())
        self.geometry('1080x720')
        self.minsize(940, 640)

        body = ttk.Frame(self, padding=10)
        body.pack(fill='both', expand=True)
        body.columnconfigure(0, weight=0, minsize=520)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        self.form = ttk.Frame(body)
        self.form.grid(row=0, column=0, sticky='nsew')
        self.preview_frame = ttk.LabelFrame(body, text='生成的插件代码（只读预览）', padding=6)
        self.preview_frame.grid(row=0, column=1, sticky='nsew', padx=(10, 0))
        self.preview = tk.Text(self.preview_frame, font=FONT_MONO, wrap='none', state='disabled')
        yscroll = ttk.Scrollbar(self.preview_frame, orient='vertical',
                                command=self.preview.yview)
        self.preview.configure(yscrollcommand=yscroll.set)
        self.preview.pack(side='left', fill='both', expand=True)
        yscroll.pack(side='right', fill='y')

        footer = ttk.Frame(self, padding=(10, 0, 10, 10))
        footer.pack(fill='x')
        ttk.Button(footer, text='保存为插件', command=self.save).pack(side='right')
        ttk.Button(footer, text='取消', command=self.destroy).pack(side='right', padx=(0, 6))
        self.hint = ttk.Label(
            footer, text='保存后会自动写入 plugins/ 并登记到 manifest.yaml（含 sha256）',
            foreground='#6b7280')
        self.hint.pack(side='left')

        self._build_form()
        self.bind('<Escape>', lambda _e: self.destroy())
        self.after(50, self._sync)

    # -- 通用小工具 -------------------------------------------------
    def _row(self, parent, row, label, factory, column=0):
        ttk.Label(parent, text=label, width=14).grid(
            row=row, column=column, sticky='w', padx=(0, 8), pady=3)
        widget = factory(parent)
        widget.grid(row=row, column=column + 1, sticky='ew', pady=3)
        return widget

    def _set_preview(self, text):
        self.preview.configure(state='normal')
        self.preview.delete('1.0', 'end')
        self.preview.insert('1.0', text)
        self.preview.configure(state='disabled')

    def _row_index(self, tree, rows, attr):
        """树里选中的行；选中丢了就用上次显示的行（避免编辑丢失）。"""
        selection = tree.selection()
        if selection:
            try:
                index = int(selection[0])
            except ValueError:
                index = None
            if index is not None and 0 <= index < len(rows):
                return index
        index = getattr(self, attr, None)
        if index is not None and 0 <= index < len(rows):
            return index
        return None

    @staticmethod
    def _next_key(base: str, rows: list[dict], field: str, index: int | None) -> str:
        """同名（同拼音）时自动加 _2、_3，避免 key 重复。"""
        taken = set()
        for position, row in enumerate(rows):
            if position == index:
                continue
            taken.add(str(row.get(field) or ''))
        key = base or 'item'
        candidate = key
        suffix = 2
        while candidate in taken:
            candidate = f'{key}_{suffix}'
            suffix += 1
        return candidate

    def _auto_plugin_key(self, *_args):
        if getattr(self, '_loading_plugin', False):
            return
        self.var_key.set(slug_key(self.var_name.get()).lower())

    def _schedule_preview(self):
        if self._preview_job is not None:
            self.after_cancel(self._preview_job)
        self._preview_job = self.after(120, self._sync)

    def _sync(self):
        self._preview_job = None
        try:
            self._collect()
            code = self._generate()
        except Exception as exc:  # noqa: BLE001
            self._set_preview(f'# 生成失败：{exc}')
            return
        self._set_preview(code)

    # -- 子类实现 ---------------------------------------------------
    def _build_form(self):
        raise NotImplementedError

    def _collect(self):
        raise NotImplementedError

    def _generate(self):
        raise NotImplementedError

    def _problems(self) -> list[str]:
        return []

    def save(self):
        try:
            self._collect()
            problems = self._problems()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc), parent=self)
            return
        if problems:
            messagebox.showerror(APP_TITLE, '保存前请先修正：\n\n' + '\n'.join(problems),
                                 parent=self)
            return
        code = self._generate()
        try:
            rel = core.write_plugin_source(
                self.app.summary['path'], self.kind, self.spec['key'],
                self.spec['name'], code)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc), parent=self)
            return
        try:
            self.app.sync_package(silent=True)
        except Exception:  # noqa: BLE001
            self.app.refresh(('manifest', 'plugins'))
        self.app.plugin_tab.select_file(rel)
        self.destroy()
        messagebox.showinfo(APP_TITLE, f'已创建 {rel}（manifest 已更新，校验用「校验 / 打包」）')


class ContractBuilder(_Builder):
    kind = 'CONTRACT'
    file_prefix = 'contract'

    def _build_form(self):
        self.roles: list[dict] = []
        self.fields: list[dict] = []
        self.subs: list[dict] = []
        form = self.form
        self.var_key = tk.StringVar()
        self.var_name = tk.StringVar()
        ttk.Label(form, text='插件 key', width=14).grid(
            row=0, column=0, sticky='w', padx=(0, 8), pady=3)
        ttk.Label(form, textvariable=self.var_key, foreground='#1d4ed8').grid(
            row=0, column=1, sticky='w', pady=3)
        ttk.Label(form, text='（按合同名称自动生成）', foreground='#6b7280').grid(
            row=0, column=2, sticky='w', padx=(6, 0))
        self._row(form, 1, '合同名称', lambda p: ttk.Entry(p, textvariable=self.var_name))
        self.var_name.trace_add('write', self._auto_plugin_key)

        ttk.Label(form, text='参与方角色', font=FONT_BOLD).grid(
            row=2, column=0, columnspan=2, sticky='w', pady=(10, 2))
        self.role_tree = ttk.Treeview(form, columns=('role', 'label', 'opt'),
                                      show='headings', height=4)
        for column, title, width in (('role', 'role（代码里用）', 150),
                                     ('label', '界面显示名', 150),
                                     ('opt', '可选', 60)):
            self.role_tree.heading(column, text=title)
            self.role_tree.column(column, width=width, anchor='w')
        self.role_tree.grid(row=3, column=0, columnspan=2, sticky='ew')
        self.role_tree.bind('<<TreeviewSelect>>', lambda e: self._load_role())
        role_buttons = ttk.Frame(form)
        role_buttons.grid(row=4, column=0, columnspan=2, sticky='w', pady=(4, 6))
        ttk.Button(role_buttons, text='新增角色', command=self._add_role).pack(side='left')
        ttk.Button(role_buttons, text='删除角色', command=self._del_role).pack(
            side='left', padx=(4, 0))
        self.var_role = tk.StringVar()
        self.var_role_label = tk.StringVar()
        self.var_role_opt = tk.BooleanVar(value=False)
        role_detail = ttk.Frame(form)
        role_detail.grid(row=5, column=0, columnspan=2, sticky='ew')
        ttk.Label(role_detail, text='显示名').pack(side='left')
        self.role_label_entry = ttk.Entry(role_detail, textvariable=self.var_role_label, width=16)
        self.role_label_entry.pack(side='left', padx=(4, 10))
        ttk.Label(role_detail, text='role（自动）').pack(side='left')
        ttk.Label(role_detail, textvariable=self.var_role,
                  foreground='#1d4ed8').pack(side='left', padx=(4, 10))
        ttk.Checkbutton(role_detail, text='可选', variable=self.var_role_opt).pack(side='left')
        self._role_auto = True
        self._field_auto = True
        self._loading_row = False
        self.var_role_label.trace_add('write', self._auto_role)


        ttk.Label(form, text='输入项 INPUT_SCHEMA', font=FONT_BOLD).grid(
            row=6, column=0, columnspan=2, sticky='w', pady=(10, 2))
        self.field_tree = ttk.Treeview(form, columns=('key', 'label', 'type', 'extra'),
                                       show='headings', height=6)
        for column, title, width in (('key', 'key', 120), ('label', '名称', 120),
                                     ('type', '类型', 120), ('extra', '备注', 140)):
            self.field_tree.heading(column, text=title)
            self.field_tree.column(column, width=width, anchor='w')
        self.field_tree.grid(row=7, column=0, columnspan=2, sticky='ew')
        self.field_tree.bind('<<TreeviewSelect>>', lambda e: self._load_field())
        field_buttons = ttk.Frame(form)
        field_buttons.grid(row=8, column=0, columnspan=2, sticky='w', pady=(4, 6))
        ttk.Button(field_buttons, text='新增输入项', command=self._add_field).pack(side='left')
        ttk.Button(field_buttons, text='删除输入项', command=self._del_field).pack(
            side='left', padx=(4, 0))

        detail = ttk.Frame(form)
        detail.grid(row=9, column=0, columnspan=2, sticky='ew')
        detail.columnconfigure(1, weight=1)
        detail.columnconfigure(3, weight=1)
        self.var_field_key = tk.StringVar()
        self.var_field_label = tk.StringVar()
        self.var_field_kind = tk.StringVar(value=FIELD_KINDS[0][1])
        self.var_field_table = tk.StringVar(value=TABLES[0])
        self.var_field_optional = tk.BooleanVar(value=False)
        self.var_field_min = tk.StringVar()
        self.var_field_max = tk.StringVar()
        self.var_item_label = tk.StringVar()
        ttk.Label(detail, text='输入项 key', width=14).grid(
            row=0, column=0, sticky='w', padx=(0, 8), pady=3)
        ttk.Label(detail, textvariable=self.var_field_key, foreground='#1d4ed8').grid(
            row=0, column=1, sticky='w', pady=3)
        ttk.Label(detail, text='（按名称自动生成）', foreground='#6b7280').grid(
            row=0, column=2, sticky='w', padx=(6, 0))
        self.field_label_entry = self._row(
            detail, 1, '名称', lambda p: ttk.Entry(p, textvariable=self.var_field_label))
        self.var_field_label.trace_add('write', self._auto_field)

        self.kind_box = self._row(
            detail, 2, '类型', lambda p: ttk.Combobox(
                p, textvariable=self.var_field_kind, state='readonly',
                values=[label for _value, label in FIELD_KINDS]))
        self.table_box = self._row(
            detail, 3, '基础表（REF/LIST）', lambda p: ttk.Combobox(
                p, textvariable=self.var_field_table, state='readonly', values=list(TABLES)))
        self._row(detail, 4, '数值下限', lambda p: ttk.Entry(p, textvariable=self.var_field_min))
        self._row(detail, 5, '数值上限', lambda p: ttk.Entry(p, textvariable=self.var_field_max))
        self.item_label_entry = self._row(
            detail, 6, '清单条目名', lambda p: ttk.Entry(p, textvariable=self.var_item_label))
        self.optional_check = ttk.Checkbutton(
            detail, text='清单可留空（optional，仅 LIST 生效）',
            variable=self.var_field_optional)
        self.optional_check.grid(row=7, column=1, sticky='w', pady=2)

        ttk.Label(form, text='清单行内字段（LIST 用，仅数值）', foreground='#6b7280').grid(
            row=10, column=0, columnspan=2, sticky='w', pady=(8, 2))
        self.sub_tree = ttk.Treeview(form, columns=('key', 'label', 'min', 'max'),
                                     show='headings', height=3)
        for column, title, width in (('key', 'key', 110), ('label', '名称', 110),
                                     ('min', '下限', 70), ('max', '上限', 70)):
            self.sub_tree.heading(column, text=title)
            self.sub_tree.column(column, width=width, anchor='w')
        self.sub_tree.grid(row=11, column=0, columnspan=2, sticky='ew')
        sub_buttons = ttk.Frame(form)
        sub_buttons.grid(row=12, column=0, columnspan=2, sticky='w', pady=(4, 0))
        ttk.Button(sub_buttons, text='新增行内字段', command=self._add_sub).pack(side='left')
        ttk.Button(sub_buttons, text='编辑行内字段…', command=self._edit_sub).pack(
            side='left', padx=(4, 0))
        ttk.Button(sub_buttons, text='删除行内字段', command=self._del_sub).pack(
            side='left', padx=(4, 0))

        for var in (self.var_key, self.var_name, self.var_role, self.var_role_label,
                    self.var_field_key, self.var_field_label, self.var_field_kind,
                    self.var_field_table, self.var_field_min, self.var_field_max,
                    self.var_item_label):
            var.trace_add('write', lambda *a: self._schedule_preview())
        for var in (self.var_role_opt, self.var_field_optional):
            var.trace_add('write', lambda *a: self._schedule_preview())
        self.kind_box.bind('<<ComboboxSelected>>', lambda e: self._on_kind())
        self._on_kind()

    # -- 角色 ------------------------------------------------------
    def _auto_role(self, *_args):
        if getattr(self, '_loading_row', False):
            return
        index = self._row_index(self.role_tree, self.roles, '_shown_role')
        base = slug_key(self.var_role_label.get(), 'party')
        key = self._next_key(base, self.roles, 'role', index)
        self.var_role.set(key)
        if index is not None and index < len(self.roles):
            self.roles[index]['role'] = key

    def _auto_field(self, *_args):
        if getattr(self, '_loading_row', False):
            return
        index = self._row_index(self.field_tree, self.fields, '_shown_field')
        base = slug_key(self.var_field_label.get(), 'field')
        key = self._next_key(base, self.fields, 'key', index)
        self.var_field_key.set(key)
        if index is not None and index < len(self.fields):
            self.fields[index]['key'] = key

    def _load_role(self):
        selection = self.role_tree.selection()
        if not selection:
            return
        self._shown_role = int(selection[0])
        role = self.roles[self._shown_role]
        self._loading_row = True
        try:
            self.var_role.set(role['role'])
            self.var_role_label.set(role['label'])
            self.var_role_opt.set(bool(role.get('optional')))
        finally:
            self._loading_row = False

    def _add_role(self):
        self._collect()
        self.roles.append({'role': '', 'label': ''})
        self._refresh_roles()
        self.role_tree.selection_set(str(len(self.roles) - 1))
        self._load_role()

    def _del_role(self):
        index = self._row_index(self.role_tree, self.roles, '_shown_role')
        if index is None:
            return
        self.roles.pop(index)
        self._shown_role = None
        self._refresh_roles()
        if self.roles:
            self.role_tree.selection_set(str(min(index, len(self.roles) - 1)))
            self._load_role()
        else:
            self.var_role.set('')
            self.var_role_label.set('')
            self.var_role_opt.set(False)

    def _refresh_roles(self):
        self.role_tree.delete(*self.role_tree.get_children())
        for index, role in enumerate(self.roles):
            self.role_tree.insert('', 'end', iid=str(index), values=(
                role['role'], role['label'], '是' if role.get('optional') else ''))

    # -- 输入项 ----------------------------------------------------
    def _load_field(self):
        selection = self.field_tree.selection()
        if not selection:
            return
        self._shown_index = int(selection[0])
        field = self.fields[self._shown_index]
        self._loading_row = True
        try:
            self.var_field_key.set(field['key'])
            self.var_field_label.set(field['label'])
        finally:
            self._loading_row = False
        kind, _, table = str(field['type']).partition(':')
        self.var_field_kind.set(dict(FIELD_KINDS).get(kind, '数值'))
        if table:
            self.var_field_table.set(table)
        self.var_field_optional.set(bool(field.get('optional')))
        self.var_field_min.set('' if field.get('min') in (None, '') else str(field['min']))
        self.var_field_max.set('' if field.get('max') in (None, '') else str(field['max']))
        self.var_item_label.set(field.get('itemLabel') or '')
        self.subs = field.setdefault('fields', []) if field.get('type', '').startswith('LIST') else []
        self._refresh_subs()
        self._on_kind()

    def _add_field(self):
        self._collect()
        self.fields.append({'key': '', 'label': '', 'type': 'NUMBER'})
        self._refresh_fields()
        self.field_tree.selection_set(str(len(self.fields) - 1))
        self._load_field()

    def _del_field(self):
        index = self._row_index(self.field_tree, self.fields, '_shown_field')
        if index is None:
            return
        self.fields.pop(index)
        self._shown_field = None
        self._refresh_fields()
        if self.fields:
            self.field_tree.selection_set(str(min(index, len(self.fields) - 1)))
            self._load_field()

    def _refresh_fields(self):
        self.field_tree.delete(*self.field_tree.get_children())
        for index, field in enumerate(self.fields):
            extra = ''
            if field.get('type', '').startswith('LIST'):
                extra = f"行内 {len(field.get('fields') or [])} 项"
            elif field.get('type', '').startswith('REF'):
                extra = field['type'].split(':', 1)[1]
            elif field.get('min') not in (None, '') or field.get('max') not in (None, ''):
                extra = f"{field.get('min', '')}~{field.get('max', '')}"
            self.field_tree.insert('', 'end', iid=str(index), values=(
                field['key'], field['label'], field['type'], extra))

    def _on_kind(self):
        kind = {label: value for value, label in FIELD_KINDS}.get(
            self.var_field_kind.get(), 'NUMBER')
        needs_table = kind in ('REF', 'LIST')
        self.table_box.configure(state='readonly' if needs_table else 'disabled')
        self.item_label_entry.configure(state='normal' if kind == 'LIST' else 'disabled')
        self.sub_tree.configure(selectmode='browse' if kind == 'LIST' else 'none')
        self.optional_check.configure(state='normal' if kind == 'LIST' else 'disabled')
        if kind != 'LIST':
            self.var_field_optional.set(False)

    # -- 行内字段 --------------------------------------------------
    def _add_sub(self):
        selection = self.field_tree.selection()
        if not selection:
            return
        field = self.fields[int(selection[0])]
        if not str(field.get('type') or '').startswith('LIST'):
            return
        subs = field.setdefault('fields', [])
        subs.append({'key': f'quantity{len(subs) + 1}',
                     'label': f'数量{len(subs) + 1}', 'type': 'NUMBER', 'min': 0})
        self.subs = subs
        self._refresh_subs()

    def _edit_sub(self):
        selection = self.sub_tree.selection()
        if not selection or not self.subs:
            return
        index = int(selection[0])
        current = dict(self.subs[index])
        dialog = SubFieldDialog(self, current)
        self.wait_window(dialog)
        if dialog.result is None:
            return
        self.subs[index] = dialog.result
        self._refresh_subs()
        self.sub_tree.selection_set(str(index))
        self._schedule_preview()

    def _del_sub(self):
        selection = self.sub_tree.selection()
        if not selection or not self.subs:
            return
        self.subs.pop(int(selection[0]))
        self._refresh_subs()

    def _refresh_subs(self):
        self.sub_tree.delete(*self.sub_tree.get_children())
        for index, sub in enumerate(self.subs or []):
            self.sub_tree.insert('', 'end', iid=str(index),
                                 values=(sub.get('key', ''), sub.get('label', ''),
                                         sub.get('min', ''), sub.get('max', '')))

    # -- 数据 ------------------------------------------------------
    def _build_state(self):
        self.roles = []
        self.fields = []
        self.subs = []

    def _collect(self):
        if not hasattr(self, 'roles'):
            self.roles = []
            self.fields = []
            self.subs = []
        # 把当前详情面板的值写回当前行（选中项丢了也能写回）
        role_index = self._row_index(self.role_tree, self.roles, '_shown_role')
        if role_index is not None:
            role = self.roles[role_index]
            role['role'] = self.var_role.get().strip()
            role['label'] = self.var_role_label.get().strip()
            if self.var_role_opt.get():
                role['optional'] = True
            else:
                role.pop('optional', None)
        field_index = self._row_index(self.field_tree, self.fields, '_shown_field')
        if field_index is not None:
            field = self.fields[field_index]
            field['key'] = self.var_field_key.get().strip()
            field['label'] = self.var_field_label.get().strip()
            kind = {label: value for value, label in FIELD_KINDS}.get(
                self.var_field_kind.get(), 'NUMBER')
            field['type'] = kind if kind in ('NUMBER', 'TEXT', 'BOOLEAN') else (
                f'{kind}:{self.var_field_table.get()}')
            if self.var_field_optional.get():
                field['optional'] = True
            else:
                field.pop('optional', None)
            for name, var in (('min', self.var_field_min), ('max', self.var_field_max)):
                text = var.get().strip()
                if text:
                    try:
                        field[name] = float(text) if '.' in text else int(text)
                    except ValueError:
                        field.pop(name, None)
                else:
                    field.pop(name, None)
            if kind == 'LIST':
                field['itemLabel'] = self.var_item_label.get().strip() or field['label']
                field['fields'] = self.subs
                self._refresh_subs()
            else:
                field.pop('itemLabel', None)
                field.pop('fields', None)
        self.spec = {
            'key': self.var_key.get().strip(),
            'name': self.var_name.get().strip(),
            'roles': self.roles,
            'fields': self.fields,
        }

    def _generate(self):
        return generate_contract_code(self.spec)

    def _problems(self):
        problems = []
        if not self.spec['key']:
            problems.append('请先填合同名称（用来生成插件 key）')
        if not self.spec['name']:
            problems.append('合同名称不能为空')
        if not self.spec['roles']:
            problems.append('至少需要一个参与方角色')
        seen = set()
        for role in self.spec['roles']:
            if not role.get('role'):
                problems.append('参与方 role 不能为空')
            elif role['role'] in seen:
                problems.append(f'参与方角色重复：{role["role"]}')
            seen.add(role.get('role'))
            if not role.get('label'):
                problems.append(f'参与方 {role.get("role")} 缺显示名')
        seen_fields = set()
        for field in self.spec['fields']:
            key = field.get('key')
            if not key:
                problems.append('输入项 key 不能为空')
            elif not str(key).isidentifier():
                problems.append(f'输入项 key 建议用字母/数字/下划线：{key}')
            elif key in seen_fields:
                problems.append(f'输入项 key 重复：{key}')
            seen_fields.add(key)
            if not field.get('label'):
                problems.append(f'输入项 {key} 缺名称')
            if field['type'].startswith('LIST') and not (field.get('fields') or []):
                problems.append(f'清单 {key} 还没加行内字段')
        return problems


class IndustryBuilder(_Builder):
    kind = 'INDUSTRY'
    file_prefix = 'industry'

    def _build_form(self):
        self.fields: list[dict] = []
        form = self.form
        self.var_key = tk.StringVar()
        self.var_name = tk.StringVar()
        ttk.Label(form, text='插件 key', width=14).grid(
            row=0, column=0, sticky='w', padx=(0, 8), pady=3)
        ttk.Label(form, textvariable=self.var_key, foreground='#1d4ed8').grid(
            row=0, column=1, sticky='w', pady=3)
        ttk.Label(form, text='（按产业名称自动生成）', foreground='#6b7280').grid(
            row=0, column=2, sticky='w', padx=(6, 0))
        self._row(form, 1, '产业名称', lambda p: ttk.Entry(p, textvariable=self.var_name))
        self.var_name.trace_add('write', self._auto_plugin_key)
        ttk.Label(form, text='产业字段 FIELDS', font=FONT_BOLD).grid(
            row=2, column=0, columnspan=2, sticky='w', pady=(10, 2))
        self.field_tree = ttk.Treeview(
            form, columns=('key', 'name', 'type', 'table', 'value'), show='headings', height=9)
        for column, title, width in (('key', 'key', 110), ('name', '名称', 110),
                                     ('type', '类型', 70), ('table', '表', 80),
                                     ('value', '默认/公式', 150)):
            self.field_tree.heading(column, text=title)
            self.field_tree.column(column, width=width, anchor='w')
        self.field_tree.grid(row=3, column=0, columnspan=2, sticky='ew')
        self.field_tree.bind('<<TreeviewSelect>>', lambda e: self._load_field())
        buttons = ttk.Frame(form)
        buttons.grid(row=4, column=0, columnspan=2, sticky='w', pady=(4, 6))
        ttk.Button(buttons, text='新增字段', command=self._add_field).pack(side='left')
        ttk.Button(buttons, text='删除字段', command=self._del_field).pack(
            side='left', padx=(4, 0))
        ttk.Button(buttons, text='上移', command=lambda: self._move(-1)).pack(
            side='left', padx=(4, 0))
        ttk.Button(buttons, text='下移', command=lambda: self._move(1)).pack(
            side='left', padx=(4, 0))

        detail = ttk.Frame(form)
        detail.grid(row=5, column=0, columnspan=2, sticky='ew')
        detail.columnconfigure(1, weight=1)
        detail.columnconfigure(3, weight=1)
        self.var_field_key = tk.StringVar()
        self.var_field_name = tk.StringVar()
        self.var_field_type = tk.StringVar(value=INDUSTRY_TYPES[0][1])
        try:
            self.catalog = core.plugin_catalog(app.summary['path'])
        except Exception:  # noqa: BLE001
            self.catalog = {'groups': []}
        self.var_field_table = tk.StringVar(value=INDUSTRY_TABLES[0][1])
        self.var_default = tk.StringVar()
        self.var_formula = tk.StringVar()
        self.var_group = tk.StringVar()
        ttk.Label(detail, text='字段 key', width=14).grid(
            row=0, column=0, sticky='w', padx=(0, 8), pady=3)
        ttk.Label(detail, textvariable=self.var_field_key, foreground='#1d4ed8').grid(
            row=0, column=1, sticky='w', pady=3)
        ttk.Label(detail, text='（按名称自动生成）', foreground='#6b7280').grid(
            row=0, column=2, sticky='w', padx=(6, 0))
        self.field_name_entry = self._row(
            detail, 1, '名称', lambda p: ttk.Entry(p, textvariable=self.var_field_name))
        self._field_auto = True
        self._loading_row = False
        self.var_field_name.trace_add('write', self._auto_field)

        self.type_box = self._row(detail, 2, '类型', lambda p: ttk.Combobox(
            p, textvariable=self.var_field_type, state='readonly',
            values=[label for _v, label in INDUSTRY_TYPES]))
        self._row(detail, 3, '数据表', lambda p: ttk.Combobox(
            p, textvariable=self.var_field_table, state='readonly',
            values=[label for _v, label in INDUSTRY_TABLES]))
        self.default_box = self._row(
            detail, 4, '默认值', lambda p: ttk.Combobox(p, textvariable=self.var_default))
        self.formula_entry = self._row(
            detail, 5, '公式（可空）',
            lambda p: ttk.Entry(p, textvariable=self.var_formula, state='readonly'))
        ttk.Button(detail, text='可视化编辑…', command=self._open_formula).grid(
            row=5, column=2, sticky='w', padx=(6, 0))
        self.group_box = self._row(
            detail, 6, '分组（可空）', lambda p: ttk.Combobox(p, textvariable=self.var_group))
        self.group_box.configure(values=list(self.catalog.get('groups') or []))
        timer_row = ttk.Frame(detail)
        timer_row.grid(row=7, column=0, columnspan=4, sticky='w', pady=(6, 0))
        ttk.Label(timer_row, text='财年定时重算', width=14).pack(side='left')
        self.var_timer = tk.BooleanVar(value=False)
        ttk.Checkbutton(timer_row, text='启用 timerEnabled', variable=self.var_timer).pack(
            side='left')
        ttk.Label(timer_row, text='触发时机').pack(side='left', padx=(12, 4))
        self.var_timer_trigger = tk.StringVar(value='FY_START')
        ttk.Combobox(timer_row, textvariable=self.var_timer_trigger, state='readonly',
                     width=12, values=['FY_START', 'FY_END']).pack(side='left')
        self.type_box.bind('<<ComboboxSelected>>', lambda _e: self._on_type_change())
        self._on_type_change()
        ttk.Label(form, text='默认值写法：数字 0、文本 直接写、开关 True/False；公式只用 IF/round/min/max/abs/sqrt/pow/log/ln 与字段 key（从下拉选）',
                  foreground='#6b7280', wraplength=480, justify='left').grid(
            row=6, column=0, columnspan=2, sticky='w', pady=(6, 0))

        for var in (self.var_key, self.var_name, self.var_field_key, self.var_field_name,
                    self.var_field_type, self.var_field_table, self.var_default,
                    self.var_formula, self.var_group):
            var.trace_add('write', lambda *a: self._schedule_preview())

    def _auto_field(self, *_args):
        if getattr(self, '_loading_row', False):
            return
        index = self._shown()
        base = slug_key(self.var_field_name.get(), 'field')
        key = self._next_key(base, self.fields, 'key', index)
        self.var_field_key.set(key)
        if index is not None and index < len(self.fields):
            self.fields[index]['key'] = key

    def _field_keys(self) -> list[str]:
        keys = []
        for field in self.fields:
            key = str(field.get('key') or '').strip()
            if key and key not in keys:
                keys.append(key)
        return keys

    def _open_formula(self):
        keys = [(str(field.get('key') or ''), str(field.get('name') or ''))
                for field in self.fields if field.get('key')]
        editor = FormulaEditor(self, keys, self.var_formula.get(), self.var_formula.set)
        self.wait_window(editor)
        self._sync()

    def _on_type_change(self):
        if str(self.var_field_type.get()).startswith('开关'):
            self.default_box.configure(values=['True', 'False'])
        else:
            self.default_box.configure(values=[])

    def _load_field(self):
        selection = self.field_tree.selection()
        if not selection:
            return
        self._shown_index = int(selection[0])
        field = self.fields[self._shown_index]
        self._loading_row = True
        try:
            self.var_field_key.set(field.get('key', ''))
            self.var_field_name.set(field.get('name', ''))
        finally:
            self._loading_row = False
        self.var_field_type.set({value: label for value, label in INDUSTRY_TYPES}.get(
            field.get('type', 'NUMBER'), '数值'))
        self.var_field_table.set({value: label for value, label in INDUSTRY_TABLES}.get(
            field.get('table', 'entity'), '实体信息 entity'))
        self.var_default.set(core_text_default(field.get('default')))
        self.var_formula.set(field.get('formula', ''))
        self.var_group.set(field.get('group', ''))
        self.var_timer.set(bool(field.get('timerEnabled')))
        self.var_timer_trigger.set(str(field.get('timerTrigger') or 'FY_START'))
        self._on_type_change()

    def _clear_form(self):
        self._loading_row = True
        try:
            self.var_field_key.set('')
            self.var_field_name.set('')
            self.var_default.set('')
            self.var_formula.set('')
            self.var_group.set('')
            self.var_timer.set(False)
            self.var_timer_trigger.set('FY_START')
        finally:
            self._loading_row = False

    def _add_field(self):
        self._collect()
        self.fields.append({'key': '', 'name': '',
                            'type': 'NUMBER', 'table': 'entity', 'default': 0})
        self._refresh_fields()
        self.field_tree.selection_set(str(len(self.fields) - 1))
        self._load_field()

    def _del_field(self):
        index = self._shown()
        if index is None:
            return
        self.fields.pop(index)
        self._shown_index = None
        self._refresh_fields()
        if self.fields:
            self.field_tree.selection_set(str(min(index, len(self.fields) - 1)))
            self._load_field()
        else:
            self._clear_form()

    def _move(self, delta):
        selection = self.field_tree.selection()
        if not selection:
            return
        index = int(selection[0])
        target = index + delta
        if 0 <= target < len(self.fields):
            self.fields[index], self.fields[target] = self.fields[target], self.fields[index]
            self._refresh_fields()
            self.field_tree.selection_set(str(target))
            self._load_field()

    def _refresh_fields(self):
        self.field_tree.delete(*self.field_tree.get_children())
        for index, field in enumerate(self.fields):
            value = field.get('formula') or core_text_default(field.get('default'))
            self.field_tree.insert('', 'end', iid=str(index), values=(
                field.get('key', ''), field.get('name', ''), field.get('type', ''),
                field.get('table', ''), value))


    def _shown(self):
        """当前表单对应的行（树选中项丢了也能继续编辑同一行）。"""
        return self._row_index(self.field_tree, self.fields, '_shown_index')

    def _collect(self):
        if not hasattr(self, 'fields'):
            self.fields = []
        index = self._shown()
        if index is not None:
            field = self.fields[index]
            field['key'] = self.var_field_key.get().strip()
            field['name'] = self.var_field_name.get().strip()
            field['type'] = {label: value for value, label in INDUSTRY_TYPES}.get(
                self.var_field_type.get(), 'NUMBER')
            field['table'] = {label: value for value, label in INDUSTRY_TABLES}.get(
                self.var_field_table.get(), 'entity')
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
            group = self.var_group.get().strip()
            if group:
                field['group'] = group
            else:
                field.pop('group', None)
            if self.var_timer.get():
                field['timerEnabled'] = True
                field['timerTrigger'] = self.var_timer_trigger.get() or 'FY_START'
            else:
                field.pop('timerEnabled', None)
                field.pop('timerTrigger', None)
            if self.field_tree.exists(str(index)):
                value = field.get('formula') or core_text_default(field.get('default'))
                self.field_tree.item(str(index), values=(
                    field.get('key', ''), field.get('name', ''),
                    field.get('type', ''), field.get('table', ''), value))
        self.spec = {
            'key': self.var_key.get().strip(),
            'name': self.var_name.get().strip(),
            'fields': self.fields,
        }

    def _generate(self):
        return generate_industry_code(self.spec)

    def _problems(self):
        problems = []
        if not self.spec['key']:
            problems.append('请先填产业名称（用来生成插件 key）')
        if not self.spec['name']:
            problems.append('产业名称不能为空')
        if not self.spec['fields']:
            problems.append('至少需要一个产业字段')
        seen = set()
        for field in self.spec['fields']:
            key = field.get('key')
            if not key:
                problems.append('字段 key 不能为空')
            elif key in seen:
                problems.append(f'字段 key 重复：{key}')
            seen.add(key)
            if not field.get('name'):
                problems.append(f'字段 {key} 缺名称')
            if field.get('type') not in ('NUMBER', 'TEXT', 'BOOL'):
                problems.append(f'字段 {key} 类型非法')
            if field.get('table') not in ('entity', 'finance'):
                problems.append(f'字段 {key} 数据表必须是 entity/finance')
        return problems


def core_text_default(value) -> str:
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'True' if value else 'False'
    return str(value)


def _parse_literal(text: str):
    text = (text or '').strip()
    if text.lower() in ('true', 'false'):
        return text.lower() == 'true'
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text

FORMULA_FUNCTIONS = ('IF', 'round', 'min', 'max', 'abs', 'sqrt', 'pow', 'log', 'ln')
FORMULA_OPERATORS = ('+', '-', '*', '/', '%', '(', ')', ',')


def _tokenize_formula(text: str) -> list[str]:
    return re.findall(r'[A-Za-z0-9_\u4e00-\u9fff]+|[()+\-*/,%]', text or '')


def _format_tokens(tokens: list[str]) -> str:
    text = ' '.join(tokens)
    text = re.sub(r'\s*\(\s*', '(', text)
    text = re.sub(r'\s*\)', ')', text)
    text = re.sub(r'\s*,\s*', ', ', text)
    return text.strip()


class FormulaEditor(tk.Toplevel):
    """公式可视化编辑：点字段 / 运算符 / 函数拼表达式，实时校验。"""

    def __init__(self, master, fields, initial, on_ok):
        super().__init__(master)
        self.fields = list(fields)
        self.on_ok = on_ok
        self.tokens: list[str] = _tokenize_formula(initial)
        self.title('公式编辑器')
        self.transient(master.winfo_toplevel())
        try:
            self.grab_set()
        except Exception:  # noqa: BLE001
            pass
        self.geometry('860x580')
        self.minsize(780, 520)

        body = ttk.Frame(self, padding=10)
        body.pack(fill='both', expand=True)
        body.columnconfigure(0, weight=0, minsize=280)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        left = ttk.LabelFrame(body, text='可用字段（插入的是 key）', padding=6)
        left.grid(row=0, column=0, sticky='nsew')
        self.field_list = tk.Listbox(left, exportselection=False)
        scroll = ttk.Scrollbar(left, orient='vertical', command=self.field_list.yview)
        self.field_list.configure(yscrollcommand=scroll.set)
        self.field_list.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        for key, name in self.fields:
            self.field_list.insert('end', f'{name}  ({key})' if name else key)
        self.field_list.bind('<Double-1>', lambda _e: self._insert_field())
        ttk.Button(left, text='插入选中字段', command=self._insert_field).pack(
            side='bottom', fill='x', pady=(6, 0))

        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky='nsew', padx=(10, 0))

        ops = ttk.LabelFrame(right, text='运算符 / 括号', padding=6)
        ops.pack(fill='x')
        for index, op in enumerate(FORMULA_OPERATORS):
            ttk.Button(ops, text=op, width=4,
                       command=lambda token=op: self._add(token)).grid(
                row=0, column=index, padx=2, pady=2)

        funcs = ttk.LabelFrame(right, text='函数', padding=6)
        funcs.pack(fill='x', pady=(8, 0))
        for index, name in enumerate(FORMULA_FUNCTIONS):
            ttk.Button(funcs, text=name, width=6,
                       command=lambda token=name: self._add(token)).grid(
                row=index // 5, column=index % 5, padx=2, pady=2)

        number_row = ttk.Frame(right)
        number_row.pack(fill='x', pady=(8, 0))
        ttk.Label(number_row, text='数字').pack(side='left')
        self.number_var = tk.StringVar()
        ttk.Entry(number_row, textvariable=self.number_var, width=14).pack(
            side='left', padx=(6, 6))
        ttk.Button(number_row, text='插入数字', command=self._insert_number).pack(side='left')
        ttk.Button(number_row, text='删除上一步', command=self._undo).pack(side='left', padx=(12, 0))
        ttk.Button(number_row, text='清空', command=self._clear).pack(side='left', padx=(6, 0))

        expr_frame = ttk.LabelFrame(right, text='公式（只读）', padding=6)
        expr_frame.pack(fill='both', expand=True, pady=(8, 0))
        self.expr_text = tk.Text(expr_frame, height=3, wrap='word', font=FONT_MONO,
                                 state='disabled')
        self.expr_text.pack(fill='both', expand=True)
        self.status = ttk.Label(right, text='', wraplength=520, justify='left')
        self.status.pack(fill='x', pady=(6, 0))

        footer = ttk.Frame(self, padding=(10, 0, 10, 10))
        footer.pack(fill='x')
        ttk.Button(footer, text='确定', command=self._ok).pack(side='right')
        ttk.Button(footer, text='取消', command=self.destroy).pack(side='right', padx=(0, 6))
        ttk.Label(footer, foreground='#6b7280',
                  text='公式只做四则运算与上面这些函数；用字段 key，不是显示名').pack(side='left')
        self._refresh()

    # -- 编辑 ------------------------------------------------------
    def _add(self, token: str) -> None:
        if token in FORMULA_FUNCTIONS:
            self.tokens.extend([token, '('])
        else:
            self.tokens.append(token)
        self._refresh()

    def _insert_field(self) -> None:
        selection = self.field_list.curselection()
        if not selection:
            return
        key, _name = self.fields[int(selection[0])]
        self._add(key)

    def _insert_number(self) -> None:
        text = self.number_var.get().strip()
        if not text:
            return
        self._add(text)
        self.number_var.set('')

    def _undo(self) -> None:
        if self.tokens:
            self.tokens.pop()
            self._refresh()

    def _clear(self) -> None:
        self.tokens = []
        self._refresh()

    # -- 展示/校验 --------------------------------------------------
    def expression(self) -> str:
        return _format_tokens(self.tokens)

    def _refresh(self) -> None:
        expr = self.expression()
        self.expr_text.configure(state='normal')
        self.expr_text.delete('1.0', 'end')
        self.expr_text.insert('1.0', expr or '（空）')
        self.expr_text.configure(state='disabled')
        message, ok = self._check(expr)
        self.status.configure(text=message,
                              foreground='#15803d' if ok else '#b91c1c')

    def _check(self, expr: str) -> tuple[str, bool]:
        if not expr.strip():
            return '还没有公式，可以留空（不计算）', True
        try:
            tree = ast.parse(expr, mode='eval')
        except SyntaxError as exc:
            return f'语法错误：{exc.msg}', False
        allowed = {key for key, _name in self.fields} | set(FORMULA_FUNCTIONS)
        used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        unknown = sorted(used - allowed)
        if unknown:
            return f'未知字段 / 函数：{", ".join(unknown)}（字段请从左边选）', False
        return '✓ 公式合法', True

    def _ok(self) -> None:
        expr = self.expression()
        message, ok = self._check(expr)
        if not ok:
            messagebox.showerror(APP_TITLE, message, parent=self)
            return
        self.on_ok(expr)
        self.destroy()

class SubFieldDialog(tk.Toplevel):
    """清单行内字段（LIST 的 fields[]）编辑：key / 名称 / 下限 / 上限。"""

    def __init__(self, master, spec: dict):
        super().__init__(master)
        self.result: dict | None = None
        self.title('编辑清单行内字段')
        self.transient(master.winfo_toplevel())
        try:
            self.grab_set()
        except Exception:  # noqa: BLE001
            pass
        self.resizable(False, False)

        body = ttk.Frame(self, padding=12)
        body.pack(fill='both', expand=True)
        self.var_key = tk.StringVar(value=str(spec.get('key') or ''))
        self.var_label = tk.StringVar(value=str(spec.get('label') or ''))
        self.var_min = tk.StringVar(value='' if spec.get('min') is None else str(spec.get('min')))
        self.var_max = tk.StringVar(value='' if spec.get('max') is None else str(spec.get('max')))
        for row, (label, var) in enumerate((
                ('key', self.var_key), ('名称', self.var_label),
                ('数值下限（可空）', self.var_min), ('数值上限（可空）', self.var_max))):
            ttk.Label(body, text=label, width=14).grid(row=row, column=0, sticky='w', pady=4)
            ttk.Entry(body, textvariable=var, width=28).grid(
                row=row, column=1, sticky='ew', pady=4, padx=(6, 0))
        ttk.Label(body, text='清单行里除了这些数值字段，还会自动带一个 item（引用条目名）',
                  foreground='#6b7280', wraplength=320, justify='left').grid(
            row=4, column=0, columnspan=2, sticky='w', pady=(8, 0))
        buttons = ttk.Frame(body)
        buttons.grid(row=5, column=0, columnspan=2, sticky='e', pady=(10, 0))
        ttk.Button(buttons, text='取消', command=self.destroy).pack(side='right', padx=(6, 0))
        ttk.Button(buttons, text='确定', command=self._ok).pack(side='right')
        self.bind('<Return>', lambda _e: self._ok())
        self.bind('<Escape>', lambda _e: self.destroy())

    def _ok(self):
        key = self.var_key.get().strip()
        label = self.var_label.get().strip()
        if not key:
            messagebox.showerror(APP_TITLE, 'key 不能为空', parent=self)
            return
        if not label:
            messagebox.showerror(APP_TITLE, '名称不能为空', parent=self)
            return
        result = {'key': key, 'label': label, 'type': 'NUMBER'}
        for name, var in (('min', self.var_min), ('max', self.var_max)):
            text = var.get().strip()
            if not text:
                continue
            try:
                result[name] = float(text) if '.' in text else int(text)
            except ValueError:
                messagebox.showerror(APP_TITLE, f'{name} 必须是数字', parent=self)
                return
        self.result = result
        self.destroy()