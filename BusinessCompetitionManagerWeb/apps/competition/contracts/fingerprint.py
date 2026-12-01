"""合同实例导入指纹：由类型 + 名称 + 参与方 + 输入决定，用于重导入幂等去重。

包内改动名称/参与方/输入 → 指纹变化 → 视为新合同（旧合同保留）。
本模块刻意不导入 Django：迁移里补算历史数据也要用同一套算法。
"""

import hashlib
import json


def contract_fingerprint(contract_type_key, name, parties, inputs) -> str:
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
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()
