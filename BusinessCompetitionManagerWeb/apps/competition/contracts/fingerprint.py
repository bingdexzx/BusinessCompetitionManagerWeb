"""合同实例导入指纹：由类型 + 财年 + 名称 + 参与方 + 输入决定，用于重导入幂等去重。

包内改动类型/财年/名称/参与方/输入 → 指纹变化 → 视为新合同（旧合同保留）。
不传 ``fiscal_year`` 时保持旧算法（兼容迁移里补算的历史指纹）。
本模块刻意不导入 Django：迁移里补算历史数据也要用同一套算法。
"""

import hashlib
import json


def contract_fingerprint(contract_type_key, name, parties, inputs, fiscal_year=None) -> str:
    """返回合同实例指纹（sha256 十六进制，64 字符）。"""
    normalized_parties = sorted(
        [[str(p.get('role') or ''), p.get('companyId')] for p in (parties or [])],
        key=lambda item: (item[0], item[1] or 0),
    )
    payload = {
        'type': str(contract_type_key or ''),
        'name': str(name or ''),
        'parties': normalized_parties,
        'inputs': inputs or {},
    }
    # 同一份合同模板在不同财年应视为两条实例；空财年不进入 payload，保持旧指纹兼容
    fy = str(fiscal_year if fiscal_year is not None else '').strip()
    if fy:
        payload['fiscalYear'] = fy
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()
