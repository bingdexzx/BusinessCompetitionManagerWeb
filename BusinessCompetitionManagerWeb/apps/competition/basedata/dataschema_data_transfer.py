"""数据文件（记录 + 关系链接）的导出与导入。

导出为单个 JSON：每个类型的全部记录（编码/名称/字段值）加全部记录间关系链接
（按关系键与两端记录的编码/名称定位，不含内部 ID）。两端不是记录的链接（如
地图节点）无法导出，只计数进 skippedNonRecordLinks。

导入要求模型配置已先行导入（类型、字段、关系定义存在）。合并语义：记录按
「类型键 + 编码（其次名称）」匹配，已存在跳过、缺失创建；关系按「关系键 + 两端
记录」建立，已存在跳过。单条失败跳过并计入报告，不回滚已成功项，可重复导入。
"""

from __future__ import annotations

from datetime import date, datetime

from django.utils import timezone

from . import dataschema as svc
from .models import (
    DataModelObject, DataModelRecord, DataModelRelation, DataModelRelationType,
    DataModelType,
)

DATA_FILE_FORMAT = 'bcm-data-model-data'
DATA_FILE_VERSION = 1
MAX_IMPORT_RECORDS = 20000
MAX_IMPORT_LINKS = 20000
MAX_REPORT_ERRORS = 100


def _json_value(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def export_data_file() -> dict:
    """导出当前比赛库的全部记录与关系链接。"""
    types = []
    for type_obj in DataModelType.objects.order_by('id'):
        records = svc.records_by_type_key(type_obj.key, with_data=True)
        types.append({
            'key': type_obj.key,
            'records': [
                {
                    'code': record.code,
                    'name': record.name,
                    'data': {
                        key: _json_value(value)
                        for key, value in (record.data or {}).items()
                    },
                }
                for record in records
            ],
        })

    records = list(
        DataModelRecord.objects.select_related('type').order_by('id'))
    record_map = {record.pk: record for record in records}
    relations = []
    skipped_non_record_links = 0
    links = list(
        DataModelRelation.objects.select_related(
            'relation_type', 'from_object', 'to_object').order_by('id'))
    for link in links:
        from_obj, to_obj = link.from_object, link.to_object
        from_record = (
            record_map.get(from_obj.ref_id)
            if from_obj.kind == DataModelObject.Kind.RECORD else None)
        to_record = (
            record_map.get(to_obj.ref_id)
            if to_obj.kind == DataModelObject.Kind.RECORD else None)
        if from_record is None or to_record is None:
            skipped_non_record_links += 1
            continue
        relations.append({
            'relation': link.relation_type.key,
            'from': {
                'typeKey': from_record.type.key,
                'code': from_record.code,
                'name': from_record.name,
            },
            'to': {
                'typeKey': to_record.type.key,
                'code': to_record.code,
                'name': to_record.name,
            },
            'attrs': link.attrs or {},
        })
    return {
        'format': DATA_FILE_FORMAT,
        'version': DATA_FILE_VERSION,
        'exportedAt': timezone.now().isoformat(),
        'types': types,
        'relations': relations,
        'skippedNonRecordLinks': skipped_non_record_links,
    }


def _prepare(payload) -> dict:
    if not isinstance(payload, dict):
        raise svc.DataSchemaError('数据文件格式不正确')
    if payload.get('format') != DATA_FILE_FORMAT:
        raise svc.DataSchemaError('不是有效的数据文件，请使用本系统导出的数据文件')
    if payload.get('version') != DATA_FILE_VERSION:
        raise svc.DataSchemaError('数据文件版本不受支持，请使用当前版本导出的文件')
    raw_types = payload.get('types') or []
    raw_links = payload.get('relations') or []
    if not isinstance(raw_types, list) or not isinstance(raw_links, list):
        raise svc.DataSchemaError('数据文件缺少类型记录或关系列表')

    types = []
    seen_types: set[str] = set()
    total_records = 0
    for index, raw in enumerate(raw_types, start=1):
        if not isinstance(raw, dict):
            raise svc.DataSchemaError(f'第 {index} 个类型数据格式不正确')
        type_key = svc.validate_type_key(raw.get('key'))
        if type_key in seen_types:
            raise svc.DataSchemaError(f'数据文件中的类型「{type_key}」重复')
        seen_types.add(type_key)
        raw_records = raw.get('records')
        if raw_records is None:
            raw_records = []
        if not isinstance(raw_records, list):
            raise svc.DataSchemaError(f'类型「{type_key}」的记录列表格式不正确')
        records = []
        for record_index, record_raw in enumerate(raw_records, start=1):
            if not isinstance(record_raw, dict):
                raise svc.DataSchemaError(
                    f'类型「{type_key}」的第 {record_index} 条记录格式不正确')
            data = record_raw.get('data')
            if data is None:
                data = {}
            if not isinstance(data, dict):
                raise svc.DataSchemaError(
                    f'类型「{type_key}」的第 {record_index} 条记录 data 必须是对象')
            records.append({
                'code': str(record_raw.get('code') or '').strip(),
                'name': str(record_raw.get('name') or '').strip(),
                'data': data,
            })
        total_records += len(records)
        types.append({'key': type_key, 'records': records})

    links = []
    for index, raw in enumerate(raw_links, start=1):
        if not isinstance(raw, dict):
            raise svc.DataSchemaError(f'第 {index} 条关系格式不正确')
        relation_key = str(raw.get('relation') or '').strip()
        if not relation_key:
            raise svc.DataSchemaError(f'第 {index} 条关系缺少关系键')
        ends = {}
        for side in ('from', 'to'):
            end_raw = raw.get(side)
            if not isinstance(end_raw, dict):
                raise svc.DataSchemaError(
                    f'第 {index} 条关系的 {side} 端格式不正确')
            ends[side] = {
                'typeKey': str(end_raw.get('typeKey') or '').strip(),
                'code': str(end_raw.get('code') or '').strip(),
                'name': str(end_raw.get('name') or '').strip(),
            }
        attrs = raw.get('attrs')
        if attrs is None:
            attrs = {}
        if not isinstance(attrs, dict):
            raise svc.DataSchemaError(f'第 {index} 条关系的属性必须是对象')
        links.append({
            'relation': relation_key,
            'from': ends['from'],
            'to': ends['to'],
            'attrs': attrs,
        })

    if total_records > MAX_IMPORT_RECORDS:
        raise svc.DataSchemaError(
            f'数据文件包含 {total_records} 条记录，'
            f'单次最多导入 {MAX_IMPORT_RECORDS} 条')
    if len(links) > MAX_IMPORT_LINKS:
        raise svc.DataSchemaError(
            f'数据文件包含 {len(links)} 条关系，'
            f'单次最多导入 {MAX_IMPORT_LINKS} 条')
    return {'types': types, 'links': links}


class _ImportState:
    """导入过程中的记录索引：类型键 → 编码/名称 → 记录（含本次新建的）。"""

    def __init__(self):
        self._maps: dict[str, dict] = {}

    def for_type(self, type_key: str) -> dict:
        maps = self._maps.get(type_key)
        if maps is None:
            records = list(
                DataModelRecord.objects.filter(type__key=type_key)
                .only('id', 'code', 'name', 'type_id').order_by('id'))
            codes = {record.code: record for record in records if record.code}
            names: dict[str, DataModelRecord] = {}
            for record in records:
                if record.name and record.name not in names:
                    names[record.name] = record
            maps = {'codes': codes, 'names': names}
            self._maps[type_key] = maps
        return maps

    @staticmethod
    def find(maps: dict, code: str, name: str):
        if code:
            record = maps['codes'].get(code)
            if record is not None:
                return record
        if name:
            return maps['names'].get(name)
        return None

    @staticmethod
    def register(maps: dict, record: DataModelRecord) -> None:
        if record.code:
            maps['codes'][record.code] = record
        if record.name and record.name not in maps['names']:
            maps['names'][record.name] = record


def import_data_file(payload) -> dict:
    """合并导入数据文件，返回记录/关系的新建、跳过与错误清单。"""
    config = _prepare(payload)
    report = {
        'ok': True,
        'typesTotal': len(config['types']),
        'typesMissing': [],
        'recordsTotal': 0,
        'recordsCreated': 0,
        'recordsSkipped': 0,
        'linksTotal': len(config['links']),
        'linksCreated': 0,
        'linksSkipped': 0,
        'linksMissing': 0,
        'errors': [],
    }
    state = _ImportState()

    def add_error(message: str) -> None:
        report['errors'].append(message)
        if len(report['errors']) >= MAX_REPORT_ERRORS:
            report['errors'].append('错误过多，已停止导入')

    def halted() -> bool:
        return len(report['errors']) >= MAX_REPORT_ERRORS

    existing_types = {
        t.key: t for t in DataModelType.objects.all()
    }
    for type_data in config['types']:
        if halted():
            break
        type_key = type_data['key']
        type_obj = existing_types.get(type_key)
        if type_obj is None:
            report['typesMissing'].append(type_key)
            report['recordsTotal'] += len(type_data['records'])
            if type_data['records']:
                add_error(
                    f'类型「{type_key}」不存在，请先导入包含该类型的数据建模配置')
            continue
        maps = state.for_type(type_key)
        for record_data in type_data['records']:
            if halted():
                break
            report['recordsTotal'] += 1
            code, name = record_data['code'], record_data['name']
            if state.find(maps, code, name) is not None:
                report['recordsSkipped'] += 1
                continue
            try:
                record = svc.create_record(type_obj, {
                    'code': code, 'name': name, 'data': record_data['data'],
                })
            except svc.DataSchemaError as exc:
                add_error(f'类型「{type_key}」记录「{name or code or "?"}」导入失败：{exc}')
                continue
            state.register(maps, record)
            report['recordsCreated'] += 1

    relation_cache: dict[str, DataModelRelationType | None] = {}

    def relation_type(key: str):
        if key not in relation_cache:
            relation_cache[key] = DataModelRelationType.objects.filter(
                key=key).first()
        return relation_cache[key]

    for index, link_data in enumerate(config['links'], start=1):
        if halted():
            break
        rel = relation_type(link_data['relation'])
        if rel is None or not rel.is_active:
            report['linksMissing'] += 1
            add_error(
                f'第 {index} 条：关系定义不存在或已停用：{link_data["relation"]}')
            continue
        ends: dict[str, DataModelRecord] = {}
        problem = None
        for side, expected_key in (
                ('from', rel.from_type_key), ('to', rel.to_type_key)):
            end = link_data[side]
            if end['typeKey'] and end['typeKey'] != expected_key:
                problem = (
                    f'{side} 端类型不符：文件为 {end["typeKey"]}，'
                    f'关系要求 {expected_key}')
                break
            maps = state.for_type(expected_key)
            record = state.find(maps, end['code'], end['name'])
            if record is None:
                problem = (
                    f'{side} 端记录不存在：{expected_key} 的'
                    f'「{end["name"] or end["code"] or "?"}」')
                break
            ends[side] = record
        if problem is not None:
            report['linksMissing'] += 1
            add_error(
                f'第 {index} 条（{rel.key} {link_data["from"]["name"] or "?"} → '
                f'{link_data["to"]["name"] or "?"}）：{problem}')
            continue
        try:
            svc.create_relation_link(rel, ends['from'], ends['to'],
                                     link_data['attrs'])
            report['linksCreated'] += 1
        except svc.DataSchemaConflict:
            report['linksSkipped'] += 1
        except svc.DataSchemaError as exc:
            add_error(
                f'第 {index} 条（{rel.key} {link_data["from"]["name"] or "?"} → '
                f'{link_data["to"]["name"] or "?"}）：{exc}')
    if any(link['relation'] == 'sites.materials' for link in config['links']):
        from .map_materials import sync_mine_materials

        if 'materials' in existing_types and existing_types['materials'].fields.filter(
                key='node_prices', is_active=True).exists():
            result = sync_mine_materials(apply=True, quotes_only=True)
            report['pricesFilled'] = result['pricesFilled']
    return report
