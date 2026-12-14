"""账号密码强度校验（统一走 Django AUTH_PASSWORD_VALIDATORS）。"""

from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError

PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


def new_password_error(password, user=None) -> str | None:
    """校验新密码；返回中文错误信息，通过返回 None。"""
    if not isinstance(password, str) or not password:
        return '密码必填'
    if len(password) < PASSWORD_MIN_LENGTH or len(password) > PASSWORD_MAX_LENGTH:
        return f'密码长度需为 {PASSWORD_MIN_LENGTH}-{PASSWORD_MAX_LENGTH} 位'
    try:
        password_validation.validate_password(password, user=user)
    except ValidationError as exc:
        return '；'.join(str(message) for message in exc.messages)
    return None
