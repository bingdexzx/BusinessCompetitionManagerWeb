"""bcm_plugin_sdk 命令行入口：check（静态校验）/ run（本地试跑合同插件）。"""

from __future__ import annotations

import sys

from .runner import main as _run_main
from .validate import main as _validate_main


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == 'run':
        return _run_main(args[1:])
    return _validate_main(args)


if __name__ == '__main__':
    raise SystemExit(main())
