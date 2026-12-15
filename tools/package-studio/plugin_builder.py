"""可视化创建合同 / 产业插件：填表 → 实时生成插件源码 → 保存并登记 manifest。

生成的是「普通 dict 字面量」，不带 bcm_plugin_sdk 的构造函数依赖，
既能在 IDE 里补全（TYPE_CHECKING 导入），也符合 package-tools 的静态校验。
"""

from __future__ import annotations

import ast
import json
import logging
import math
import re

import tkinter as tk
from tkinter import messagebox, ttk

import core
import plugin_source
import plugin_templates

logger = logging.getLogger(__name__)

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
INDUSTRY_TYPES = (('NUMBER', '数值'), ('TEXT', '文本'), ('BOOL', '开关'),
                  ('DICT', '字典'), ('LIST', '列表'))
INDUSTRY_TABLES = (('entity', '实体信息 entity'), ('finance', '财务报表 finance'))
TIMER_OPS = (('SET', '设置为'), ('ADD', '增加'), ('SUB', '减少'))
TIMER_TRIGGERS = (('FY_START', '财年开始'), ('FY_END', '财年结束'))
TIMER_OP_LABELS = {code: label for code, label in TIMER_OPS}
TIMER_OP_CODES = {label: code for code, label in TIMER_OPS}
TIMER_TRIGGER_LABELS = {code: label for code, label in TIMER_TRIGGERS}
TIMER_TRIGGER_CODES = {label: code for code, label in TIMER_TRIGGERS}


def _pinyin(text: str) -> str:
    try:
        from pypinyin import lazy_pinyin  # type: ignore
    except Exception:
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


def _one_line(text) -> str:
    """名称/说明写成一行（防换行进 docstring/注释破坏语法）。"""
    return ' '.join(str(text or '').split())


def _comment(text) -> str:
    """注释里的用户文本：压成一行并把 # 换成全角，避免把后面内容变成代码。"""
    return _one_line(text).replace('#', '＃')[:300]


MERGE_NAMES = {
    'CONTRACT': ['CONTRACT_KEY', 'CONTRACT_NAME', 'PARTY_ROLES', 'INPUT_SCHEMA',
                 'MATERIAL_REGION', '_material_region_of_value', 'input_outputs'],
    'INDUSTRY': ['INDUSTRY_KEY', 'INDUSTRY_NAME', 'FIELDS', 'initial_values'],
}

MERGE_MARKERS = {
    'input_outputs': '输入项输出字段',
    '_material_region_of_value': '参与方字段值',
}


def _top_level_spans(source: str) -> dict[str, tuple[int, int, str]]:
    """顶层赋值/函数的名字 → (起始行下标, 结束行下标, 源码片段)。"""
    tree = ast.parse(source)
    lines = source.split('\n')
    found: dict[str, tuple[int, int, str]] = {}
    for node in tree.body:
        names: list[str] = []
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names = [node.target.id]
        elif isinstance(node, ast.FunctionDef):
            names = [node.name]
        for name in names:
            start = node.lineno - 1
            end = node.end_lineno
            found[name] = (start, end, '\n'.join(lines[start:end]))
    return found


def _merge_spec_source(original: str, generated: str, kind: str) -> str:
    """只替换“可视化定义”的常量/函数块，保留插件作者自己写的 import / check / apply。

    这样「可视化编辑已有插件」不会把手工代码（check/apply、自定义常量、辅助函数）冲掉。
    """
    names = MERGE_NAMES[kind]
    orig_lines = original.replace('\r\n', '\n').split('\n')
    gen_lines = generated.replace('\r\n', '\n').split('\n')
    orig = _top_level_spans(original)
    gen = _top_level_spans(generated)

    replacements: list[tuple[int, int, list[str]]] = []
    for name in names:
        if name not in orig or name not in gen:
            continue
        marker = MERGE_MARKERS.get(name)
        if marker and marker not in orig[name][2]:
            continue  # 作者自己的同名函数/常量，保持不动
        o_start, o_end, _ = orig[name]
        g_start, g_end, _ = gen[name]
        replacements.append((o_start, o_end, gen_lines[g_start:g_end]))

    insertions: list[str] = []
    for name in names:
        if name in gen and name not in orig:
            if name == 'input_outputs' and not gen[name][2]:
                continue
            g_start, g_end, _ = gen[name]
            insertions.extend(['', ''] + gen_lines[g_start:g_end])

    # 生成结果里已没有的定义（比如取消区域来源）→ 从原文件删掉
    deletions: list[tuple[int, int]] = []
    for name in names:
        if name in orig and name not in gen:
            marker = MERGE_MARKERS.get(name)
            if marker and marker not in orig[name][2]:
                continue
            deletions.append((orig[name][0], orig[name][1]))

    anchor = max((span[1] for name, span in orig.items() if name in names), default=None)
    if insertions:
        if anchor is None:
            raise ValueError('原插件里找不到可替换的常量块')
        orig_lines[anchor:anchor] = insertions
        shift = len(insertions)
        replacements = [
            (start + shift if start >= anchor else start,
             end + shift if end > anchor else end, lines)
            for start, end, lines in replacements
        ]
        deletions = [
            (start + shift if start >= anchor else start,
             end + shift if end > anchor else end)
            for start, end in deletions
        ]
    ops: list[tuple[int, int, list[str]]] = [
        (start, end, lines) for start, end, lines in replacements
    ] + [(start, end, []) for start, end in deletions]
    for start, end, lines in sorted(ops, key=lambda item: item[0], reverse=True):
        orig_lines[start:end] = lines
    return '\n'.join(orig_lines).rstrip() + '\n'


def _contract_outputs_helper(spec: dict) -> list[str]:
    """生成 ``input_outputs(ctx)``：每个输入项的预设输出字段。"""
    fields = [field for field in spec.get('fields') or [] if field.get('key')]
    material_region = spec.get('material_region') or None
    if not any(str(field.get('type') or '').upper() == 'LIST:MATERIALS' for field in fields):
        material_region = None
    named = plugin_templates.resolve_output_names(fields, material_region)
    presets = [(field, outputs) for field, outputs in zip(fields, named, strict=False) if outputs]
    if not presets:
        return []
    lines = [
        '',
        'def input_outputs(ctx) -> dict:',
        '    """输入项输出字段（与旧引擎合同的输入节点同名）。',
        '',
        '    - 能直接算的（条目列表、数量合计、总价、区域/城市…）已经算好；',
        '    - TODO 注释是旧引擎有、但当前语义/区域参数还没定下来的输出，按提示补一行即可。',
        '    """',
        '    out: dict = {}',
    ]
    for field, outputs in presets:
        key = str(field.get('key'))
        label = str(field.get('label') or key)
        lines.append(f'    # 输入项「{_comment(label)}」')
        if str(field.get('type') or '').upper().startswith('LIST:'):
            rows = plugin_templates.safe_ident(f'_rows_{key}')
            lines.append(f'    {rows} = ctx.input_list({key!r})')
        for output in outputs:
            if output['kind'] == 'value':
                for prelude_line in output.get('prelude') or []:
                    lines.append(f'    {prelude_line}')
                lines.append(f"    out[{output['name']!r}] = {output['expr']}")
            else:
                lines.append(
                    f"    # TODO {output['name']}：{_comment(output['note'])}")
    lines += ['    return out', '']
    return lines


def generate_contract_code(spec: dict) -> str:
    key = spec.get('key', '').strip()
    name = spec.get('name', '').strip() or key
    lines = [
        _py(f'{_one_line(name)}（合同插件，由比赛包工坊生成）。'),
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
    lines += [']']
    has_material_list = any(
        str(field.get('type') or '').upper() == 'LIST:MATERIALS'
        for field in spec.get('fields') or [])
    material_region = spec.get('material_region') or {}
    if has_material_list and material_region.get('party') and material_region.get('field'):
        body = ', '.join(
            f'{_py(k)}: {_py(v)}' for k, v in material_region.items()
            if k in ('party', 'field'))
        lines += [
            '',
            '# 原料清单总价的区域来源：参与方该字段的值 → ctx.node_region() → 区域价',
            f'MATERIAL_REGION = {{{body}}}',
            '',
            '',
            'def _material_region_of_value(ctx, value) -> str:',
            '    """把参与方字段值（区域名 / 城市节点名 / 列表 / 逗号分隔）换成区域名。"""',
            "    if value is None or value == '':",
            "        return ''",
            '    if isinstance(value, (list, tuple)):',
            "        tokens = [str(item).strip() for item in value]",
            '    else:',
            '        text = str(value)',
            "        for sep in ('，', '、', '；', ';', '|', '/'):",
            "            text = text.replace(sep, ',')",
            "        tokens = [part.strip() for part in text.split(',')]",
            '    tokens = [token for token in tokens if token]',
            "    if not tokens:",
            "        return ''",
            "    return ctx.node_region(tokens[0]) or tokens[0]",
            '',
        ]
    lines += _contract_outputs_helper(spec)
    lines += [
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
        '    # 需要输入项输出字段时：outputs = input_outputs(ctx)',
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
        _py(f'{_one_line(name)}（产业插件，由比赛包工坊生成）。'),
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
        '# 字段定义：table=entity（实体信息表）/ finance（财务报表）；公式实时重算，财年定时器按 timerOp 与 timerValue/timerValueField 执行',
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
            if field.get('timerOp'):
                pairs.append(('timerOp', field['timerOp']))
            if field.get('timerValue') is not None:
                pairs.append(('timerValue', field['timerValue']))
            if field.get('timerValueField'):
                pairs.append(('timerValueField', field['timerValueField']))
        lines.append(f'    {_dict_item(pairs)},')
    lines += [']']
    if spec.get('raw_initial'):
        lines += ['', '', spec['raw_initial'].rstrip()]
    elif spec.get('emit_initial'):
        lines += [
            '',
            '',
            'def initial_values():',
            '    """公司成立时的字段初始值；不写这个函数时用字段 default。"""',
            '    return {',
        ]
        for key, value in (spec.get('initial') or {}).items():
            lines.append(f'        {_py(key)}: {_py(value)},')
        lines += ['    }']
    lines.append('')
    return '\n'.join(lines)


class _Builder(tk.Toplevel):
    kind = 'CONTRACT'

    def __init__(self, master, app, source_file: str | None = None):
        super().__init__(master)
        self.app = app
        self.spec: dict = {}
        self._preview_job = None
        self.source_file = source_file
        self._loading_plugin = False
        self._raw_initial = ''
        loaded = None
        if source_file:
            loaded = self._load_existing(source_file)
        kind_label = '合同' if self.kind == 'CONTRACT' else '产业'
        verb = '可视化编辑' if loaded else '可视化新建'
        self.title(f'{verb}{kind_label}插件')
        self.transient(master.winfo_toplevel())
        self.geometry('1180x900')
        self.minsize(1000, 780)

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
        if loaded:
            self._adopt(loaded)
        self.bind('<Escape>', lambda _e: self.destroy())
        self.after(50, self._sync)

    def _load_existing(self, rel: str) -> dict:
        """把已有插件源码解析成 spec（失败给出可操作提示）。"""
        root = core._root(self.app.summary['path'])
        path = root / rel
        try:
            source = path.read_text(encoding='utf-8')
        except OSError as exc:
            raise core.StudioError(f'读取插件失败：{exc}') from exc
        self._original_source = source
        try:
            return plugin_source.parse_plugin_source(source, self.kind)
        except plugin_source.PluginParseError as exc:
            raise core.StudioError(
                f'{rel} 里含有动态表达式，无法可视化编辑：{exc}\n'
                '请在「插件」页签用代码编辑器修改。') from exc

    def _adopt(self, spec: dict) -> None:
        self._loading_plugin = True
        try:
            self.var_key.set(spec.get('key') or '')
            self.var_name.set(spec.get('name') or '')
        finally:
            self._loading_plugin = False
        self._prefill(spec)

    def _prefill(self, spec: dict) -> None:
        raise NotImplementedError

    def _paste_fields(self) -> None:
        """粘贴 Excel 多行：合同=输入项，产业=字段。"""
        contract = self.kind == 'CONTRACT'
        dialog = PasteDialog(self, 'contract' if contract else 'industry')
        self.wait_window(dialog)
        if not dialog.result:
            return
        rows, errors = dialog.result
        if contract:
            existing = {str(field.get('label')) for field in self.fields}
            for row in rows:
                row = dict(row)
                row.setdefault('key', '')
                row['label'] = str(row.get('label') or '').strip()
                if row['label'] in existing:
                    errors.append(f'输入项「{row["label"]}」已存在，已跳过')
                    continue
                existing.add(row['label'])
                kind = str(row.get('type') or 'NUMBER').upper()
                if kind in ('REF', 'LIST'):
                    table = str(row.pop('table', '') or '').strip() or 'materials'
                    row['type'] = f'{kind}:{table}'
                    if kind == 'LIST':
                        row.setdefault('itemLabel', row['label'].replace('清单', '') or row['label'])
                        row.setdefault('fields', [{'key': 'quantity', 'label': '数量',
                                                   'type': 'NUMBER', 'min': 1}])
                else:
                    row.pop('table', None)
                    row['type'] = kind
                self.fields.append(row)
            self._refresh_fields()
        else:
            self._insert_industry_rows(rows, errors)
        if errors:
            messagebox.showwarning(APP_TITLE, '部分行未导入：\n\n' + '\n'.join(errors[:20]))
        self._schedule_preview()

    def _insert_industry_rows(self, rows: list[dict], errors: list[str]) -> None:
        existing_names = {str(field.get('name')) for field in self.fields}
        fresh = []
        for row in rows:
            row = dict(row)
            if row.get('name') in existing_names:
                errors.append(f'字段「{row.get("name")}」已存在，已跳过')
                continue
            existing_names.add(str(row.get('name')))
            row.setdefault('key', '')
            fresh.append(row)
        resolved, problems = plugin_templates.resolve_industry_formulas(
            fresh, list(self.fields) + fresh)
        errors.extend(problems)
        self.fields.extend(resolved)
        self._refresh_fields()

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
        if getattr(self, '_loading_plugin', False) or getattr(self, 'source_file', None):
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
        except Exception as exc:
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
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc), parent=self)
            return
        if problems:
            messagebox.showerror(APP_TITLE, '保存前请先修正：\n\n' + '\n'.join(problems),
                                 parent=self)
            return
        code = self._generate()
        edit_mode = bool(self.source_file)
        if edit_mode and getattr(self, '_original_source', ''):
            try:
                code = _merge_spec_source(self._original_source, code, self.kind)
            except Exception as exc:
                messagebox.showerror(
                    APP_TITLE,
                    f'无法把改动合并进原插件（{exc}）。\n'
                    '请改用「插件」页签的代码编辑器修改，避免覆盖自定义代码。',
                    parent=self)
                return
        try:
            rel = core.write_plugin_source(
                self.app.summary['path'], self.kind, self.spec['key'],
                self.spec['name'], code,
                overwrite=edit_mode, rel_path=self.source_file if edit_mode else None)
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc), parent=self)
            return
        try:
            self.app.sync_package(silent=True)
        except Exception:
            self.app.refresh(('manifest', 'plugins'))
        self.app.plugin_tab.select_file(rel)
        self.destroy()
        action = '已更新' if edit_mode else '已创建'
        messagebox.showinfo(APP_TITLE, f'{action} {rel}（manifest 已更新，校验用「校验 / 打包」）')


class ContractBuilder(_Builder):
    kind = 'CONTRACT'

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

        tools_row = ttk.Frame(form)
        tools_row.grid(row=13, column=0, columnspan=2, sticky='w', pady=(8, 0))
        ttk.Button(tools_row, text='插入模板…', command=self._insert_templates).pack(
            side='left')
        ttk.Button(tools_row, text='从 Excel 粘贴…', command=self._paste_fields).pack(
            side='left', padx=(6, 0))

        region_frame = ttk.LabelFrame(
            form, text='原料清单总价 · 区域来源（参与方字段 → 区域 → 按区域价算总价）', padding=4)
        region_frame.grid(row=14, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        region_row = ttk.Frame(region_frame)
        region_row.pack(fill='x')
        ttk.Label(region_row, text='参与方').pack(side='left')
        self.var_region_party = tk.StringVar(value='（不指定）')
        self.region_party_box = ttk.Combobox(
            region_row, textvariable=self.var_region_party, state='readonly', width=18)
        self.region_party_box.pack(side='left', padx=(4, 10))
        ttk.Label(region_row, text='区域字段').pack(side='left')
        self.var_region_field = tk.StringVar(value='（不指定）')
        self.region_field_box = ttk.Combobox(
            region_row, textvariable=self.var_region_field, state='readonly', width=26)
        self.region_field_box.pack(side='left', padx=(4, 8))
        ttk.Label(region_row, text='（不选 = 全国均价；选了 = 取该参与方这个字段的值定区域）',
                  foreground='#6b7280').pack(side='left')
        try:
            self.catalog = core.plugin_catalog(self.app.summary['path'])
        except Exception:
            self.catalog = {'fields': []}
        self._region_party_map: dict[str, str] = {}
        self._region_field_map: dict[str, str] = {}
        self._refresh_region_options()

        snippet_frame = ttk.LabelFrame(
            form, text='参与方字段（选参与方+字段，复制 ctx.company_field 片段，粘到 check/apply）',
            padding=4)
        snippet_frame.grid(row=15, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        snippet_row = ttk.Frame(snippet_frame)
        snippet_row.pack(fill='x')
        ttk.Label(snippet_row, text='参与方').pack(side='left')
        self.var_snippet_party = tk.StringVar()
        self.snippet_party_box = ttk.Combobox(
            snippet_row, textvariable=self.var_snippet_party, state='readonly', width=16)
        self.snippet_party_box.pack(side='left', padx=(4, 8))
        ttk.Label(snippet_row, text='字段').pack(side='left')
        self.var_snippet_field = tk.StringVar()
        self.snippet_field_box = ttk.Combobox(
            snippet_row, textvariable=self.var_snippet_field, state='readonly', width=22)
        self.snippet_field_box.pack(side='left', padx=(4, 8))
        ttk.Button(snippet_row, text='复制片段',
                   command=self._copy_party_field).pack(side='left')
        ttk.Button(snippet_row, text='复制数值版',
                   command=lambda: self._copy_party_field(numeric=True)).pack(
            side='left', padx=(4, 0))
        self.var_snippet_preview = tk.StringVar()
        ttk.Entry(snippet_frame, textvariable=self.var_snippet_preview, state='readonly',
                  font=FONT_MONO).pack(fill='x', pady=(4, 0))
        self._refresh_snippet_options()

        outputs_frame = ttk.LabelFrame(
            form, text='输出字段（选中输入项后显示；与旧引擎输入节点同名，生成代码里可 out[...] 取）',
            padding=4)
        outputs_frame.grid(row=16, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        self.output_tree = ttk.Treeview(
            outputs_frame, columns=('name', 'label', 'kind'), show='headings', height=4)
        for column, title, width in (('name', '输出字段', 190), ('label', '说明', 250),
                                     ('kind', '可算', 60)):
            self.output_tree.heading(column, text=title)
            self.output_tree.column(column, width=width, anchor='w')
        self.output_tree.pack(fill='x')

        for var in (self.var_key, self.var_name, self.var_role, self.var_role_label,
                    self.var_field_key, self.var_field_label, self.var_field_kind,
                    self.var_field_table, self.var_field_min, self.var_field_max,
                    self.var_item_label):
            var.trace_add('write', lambda *a: self._schedule_preview())
        for var in (self.var_role_opt, self.var_field_optional):
            var.trace_add('write', lambda *a: self._schedule_preview())
        for var in (self.var_region_party, self.var_region_field):
            var.trace_add('write', lambda *a: (self._schedule_preview(),
                                               self._refresh_outputs()))
        for var in (self.var_snippet_party, self.var_snippet_field):
            var.trace_add('write', lambda *a: self._update_snippet_preview())
        self.kind_box.bind('<<ComboboxSelected>>', lambda e: self._on_kind())
        self._on_kind()

    # -- 原料总价区域来源 ------------------------------------------
    def _refresh_region_options(self):
        """参与方下拉 = 当前角色；字段下拉 = 包里所有产业字段。"""
        party_map = {'（不指定）': ''}
        for role in getattr(self, 'roles', []) or []:
            label = str(role.get('label') or role.get('role') or '').strip()
            role_key = str(role.get('role') or '').strip()
            if not label and not role_key:
                continue
            party_map[f'{label or role_key}（{role_key or label}）'] = role_key or label
        field_map = {'（不指定）': ''}
        for field in (getattr(self, 'catalog', {}) or {}).get('fields') or []:
            key = str(field.get('key') or '')
            if not key or key in field_map.values():
                continue
            field_map[f'{field.get("name") or key}（{key}）'] = key
        self._region_party_map = party_map
        self._region_field_map = field_map
        if hasattr(self, 'region_party_box'):
            self.region_party_box.configure(values=list(party_map))
            if self.var_region_party.get() not in party_map:
                self.var_region_party.set('（不指定）')
        if hasattr(self, 'region_field_box'):
            self.region_field_box.configure(values=list(field_map))
            if self.var_region_field.get() not in field_map:
                self.var_region_field.set('（不指定）')
        self._refresh_snippet_options(party_map, field_map)

    def _refresh_snippet_options(self, party_map=None, field_map=None):
        """参与方字段片段下拉：默认选第一个角色 / 第一个字段。"""
        party_map = party_map if party_map is not None else getattr(
            self, '_region_party_map', {'（不指定）': ''})
        field_map = field_map if field_map is not None else getattr(
            self, '_region_field_map', {'（不指定）': ''})
        if not hasattr(self, 'snippet_party_box'):
            return
        parties = [display for display, value in party_map.items() if value]
        fields = [display for display, value in field_map.items() if value]
        self.snippet_party_box.configure(values=parties)
        self.snippet_field_box.configure(values=fields)
        if self.var_snippet_party.get() not in parties:
            self.var_snippet_party.set(parties[0] if parties else '')
        if self.var_snippet_field.get() not in fields:
            self.var_snippet_field.set(fields[0] if fields else '')
        self._update_snippet_preview()

    def _party_field_code(self, numeric: bool = False) -> str:
        party = self._region_party_map.get(self.var_snippet_party.get(), '')
        field_key = self._region_field_map.get(self.var_snippet_field.get(), '')
        if not party or not field_key:
            return ''
        code = f"ctx.company_field({party!r}, {field_key!r}, 0)"
        return f'ctx.number({code})' if numeric else code

    def _update_snippet_preview(self, *_args):
        numeric = getattr(self, '_snippet_numeric', False)
        self.var_snippet_preview.set(self._party_field_code(numeric))

    def _copy_party_field(self, numeric: bool = False):
        code = self._party_field_code(numeric)
        if not code:
            messagebox.showinfo(APP_TITLE, '先在左边选好参与方和字段', parent=self)
            return
        self._snippet_numeric = numeric
        self.var_snippet_preview.set(code)
        try:
            self.clipboard_clear()
            self.clipboard_append(code)
            self.update_idletasks()
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f'复制失败：{exc}', parent=self)
            return
        messagebox.showinfo(APP_TITLE, f'已复制：\n{code}\n\n粘到 check(ctx) / apply(ctx) 里即可。',
                            parent=self)

    def _material_region(self):
        party = self._region_party_map.get(self.var_region_party.get(), '')
        field_key = self._region_field_map.get(self.var_region_field.get(), '')
        if party and field_key:
            return {'party': party, 'field': field_key}
        return None

    def _apply_material_region(self, region):
        region = region or {}
        party, field_key = str(region.get('party') or ''), str(region.get('field') or '')
        for display, value in self._region_party_map.items():
            if value and value == party:
                self.var_region_party.set(display)
                break
        for display, value in self._region_field_map.items():
            if value and value == field_key:
                self.var_region_field.set(display)
                break

    # -- 模板 / 粘贴 / 回填 ----------------------------------------
    def _insert_templates(self):
        dialog = TemplateDialog(self, [
            ('参与方角色', plugin_templates.CONTRACT_ROLE_PACKS),
            ('输入项', plugin_templates.CONTRACT_INPUT_PACKS),
        ])
        self.wait_window(dialog)
        if not dialog.result:
            return
        self._collect()
        added_roles = 0
        added_fields = 0
        for pack in dialog.result:
            for role in pack.get('roles') or []:
                label = str(role.get('label') or '').strip()
                if not label or any(item.get('label') == label for item in self.roles):
                    continue
                item = {'role': '', 'label': label}
                if role.get('optional'):
                    item['optional'] = True
                item['role'] = self._next_key(
                    slug_key(label) or 'party', self.roles + [item], 'role', None)
                self.roles.append(item)
                added_roles += 1
            for field in pack.get('fields') or []:
                label = str(field.get('label') or '').strip()
                if not label or any(item.get('label') == label for item in self.fields):
                    continue
                kind = str(field.get('type') or 'NUMBER').upper()
                item = {'key': '', 'label': label, 'type': kind}
                if kind in ('REF', 'LIST'):
                    item['type'] = f'{kind}:{field.get("table") or "materials"}'
                    if kind == 'LIST':
                        item['itemLabel'] = field.get('itemLabel') or label
                        item['fields'] = [dict(sub) for sub in field.get('fields') or []]
                for bound in ('min', 'max'):
                    if field.get(bound) is not None:
                        item[bound] = field[bound]
                if field.get('optional'):
                    item['optional'] = True
                item['key'] = self._next_key(
                    slug_key(label) or 'input', self.fields + [item], 'key', None)
                self.fields.append(item)
                added_fields += 1
        self._refresh_roles()
        self._refresh_fields()
        if self.roles:
            self.role_tree.selection_set(str(len(self.roles) - 1))
            self._load_role()
        if self.fields:
            self.field_tree.selection_set(str(len(self.fields) - 1))
            self._load_field()
        self._schedule_preview()
        if not (added_roles or added_fields):
            messagebox.showinfo(APP_TITLE, '所选模板里的角色/输入项都已存在', parent=self)

    def _prefill(self, spec: dict) -> None:
        self.roles = [dict(role) for role in spec.get('roles') or []]
        self.fields = [dict(field) for field in spec.get('fields') or []]
        self._refresh_roles()
        self._refresh_region_options()
        self._apply_material_region(spec.get('material_region'))
        self._refresh_fields()
        if self.roles:
            self.role_tree.selection_set('0')
            self._load_role()
        if self.fields:
            self.field_tree.selection_set('0')
            self._load_field()
        self._sync()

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
        self._refresh_region_options()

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
        self._refresh_outputs()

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
        if hasattr(self, 'output_tree'):
            self._refresh_outputs()

    def _refresh_outputs(self):
        """按当前输入项类型列出预设输出字段。"""
        tree = getattr(self, 'output_tree', None)
        if tree is None:
            return
        for item in tree.get_children():
            tree.delete(item)
        index = self._row_index(self.field_tree, self.fields, '_shown_field')
        if index is None or index >= len(self.fields):
            return
        # 以表单当前值为准（改类型/表名后不用等 _collect）
        field = dict(self.fields[index])
        kind = {label: value for value, label in FIELD_KINDS}.get(
            self.var_field_kind.get(), 'NUMBER')
        field['type'] = kind if kind in ('NUMBER', 'TEXT', 'BOOLEAN') else (
            f'{kind}:{self.var_field_table.get()}')
        field['key'] = self.var_field_key.get().strip()
        field['label'] = self.var_field_label.get().strip()
        if not field.get('key'):
            return
        merged = [dict(item) for item in self.fields]
        merged[index] = field
        named = plugin_templates.resolve_output_names(merged, self._material_region())
        for output in named[index]:
            tree.insert('', 'end', values=(
                output['name'],
                output['label'] + ('（TODO）' if output['kind'] == 'todo' else ''),
                '待补' if output['kind'] == 'todo' else '可算'))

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
    def _collect(self):
        # 模板/粘贴生成的行可能没有 key，按显示名补上（重名自动 _2）
        for role in getattr(self, 'roles', []) or []:
            if not role.get('role'):
                role['role'] = self._next_key(
                    slug_key(str(role.get('label') or '')) or 'party',
                    self.roles, 'role', None)
        for field in getattr(self, 'fields', []) or []:
            if not field.get('key'):
                field['key'] = self._next_key(
                    slug_key(str(field.get('label') or '')) or 'input',
                    self.fields, 'key', None)
        if hasattr(self, 'region_party_box'):
            self._refresh_region_options()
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
            'material_region': self._material_region(),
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
        party_selected = self._region_party_map.get(self.var_region_party.get(), '')
        field_selected = self._region_field_map.get(self.var_region_field.get(), '')
        if bool(party_selected) != bool(field_selected):
            problems.append('原料区域来源：参与方和字段要么都选，要么都不选')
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
            form, columns=('key', 'name', 'type', 'table', 'value', 'initial'),
            show='headings', height=9)
        for column, title, width in (('key', 'key', 100), ('name', '名称', 100),
                                     ('type', '类型', 60), ('table', '表', 70),
                                     ('value', '默认/公式', 130), ('initial', '成立初始值', 90)):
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
        ttk.Button(buttons, text='插入模板…', command=self._insert_templates).pack(
            side='left', padx=(10, 0))
        ttk.Button(buttons, text='从 Excel 粘贴…', command=self._paste_fields).pack(
            side='left', padx=(6, 0))

        detail = ttk.Frame(form)
        detail.grid(row=5, column=0, columnspan=2, sticky='ew')
        detail.columnconfigure(1, weight=1)
        detail.columnconfigure(3, weight=1)
        self.var_field_key = tk.StringVar()
        self.var_field_name = tk.StringVar()
        self.var_field_type = tk.StringVar(value=INDUSTRY_TYPES[0][1])
        try:
            self.catalog = core.plugin_catalog(self.app.summary['path'])
        except Exception:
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
        ttk.Label(timer_row, text='财年定时器', width=14).pack(side='left')
        self.var_timer = tk.BooleanVar(value=False)
        ttk.Checkbutton(timer_row, text='启用', variable=self.var_timer).pack(side='left')
        ttk.Label(timer_row, text='触发时机').pack(side='left', padx=(12, 4))
        self.var_timer_trigger = tk.StringVar(value='财年开始')
        ttk.Combobox(timer_row, textvariable=self.var_timer_trigger, state='readonly',
                     width=10, values=[label for _v, label in TIMER_TRIGGERS]).pack(side='left')
        timer_action_row = ttk.Frame(detail)
        timer_action_row.grid(row=8, column=0, columnspan=4, sticky='w', pady=(4, 0))
        ttk.Label(timer_action_row, text='操作', width=14).pack(side='left')
        self.var_timer_op = tk.StringVar(value='设置为')
        ttk.Combobox(timer_action_row, textvariable=self.var_timer_op, state='readonly',
                     width=10, values=[label for _v, label in TIMER_OPS]).pack(
            side='left', padx=(0, 12))
        ttk.Label(timer_action_row, text='值').pack(side='left')
        self.var_timer_value = tk.StringVar()
        ttk.Entry(timer_action_row, textvariable=self.var_timer_value, width=24).pack(
            side='left', padx=(4, 0))
        ttk.Label(timer_action_row, text='（固定值；未选操作/值不生效）',
                  foreground='#6b7280').pack(side='left', padx=(8, 0))
        timer_ref_row = ttk.Frame(detail)
        timer_ref_row.grid(row=9, column=0, columnspan=4, sticky='w', pady=(4, 0))
        ttk.Label(timer_ref_row, text='引用字段', width=14).pack(side='left')
        self.var_timer_field = tk.StringVar()
        self.timer_field_box = ttk.Combobox(
            timer_ref_row, textvariable=self.var_timer_field, state='readonly',
            width=24, values=[''])
        self.timer_field_box.pack(side='left', padx=(4, 0))
        ttk.Label(timer_ref_row, text='（可空；非空时优先于固定值）',
                  foreground='#6b7280').pack(side='left', padx=(8, 0))
        self.var_field_initial = tk.StringVar()
        self._row(detail, 10, '成立初始值', lambda p: ttk.Entry(
            p, textvariable=self.var_field_initial))
        ttk.Label(detail, text='（可空；不填用上面的默认值）', foreground='#6b7280').grid(
            row=10, column=2, sticky='w', padx=(6, 0))
        initial_row = ttk.Frame(detail)
        initial_row.grid(row=11, column=0, columnspan=4, sticky='w', pady=(6, 0))
        self.var_emit_initial = tk.BooleanVar(value=False)
        self.emit_initial_check = ttk.Checkbutton(
            initial_row, text='生成 initial_values()（公司成立时的初始值）',
            variable=self.var_emit_initial)
        self.emit_initial_check.pack(side='left')
        self.initial_note = ttk.Label(initial_row, text='', foreground='#6b7280')
        self.initial_note.pack(side='left', padx=(10, 0))
        self.type_box.bind('<<ComboboxSelected>>', lambda _e: self._on_type_change())
        self._on_type_change()
        ttk.Label(form, text='默认值写法：数字 0、文本 直接写、开关 True/False；公式只用 IF/round/min/max/abs/sqrt/pow/log/ln 与字段 key（从下拉选）；财年定时器的值按字段类型填写（开关 True/False，DICT/LIST 填 JSON），也可在引用字段选本插件其他字段（非空时优先）',
                  foreground='#6b7280', wraplength=480, justify='left').grid(
            row=6, column=0, columnspan=2, sticky='w', pady=(6, 0))

        for var in (self.var_key, self.var_name, self.var_field_key, self.var_field_name,
                    self.var_field_type, self.var_field_table, self.var_default,
                    self.var_formula, self.var_group, self.var_timer,
                    self.var_timer_trigger, self.var_timer_op, self.var_timer_value,
                    self.var_timer_field,
                    self.var_field_initial):
            var.trace_add('write', lambda *a: self._schedule_preview())
        self.var_emit_initial.trace_add('write', lambda *a: self._schedule_preview())

    def _auto_field(self, *_args):
        if getattr(self, '_loading_row', False):
            return
        index = self._shown()
        base = slug_key(self.var_field_name.get(), 'field')
        key = self._next_key(base, self.fields, 'key', index)
        self.var_field_key.set(key)
        if index is not None and index < len(self.fields):
            self.fields[index]['key'] = key

    # -- 模板 / 粘贴 / 回填 ----------------------------------------
    def _insert_templates(self):
        dialog = TemplateDialog(self, [('产业字段模板包', plugin_templates.INDUSTRY_PACKS)])
        self.wait_window(dialog)
        if not dialog.result:
            return
        self._collect()
        rows: list[dict] = []
        for pack in dialog.result:
            for field in pack.get('fields') or []:
                rows.append(dict(field))
        errors: list[str] = []
        self._insert_industry_rows(rows, errors)
        if errors:
            messagebox.showwarning(APP_TITLE, '部分模板字段未导入：\n\n' + '\n'.join(errors[:20]),
                                   parent=self)
        if self.fields:
            self.field_tree.selection_set(str(len(self.fields) - 1))
            self._load_field()
        self._schedule_preview()

    def _insert_industry_rows(self, rows: list[dict], errors: list[str]) -> None:
        """行业字段/模板行 → 补 key、解析公式占位符、去重后追加。"""
        existing_names = {str(field.get('name')) for field in self.fields}
        fresh: list[dict] = []
        for row in rows:
            item = dict(row)
            name = str(item.get('name') or '').strip()
            if not name:
                errors.append('有一行没有字段名，已跳过')
                continue
            if name in existing_names:
                errors.append(f'字段「{name}」已存在，已跳过')
                continue
            existing_names.add(name)
            item['name'] = name
            item.setdefault('key', '')
            item['key'] = self._next_key(
                slug_key(name, 'field'), self.fields + fresh, 'key', None)
            fresh.append(item)
        resolved, problems = plugin_templates.resolve_industry_formulas(
            fresh, list(self.fields) + fresh)
        errors.extend(problems)
        self.fields.extend(resolved)
        self._refresh_fields()

    def _prefill(self, spec: dict) -> None:
        initial = spec.get('initial') or {}
        self.fields = []
        for field in spec.get('fields') or []:
            item = dict(field)
            key = item.get('key')
            if key in initial:
                item['initial'] = initial[key]
            self.fields.append(item)
        raw_initial = spec.get('raw_initial') or ''
        self._raw_initial = raw_initial
        if raw_initial:
            self.var_emit_initial.set(False)
            self.emit_initial_check.configure(state='disabled')
            self.initial_note.configure(
                text='检测到自定义 initial_values()：保存时原样写回，这里只读')
        else:
            self.var_emit_initial.set(bool(initial))
        self._refresh_fields()
        self._sync()
        if self.fields:
            self.field_tree.selection_set('0')
            self._load_field()
        else:
            self._clear_form()

    def _open_formula(self):
        keys = [{'key': str(field.get('key') or ''),
                 'name': str(field.get('name') or ''),
                 'group': str(field.get('group') or ''),
                 'type': str(field.get('type') or 'NUMBER')}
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
        self.var_field_type.set(dict(INDUSTRY_TYPES).get(
            field.get('type', 'NUMBER'), '数值'))
        self.var_field_table.set(dict(INDUSTRY_TABLES).get(
            field.get('table', 'entity'), '实体信息 entity'))
        self.var_default.set(core_text_default(field.get('default')))
        self.var_formula.set(field.get('formula', ''))
        self.var_group.set(field.get('group', ''))
        self.var_timer.set(bool(field.get('timerEnabled')))
        trigger_code = str(field.get('timerTrigger') or 'FY_START').upper()
        self.var_timer_trigger.set(TIMER_TRIGGER_LABELS.get(trigger_code, trigger_code))
        op_code = str(field.get('timerOp') or '').upper()
        self.var_timer_op.set(TIMER_OP_LABELS.get(op_code, op_code) if op_code else '')
        self.var_timer_value.set(core_text_default(field.get('timerValue')))
        self.var_timer_field.set(str(field.get('timerValueField') or ''))
        self.var_field_initial.set(core_text_default(field.get('initial')))
        self._refresh_timer_field_choices()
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
            self.var_timer_trigger.set('财年开始')
            self.var_timer_op.set('设置为')
            self.var_timer_value.set('')
            self.var_timer_field.set('')
            self.var_field_initial.set('')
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
                field.get('table', ''), value, core_text_default(field.get('initial'))))
        self._refresh_timer_field_choices()

    def _refresh_timer_field_choices(self, index=None):
        box = getattr(self, 'timer_field_box', None)
        if box is None:
            return
        if index is None:
            index = self._shown()
        values = ['']
        for field_index, field in enumerate(self.fields):
            key = str(field.get('key') or '').strip()
            if field_index != index and key:
                values.append(key)
        current = self.var_timer_field.get().strip()
        if current and current not in values:
            values.append(current)
        box.configure(values=values)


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
                if field['type'] in ('DICT', 'LIST'):
                    try:
                        field['default'] = json.loads(default_text)
                    except ValueError:
                        field['default'] = default_text
                else:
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
                trigger_label = self.var_timer_trigger.get()
                field['timerTrigger'] = TIMER_TRIGGER_CODES.get(trigger_label, trigger_label) or 'FY_START'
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
                        field.get('type', 'NUMBER'), self.var_timer_value.get())
                    if timer_value is None:
                        field.pop('timerValue', None)
                    else:
                        field['timerValue'] = timer_value
            else:
                field.pop('timerEnabled', None)
                field.pop('timerTrigger', None)
                field.pop('timerOp', None)
                field.pop('timerValue', None)
                field.pop('timerValueField', None)
            initial_text = self.var_field_initial.get().strip()
            if initial_text:
                field['initial'] = _parse_literal(initial_text)
            else:
                field.pop('initial', None)
            if self.field_tree.exists(str(index)):
                value = field.get('formula') or core_text_default(field.get('default'))
                self.field_tree.item(str(index), values=(
                    field.get('key', ''), field.get('name', ''),
                    field.get('type', ''), field.get('table', ''), value,
                    core_text_default(field.get('initial'))))
        self._collect_initial_values()
        self.spec = {
            'key': self.var_key.get().strip(),
            'name': self.var_name.get().strip(),
            'fields': self.fields,
            'initial': self.spec.get('initial') or {},
            'emit_initial': self.spec.get('emit_initial', False),
            'raw_initial': getattr(self, '_raw_initial', ''),
        }

    def _collect_initial_values(self) -> None:
        """生成 initial_values() 的键值：勾选后没写初始值的字段用默认值兜底。"""
        emit = bool(self.var_emit_initial.get()) and not getattr(self, '_raw_initial', '')
        initial: dict = {}
        if emit:
            for field in self.fields:
                key = field.get('key')
                if not key or field.get('formula'):
                    continue
                value = field.get('initial', field.get('default'))
                if value is None:
                    continue
                initial[key] = value
        self.spec_initial = initial
        self.spec['initial'] = initial
        self.spec['emit_initial'] = emit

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
        field_types = {
            str(field.get('key')): str(field.get('type') or 'NUMBER').upper()
            for field in self.spec['fields'] if field.get('key')
        }
        for field in self.spec['fields']:
            key = field.get('key')
            if not key:
                problems.append('字段 key 不能为空')
            elif key in seen:
                problems.append(f'字段 key 重复：{key}')
            seen.add(key)
            if not field.get('name'):
                problems.append(f'字段 {key} 缺名称')
            if field.get('type') not in ('NUMBER', 'TEXT', 'BOOL', 'DICT', 'LIST'):
                problems.append(f'字段 {key} 类型非法')
            elif field.get('type') == 'DICT' and not isinstance(field.get('default'), (dict, type(None))):
                problems.append(f'字段 {key} 默认值必须是 JSON 对象')
            elif field.get('type') == 'LIST' and not isinstance(field.get('default'), (list, type(None))):
                problems.append(f'字段 {key} 默认值必须是 JSON 数组')
            if field.get('table') not in ('entity', 'finance'):
                problems.append(f'字段 {key} 数据表必须是 entity/finance')
            if field.get('formula') and field.get('type') != 'NUMBER':
                problems.append(f'字段 {key} 只有数值字段能写公式')
            if field.get('timerEnabled'):
                problem = _timer_problem(field, field_types)
                if problem:
                    problems.append(f'字段 {key} {problem}')
        formulas = {field['key']: str(field.get('formula') or '').strip()
                    for field in self.spec['fields']
                    if field.get('key') and str(field.get('formula') or '').strip()}
        if formulas:
            keys = {str(field.get('key')) for field in self.spec['fields'] if field.get('key')}
            refs: dict[str, set] = {}
            for key, formula in formulas.items():
                try:
                    tree = ast.parse(formula, mode='eval')
                except SyntaxError as exc:
                    problems.append(f'{key} 公式语法错误：{exc.msg}')
                    continue
                used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
                unknown = sorted(used - keys - set(FORMULA_FUNCTIONS))
                if unknown:
                    problems.append(f'{key} 公式引用了不存在的字段：{", ".join(unknown)}')
                refs[key] = used & keys
            state: dict[str, int] = {}
            stack: list[str] = []

            def _visit(node: str):
                if state.get(node) == 1:
                    start = stack.index(node)
                    return stack[start:] + [node]
                if state.get(node) == 2:
                    return None
                state[node] = 1
                stack.append(node)
                for dep in sorted(refs.get(node) or []):
                    cycle = _visit(dep)
                    if cycle:
                        return cycle
                stack.pop()
                state[node] = 2
                return None

            for node in list(refs):
                cycle = _visit(node)
                if cycle:
                    problems.append(f'公式循环引用：{" → ".join(cycle)}')
                    break
        return problems


def core_text_default(value) -> str:
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'True' if value else 'False'
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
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


def _parse_field_literal(field_type: str, text: str):
    """按字段类型解析工坊里的固定值（定时器值/默认值）。空串返回 None。"""
    raw = (text or '').strip()
    if not raw:
        return None
    field_type = str(field_type or 'NUMBER').upper()
    if field_type in ('DICT', 'LIST'):
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    if field_type in ('TEXT', 'REF', 'DATE'):
        return raw
    if field_type in ('BOOL', 'BOOLEAN'):
        lowered = raw.lower()
        if lowered in ('true', 'false'):
            return lowered == 'true'
        return raw
    return _parse_literal(raw)


def _timer_problem(field: dict, field_types: dict | None = None) -> str:
    """工坊保存前校验财年定时器配置；空字符串表示有效。"""
    if not field.get('timerEnabled'):
        return ''
    if str(field.get('formula') or '').strip():
        return '财年定时器不能与公式同时配置（公式会实时重算并覆盖定时器）'
    if str(field.get('timerTrigger') or '').upper() not in ('FY_START', 'FY_END'):
        return '请配置财年定时器的触发时机'
    op = str(field.get('timerOp') or '').upper()
    if op not in ('SET', 'ADD', 'SUB'):
        return '请选择财年定时器的操作（设置为/增加/减少）'
    field_type = str(field.get('type') or 'NUMBER').upper()
    if field_type == 'BOOLEAN':
        field_type = 'BOOL'
    if op in ('ADD', 'SUB') and field_type not in ('NUMBER', 'DICT', 'LIST'):
        return f'{field_type} 字段不支持增加/减少定时操作'
    value_field = field.get('timerValueField')
    if value_field is not None and not isinstance(value_field, str):
        return '财年定时器引用字段必须是字段键文本'
    source_key = str(value_field or '').strip()
    if source_key:
        if source_key == str(field.get('key') or '').strip():
            return '财年定时器不能引用自身'
        if field_types is not None:
            source_type = field_types.get(source_key)
            if source_type is None:
                return f'财年定时器引用了未定义的字段：{source_key}'
            source_type = str(source_type or 'NUMBER').upper()
            if source_type == 'BOOLEAN':
                source_type = 'BOOL'
            if source_type != field_type:
                return f'财年定时器引用字段 {source_key} 的类型必须与目标字段一致'
        return ''
    value = field.get('timerValue')
    if value is None:
        return '请填写财年定时器的值'
    if field_type == 'NUMBER':
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return '数值字段的定时值必须是有限数字'
        try:
            finite = math.isfinite(float(value))
        except (OverflowError, ValueError):
            finite = False
        if not finite:
            return '数值字段的定时值必须是有限数字'
    elif field_type == 'BOOL':
        if not isinstance(value, bool):
            return '开关字段的定时值必须是 True/False'
    elif field_type in ('TEXT', 'REF', 'DATE'):
        if not isinstance(value, str):
            return '文本字段的定时值必须是文本'
    elif field_type == 'DICT':
        if not isinstance(value, dict):
            return '字典字段的定时值必须是 JSON 对象'
    elif field_type == 'LIST':
        if not isinstance(value, list):
            return '列表字段的定时值必须是 JSON 数组'
    return ''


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
        except Exception:
            logger.debug('grab_set 失败', exc_info=True)
        self.geometry('860x580')
        self.minsize(780, 520)

        body = ttk.Frame(self, padding=10)
        body.pack(fill='both', expand=True)
        body.columnconfigure(0, weight=0, minsize=280)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        left = ttk.LabelFrame(body, text='可用字段（插入的是 key）', padding=6)
        left.grid(row=0, column=0, sticky='nsew')
        self.field_search_var = tk.StringVar()
        search_entry = ttk.Entry(left, textvariable=self.field_search_var)
        search_entry.pack(fill='x', pady=(0, 4))
        self.field_search_var.trace_add('write', lambda *a: self._render_field_list())
        self.field_list = tk.Listbox(left, exportselection=False)
        scroll = ttk.Scrollbar(left, orient='vertical', command=self.field_list.yview)
        self.field_list.configure(yscrollcommand=scroll.set)
        self.field_list.pack(side='left', fill='both', expand=True)
        scroll.pack(side='right', fill='y')
        self._display_items: list[dict | None] = []
        self._render_field_list()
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

        wrap_row = ttk.Frame(right)
        wrap_row.pack(fill='x', pady=(8, 0))
        ttk.Label(wrap_row, text='包一层').pack(side='left')
        for label, wrap in (('取整', 'int'), ('四舍五入2位', 'round2'), ('不小于0', 'max0'),
                            ('绝对值', 'abs')):
            ttk.Button(wrap_row, text=label, width=11,
                       command=lambda mode=wrap: self._wrap(mode)).pack(
                side='left', padx=(4, 0))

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

    def _render_field_list(self) -> None:
        """按分组渲染字段列表（分组是标题行，选中时跳过）。"""
        self.field_list.delete(0, 'end')
        self._display_items = []
        keyword = self.field_search_var.get().strip().lower()
        groups: dict[str, list[dict]] = {}
        for field in self.fields:
            item = field if isinstance(field, dict) else {
                'key': field[0], 'name': field[1] if len(field) > 1 else '',
                'group': '', 'type': 'NUMBER'}
            if keyword and keyword not in str(item.get('name', '')).lower() \
                    and keyword not in str(item.get('key', '')).lower():
                continue
            groups.setdefault(str(item.get('group') or '未分组'), []).append(item)
        for group in sorted(groups):
            self.field_list.insert('end', f'—— {group} ——')
            self._display_items.append(None)
            for item in groups[group]:
                name = item.get('name') or item.get('key')
                self.field_list.insert('end', f'{name}  ({item.get("key")})')
                self._display_items.append(item)

    def _insert_field(self) -> None:
        selection = self.field_list.curselection()
        if not selection:
            return
        item = self._display_items[int(selection[0])]
        if item is None:
            return
        self._add(str(item.get('key')))

    def _wrap(self, mode: str) -> None:
        """把当前表达式整体包一层函数。"""
        expr = _format_tokens(self.tokens)
        if not expr:
            return
        wrapped = {
            'int': f'int({expr})',
            'round2': f'round({expr}, 2)',
            'max0': f'max({expr}, 0)',
            'abs': f'abs({expr})',
        }.get(mode)
        if not wrapped:
            return
        self.tokens = _tokenize_formula(wrapped)
        self._refresh()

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
        allowed = {
            str(field.get('key') if isinstance(field, dict) else field[0])
            for field in self.fields
        } | set(FORMULA_FUNCTIONS)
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
        except Exception:
            logger.debug('grab_set 失败', exc_info=True)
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


class TemplateDialog(tk.Toplevel):
    """模板包多选：每个分区一个列表，选中后按顺序插入。"""

    def __init__(self, master, sections: list[tuple[str, list[dict]]]):
        super().__init__(master)
        self.result: list[dict] = []
        self.title('插入模板')
        self.transient(master.winfo_toplevel())
        try:
            self.grab_set()
        except Exception:
            logger.debug('grab_set 失败', exc_info=True)
        self.geometry('720x460')
        body = ttk.Frame(self, padding=12)
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='勾选要插入的模板（可多选）：',
                  font=FONT_BOLD).pack(anchor='w')
        columns = ttk.Frame(body)
        columns.pack(fill='both', expand=True, pady=(8, 0))
        self._lists: list[tuple[str, list[dict], tk.Listbox]] = []
        for index, (title, packs) in enumerate(sections):
            frame = ttk.LabelFrame(columns, text=title, padding=6)
            frame.grid(row=0, column=index, sticky='nsew', padx=(0, 8) if index == 0 else (8, 0))
            columns.columnconfigure(index, weight=1)
            frame.rowconfigure(0, weight=1)
            frame.columnconfigure(0, weight=1)
            listbox = tk.Listbox(frame, selectmode='extended', height=12, exportselection=False)
            scroll = ttk.Scrollbar(frame, orient='vertical', command=listbox.yview)
            listbox.configure(yscrollcommand=scroll.set)
            listbox.grid(row=0, column=0, sticky='nsew')
            scroll.grid(row=0, column=1, sticky='ns')
            for pack in packs:
                listbox.insert('end', f'{pack["title"]} — {pack.get("desc", "")}')
            self._lists.append((title, packs, listbox))
        preview_frame = ttk.LabelFrame(body, text='说明', padding=6)
        preview_frame.pack(fill='x', pady=(10, 0))
        self.preview = ttk.Label(preview_frame, text='', wraplength=640, justify='left',
                                 foreground='#374151')
        self.preview.pack(anchor='w')
        for _title, _packs, listbox in self._lists:
            listbox.bind('<<ListboxSelect>>', lambda _e: self._show_preview())

        buttons = ttk.Frame(body)
        buttons.pack(fill='x', pady=(10, 0))
        ttk.Button(buttons, text='插入所选', command=self._ok).pack(side='right')
        ttk.Button(buttons, text='取消', command=self.destroy).pack(side='right', padx=(0, 6))
        self.bind('<Escape>', lambda _e: self.destroy())

    def _show_preview(self) -> None:
        lines = []
        for _title, packs, listbox in self._lists:
            for index in listbox.curselection():
                pack = packs[index]
                lines.append(f'· {pack["title"]}：{pack.get("desc", "")}')
        self.preview.configure(text='\n'.join(lines) or '')

    def _ok(self) -> None:
        chosen: list[dict] = []
        for _title, packs, listbox in self._lists:
            for index in listbox.curselection():
                chosen.append(packs[index])
        if not chosen:
            messagebox.showinfo(APP_TITLE, '请先选中至少一个模板', parent=self)
            return
        self.result = chosen
        self.destroy()


class PasteDialog(tk.Toplevel):
    """粘贴 Excel 多行（Tab 分隔）批量生成字段/输入项。"""

    def __init__(self, master, kind: str):
        super().__init__(master)
        self.result: tuple[list[dict], list[str]] | None = None
        self.kind = kind
        contract = kind == 'contract'
        self.title('从 Excel 粘贴' + ('合同输入项' if contract else '产业字段'))
        self.transient(master.winfo_toplevel())
        try:
            self.grab_set()
        except Exception:
            logger.debug('grab_set 失败', exc_info=True)
        self.geometry('700x480')
        body = ttk.Frame(self, padding=12)
        body.pack(fill='both', expand=True)
        hint = (plugin_templates.CONTRACT_PASTE_HINT if contract
                else plugin_templates.INDUSTRY_PASTE_HINT)
        ttk.Label(body, text=hint, justify='left', foreground='#374151',
                  wraplength=660).pack(anchor='w')
        container = ttk.Frame(body)
        container.pack(fill='both', expand=True, pady=(8, 0))
        self.text = tk.Text(container, font=FONT_MONO, wrap='none', height=14)
        yscroll = ttk.Scrollbar(container, orient='vertical', command=self.text.yview)
        self.text.configure(yscrollcommand=yscroll.set)
        self.text.pack(side='left', fill='both', expand=True)
        yscroll.pack(side='right', fill='y')
        buttons = ttk.Frame(body)
        buttons.pack(fill='x', pady=(10, 0))
        ttk.Button(buttons, text='导入', command=self._ok).pack(side='right')
        ttk.Button(buttons, text='取消', command=self.destroy).pack(side='right', padx=(0, 6))
        self.bind('<Escape>', lambda _e: self.destroy())
        self.text.focus_set()

    def _ok(self) -> None:
        raw = self.text.get('1.0', 'end')
        parser = (plugin_templates.parse_pasted_contract if self.kind == 'contract'
                  else plugin_templates.parse_pasted_industry)
        rows, errors = parser(raw)
        if len(rows) > 500:
            messagebox.showwarning(
                APP_TITLE, f'一次最多导入 500 行（当前 {len(rows)} 行），请分批粘贴。',
                parent=self)
            return
        if not rows:
            messagebox.showwarning(
                APP_TITLE, '没有可导入的行' + ('：\n' + '\n'.join(errors[:10]) if errors else ''),
                parent=self)
            return
        self.result = (rows, errors)
        self.destroy()
