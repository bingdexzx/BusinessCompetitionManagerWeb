"""Python 插件运行时：受信加载 + AST 护栏 + 受控 API。

- ``ast_guard``：AST 静态扫描（可配置黑名单），拦截危险调用；
- ``loader``：加载 .py 插件、接口签名校验、注入受控 API（Effect）；
- ``api``：插件可见的最小 API 面（Effect / ctx 约定）。
"""
