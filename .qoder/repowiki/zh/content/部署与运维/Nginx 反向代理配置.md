# Nginx 反向代理配置

<cite>
**本文引用的文件**
- [nginx.conf](file://deploy/nginx/nginx.conf)
- [bcm.conf](file://deploy/nginx/bcm.conf)
- [README.md（Nginx 反向代理说明）](file://deploy/nginx/README.md)
</cite>

## 目录

1. [文档目标与适用场景](#文档目标与适用场景)
2. [项目结构中的 Nginx 配置位置](#项目结构中的-nginx-配置位置)
3. [nginx.conf 整体结构](#nginxconf-整体结构)
4. [bcm.conf 站点配置详解](#bcmconf-站点配置详解)
5. [HTTPS 证书加载与 HTTP→HTTPS 重定向](#https-证书加载与-httphttpss-重定向)
6. [X-Forwarded-Proto 信任链与 TRUST_X_FORWARDED_PROTO](#x-forwarded-proto-信任链与-trust_x_forwarded_proto)
7. [常见错误排查](#常见错误排查)
8. [部署后验证方法](#部署后验证方法)
9. [最佳实践建议](#最佳实践建议)

---

## 文档目标与适用场景

本项目的生产入口采用「前端静态资源 + HTTP API + WebSocket」分离的架构，由 Nginx 统一对外暴露 `:80` 与 `:443`，内部再转发到本机监听的服务进程：

- 站点根路径直接提供前端构建产物；
- `/api/` 前缀请求通过 HTTP 反向代理转发到业务后端；
- `/ws/` 前缀请求升级并转发生命周期连接。

该文档面向需要部署或维护本系统入口网关的工程师，重点说明两个配置文件的作用、关键字段含义、与安全相关的透传头，以及部署后的快速验证手段。

```mermaid
graph TB
    Client["浏览器或客户端"] --> Nginx["Nginx :80 / :443"]
    Nginx --> Static["前端静态资源<br/>BusinessCompetitionManagerWebFrontend/dist"]
    Nginx --> ApiUpstream["HTTP 后端上游<br/>127.0.0.1:8000"]
    Nginx --> WsUpstream["WebSocket 后端上游<br/>127.0.0.1:8001"]
```

该图用于表达部署拓扑，不绑定具体源码实现细节。

## 项目结构中的 Nginx 配置位置

Nginx 相关配置集中在 `deploy/nginx` 目录：

| 文件或目录 | 作用 |
| --- | --- |
| `nginx.conf` | 独立可运行的 Nginx 主配置示例，定义用户、worker、日志、gzip、全局 MIME 与 site 配置文件引入。 |
| `bcm.conf` | 单站点配置，定义 upstream、端口监听、域名、根目录、API 转发、WebSocket 转发和安全头。 |
| `README.md` | 安装步骤、Windows/Linux 部署方式、必须同步修改的环境变量、检查清单与常见问题表。 |

```mermaid
graph LR
    MainConf["nginx.conf"] --> HttpBlock["http {} 块"]
    HttpBlock --> SiteInclude["include conf.d/*.conf"]
    SiteInclude --> SiteConf["bcm.conf"]
    SiteConf --> UpstreamHttp["upstream bcm_http"]
    SiteConf --> UpstreamWs["upstream bcm_ws"]
    SiteConf --> LocationApi["location /api/"]
    SiteConf --> LocationWs["location /ws/"]
    SiteConf --> LocationStatic["root + location /"]
```

**图表来源**
- [nginx.conf:1-51](file://deploy/nginx/nginx.conf#L1-L51)
- [bcm.conf:1-125](file://deploy/nginx/bcm.conf#L1-L125)

### 本节来源

- [nginx.conf:1-51](file://deploy/nginx/nginx.conf#L1-L51)
- [bcm.conf:1-125](file://deploy/nginx/bcm.conf#L1-L125)
- [README.md:1-77](file://deploy/nginx/README.md#L1-L77)

---

## nginx.conf 整体结构

`nginx.conf` 是可直接放在生产机器上使用的示例主配置，适合单机直连部署。它没有硬编码业务域名，而是把站点配置放入外部文件，这样便于不同环境使用相同主配置、不同站点配置。

### 基础运行参数

该主配置声明了运行用户、worker 数量、文件句柄上限、PID 与错误日志路径，并在 `events` 块中设置单 worker 最大连接数及多连接接受模式。

关键项包括：

| 配置项 | 值 | 含义 |
| --- | --- | --- |
| `user` | `www-data` | Linux 下常见的 Nginx 运行用户。 |
| `worker_processes` | `auto` | 按 CPU 核数自动创建 worker。 |
| `worker_rlimit_nofile` | `65535` | 提高单个 worker 可打开文件上限。 |
| `error_log` | `/var/log/nginx/error.log warn` | 将错误日志级别设为 `warn` 以上。 |
| `pid` | `/run/nginx.pid` | 记录 Nginx 主进程 PID。 |
| `worker_connections` | `4096` | 单 worker 最大并发连接数。 |
| `multi_accept` | `on` | 一次性接受多个新连接。 |

### http 块核心行为

`http` 块负责通用请求处理策略，主要包括：

1. 引入 MIME 类型映射，并把默认类型设置为 `application/octet-stream`；
2. 定义带查询串去除的访问日志格式 `bcm_main`；
3. 启用 `sendfile`、`tcp_nopush`、`tcp_nodelay`；
4. 设置 `keepalive_timeout`；
5. 关闭 `server_tokens`，避免泄露 Nginx 版本；
6. 设置全局上传限制 `client_max_body_size`；
7. 配置 gzip 压缩；
8. 通过 `include` 引入 `conf.d/*.conf` 下的站点配置。

**本节来源**
- [nginx.conf:1-51](file://deploy/nginx/nginx.conf#L1-L51)

---

## bcm.conf 站点配置详解

`bcm.conf` 是本系统的生产站点配置文件，位于 `conf.d` 目录时会被主配置自动包含。它同时承担三类职责：**静态资源托管**、**HTTP API 反向代理**、**WebSocket 长连接代理**。

### upstream 定义

站点开头定义了两个上游组：

| 上游名称 | 后端地址 | keepalive | 用途 |
| --- | --- | --- | --- |
| `bcm_http` | `127.0.0.1:8000` | `keepalive 32` | 业务 HTTP API，通常由 waitress 提供。 |
| `bcm_ws` | `127.0.0.1:8001` | 未显式配置 | WebSocket，由 daphne 提供，需支持协议升级。 |

`keepalive 32` 的意义在于让 Nginx 与后端 HTTP 服务复用 TCP 连接，减少新建连接的开销和连接处于 `TIME_WAIT` 的时间。WebSocket 上游保持短连接语义即可，因为 `proxy_set_header Connection $connection_upgrade` 在建立握手后会进入 WebSocket 生命周期。

```mermaid
graph LR
    Proxy["Nginx 代理层"] --> HUp["bcm_http<br/>127.0.0.1:8000"]
    Proxy --> WUp["bcm_ws<br/>127.0.0.1:8001"]
    HUp --> Waitress["waitress"]
    WUp --> Daphne["daphne"]
```

**图表来源**
- [bcm.conf:16-32](file://deploy/nginx/bcm.conf#L16-L32)

### server_name、监听端口与请求上限

`server` 块监听 IPv4 与 IPv6 的 `:80` 端口，并使用 `server_name` 指定域名。同时定义了以下与请求体有关的限制：

| 配置项 | 取值 | 作用 |
| --- | --- | --- |
| `listen 80` | 默认端口 | 对外提供 HTTP。 |
| `listen [::]:80` | IPv6 兼容 | 同一端口同时监听 IPv6。 |
| `server_name` | `bcm.example.com` | 生产部署时必须改为真实域名或服务器 IP。 |
| `client_max_body_size` | `100m` | 防止超大请求体撑爆代理层。 |
| `client_body_timeout` | `120s` | 限制请求体读取超时。 |

其中 `client_max_body_size` 必须与环境变量中 `UPLOAD_MAX_BYTES` 和 `PACKAGE_MAX_BYTES` 保持一致，否则可能出现 Nginx 返回 413，而后端配置却认为可以接收更大内容的矛盾情况。

**本节来源**
- [bcm.conf:33-56](file://deploy/nginx/bcm.conf#L33-L56)

### 安全响应头

当前 `server` 块为所有响应添加三个安全头：

| 响应头 | 取值 | 目的 |
| --- | --- | --- |
| `X-Content-Type-Options` | `nosniff` | 禁止浏览器猜测 MIME 类型。 |
| `X-Frame-Options` | `DENY` | 禁止页面被 iframe 嵌入。 |
| `Referrer-Policy` | `same-origin` | 仅在同源情况下发送 Referer。 |

注意这些 `add_header` 语句都附加了 `always`，表示即使后端返回非成功状态码也会携带。若后续对某个 `location` 再设置新的 `add_header`，需要注意 Nginx 的继承规则可能覆盖父级同名头。

**本节来源**
- [bcm.conf:56-62](file://deploy/nginx/bcm.conf#L56-L62)

### 前端与静态资源 location

站点根目录指向前端构建产物目录，并通过 `index` 指定首页。通用 `location /` 使用 `try_files` 进行 SPA 路由回退，使前端路由刷新不会返回 404。静态资源目录设置了较长的过期时间和不可变缓存头，并关闭其访问日志以减少磁盘写入。

| 路径 | 处理方式 |
| --- | --- |
| `/` | 先尝试URI，再尝试URI加斜杠，最后回退到 `index.html`。 |
| `/assets/` | 设置长期缓存、禁止变缓存并关闭日志。 |

**本节来源**
- [bcm.conf:64-77](file://deploy/nginx/bcm.conf#L64-L77)

### API 转发 location

`location /api/` 是整个系统的数据接口入口，转发至 `bcm_http` 上游。该块设置了多项反向代理行为：

| 配置项 | 取值 | 作用 |
| --- | --- | --- |
| `proxy_pass` | `http://bcm_http` | 把请求发送到上游业务 API。 |
| `proxy_http_version` | `1.1` | 使用较新的 HTTP 协议，以便配合 keepalive 与未来长连接需求。 |
| `Host` | `$host` | 把实际客户端域名传给后端，后端据此判断可信来源。 |
| `X-Real-IP` | `$remote_addr` | 把客户端 IP 传给后端。 |
| `X-Forwarded-For` | `$proxy_add_x_forwarded_for` | 拼接调用链路中的客户端 IP。 |
| `X-Forwarded-Proto` | `$scheme` | 表明当前客户端使用的是 HTTP 还是 HTTPS。 |
| `Connection` | `""` | 清除默认的 keep-alive 连接控制头，避免与上游协商冲突。 |
| `proxy_connect_timeout` | `5s` | 与后端建立连接的最长时间。 |
| `proxy_send_timeout` | `300s` | 向后端发送请求最长时长。 |
| `proxy_read_timeout` | `300s` | 等待后端响应的最长时长。 |
| `proxy_request_buffering` | `off` | 大文件上传时不在 Nginx 临时盘落地，直接流转到后端。 |

**本节来源**
- [bcm.conf:79-96](file://deploy/nginx/bcm.conf#L79-L96)

### WebSocket 转发 location

`/ws/` 是实时推送的关键入口。Nginx 必须完成两件事：

1. 将 WebSocket 握手需要的 `Upgrade` 和 `Connection` 透传给后端；
2. 把普通代理的超时和缓冲行为调整为适合长连接的配置。

| 配置项 | 取值 | 说明 |
| --- | --- | --- |
| `proxy_pass` | `http://bcm_ws` | 转发到 WebSocket 后端。 |
| `proxy_http_version` | `1.1` | WebSocket 依赖 HTTP/1.1。 |
| `Upgrade` | `$http_upgrade` | 保留客户端发起的协议升级请求。 |
| `Connection` | `$connection_upgrade` | 动态决定升级为 keep-alive 或直接关闭。 |
| `Host / X-Real-IP / X-Forwarded-For / X-Forwarded-Proto` | 与 API 一致 | 保证后端获得一致的请求上下文。 |
| `proxy_buffering` | `off` | 关闭代理缓冲，降低实时消息延迟。 |
| `proxy_read_timeout` | `3600s` | 长连接需要更长的空闲容忍时间。 |
| `proxy_send_timeout` | `3600s` | 同上。 |
| `access_log` | `off` | 避免 `/ws/?token=...` 等参数进入日志。 |

其中 `map $http_upgrade $connection_upgrade` 是实现条件性透传的关键：当客户端携带 `Upgrade` 时，Nginx 会发送 `Connection: upgrade`；否则发 `close`，从而兼顾普通请求与 WebSocket 握手两种路径。

```mermaid
sequenceDiagram
    participant Browser as "浏览器"
    participant Nginx as "Nginx"
    participant Map as "upgrade 映射"
    participant WsUpstream as "WebSocket 后端"
    Browser->>Nginx: "GET /ws/... HTTP/1.1<br/>Upgrade: websocket"
    Nginx->>Map: "解析 Upgrade 头"
    Map-->>Nginx: "connection_upgrade = upgrade"
    Nginx->>WsUpstream: "转发 GET /ws/...<br/>带 Upgrade 和 Connection"
    WsUpstream-->>Nginx: "HTTP/1.1 101 Switching Protocols"
    Nginx-->>Browser: "切换为双向 WebSocket"
```

**图表来源**
- [bcm.conf:28-32](file://deploy/nginx/bcm.conf#L28-L32)
- [bcm.conf:98-116](file://deploy/nginx/bcm.conf#L98-L116)

**本节来源**
- [bcm.conf:28-32](file://deploy/nginx/bcm.conf#L28-L32)
- [bcm.conf:98-116](file://deploy/nginx/bcm.conf#L98-L116)

---

## HTTPS 证书加载与 HTTP→HTTPS 重定向

### HTTP→HTTPS 重定向机制

`bcm.conf` 中默认监听 `:80` 的 `server` 块里保留了一段注释形式的 301 跳转，用于将所有 HTTP 请求强制跳转到 HTTPS。部署时应取消该行的注释，并确保域名和路径变量生效。

需要注意的是，一旦启用该跳转，则 HTTPS 版本的 `server` 块也必须存在，否则客户端会在跳转后遇到无法连接的问题。此外，环境变量 `SECURE_SSL_REDIRECT` 应同时开启，使应用层也感知当前请求是否经过安全通道，从而正确设置 Cookie 属性、CSRF 行为和登录态。

| 配置位置 | 说明 |
| --- | --- |
| `bcm.conf` 中 `:80` server | 可选 301 跳转到 `https://$host$request_uri`。 |
| `bcm.conf` 中 HTTPS server（注释模板） | 定义 SSL、证书、TLS 协议、HSTS 与站点转发内容。 |
| `.env` 中 `SECURE_SSL_REDIRECT` | 要求设置为 `true`，让应用层也按 HTTPS 模式运行。 |

### HTTPS 证书加载方式

`bcm.conf` 提供了 HTTPS server 块模板，包含：

| 配置项 | 推荐值 | 含义 |
| --- | --- | --- |
| `ssl_certificate` | Let’s Encrypt `fullchain.pem` | 服务器证书链。 |
| `ssl_certificate_key` | Let’s Encrypt `privkey.pem` | 对应私钥。 |
| `ssl_protocols` | `TLSv1.2 TLSv1.3` | 禁用过时的 TLS 版本。 |
| `ssl_session_cache` | `shared:SSL:10m` | 会话缓存减小握手开销。 |
| `http2` | `on` | 启用 HTTP/2。 |
| `Strict-Transport-Security` | `max-age=31536000` | 强制客户端后续走 HTTPS。 |

证书通常由 `certbot --nginx -d bcm.example.com` 自动签发与维护，证书路径应与系统中 certbot 的实际输出路径一致。部署 README 也明确指出：**纯 IP 部署不应启用 HTTPS 段**，因为缺少合法证书时会无法建立安全连接。

```mermaid
flowchart TD
    Start["客户端请求 :80"] --> CheckRedirect{"是否启用 HTTPS 重定向"}
    CheckRedirect -->|否| ServeHttp["继续由 :80 server 处理"]
    CheckRedirect -->|是| Redirect["返回 301 跳转 https://"]
    Redirect --> Connect443["客户端连接 :443"]
    Connect443 --> LoadCert{"证书是否存在"}
    LoadCert -->|不存在| HandshakeError["TLS 握手失败"]
    LoadCert -->|已存在| UseSsl["加载证书并完成 TLS 握手"]
    UseSsl --> StaticOrProxy["按 location 分发静态文件或后端"]
```

**图表来源**
- [bcm.conf:33-40](file://deploy/nginx/bcm.conf#L33-L40)
- [bcm.conf:118-125](file://deploy/nginx/bcm.conf#L118-L125)

**本节来源**
- [bcm.conf:33-40](file://deploy/nginx/bcm.conf#L33-L40)
- [bcm.conf:118-125](file://deploy/nginx/bcm.conf#L118-L125)
- [README.md:1-77](file://deploy/nginx/README.md#L1-L77)

---

## X-Forwarded-Proto 信任链与 TRUST_X_FORWARDED_PROTO

Nginx 作为反向代理时，业务后端看到的远端 IP 和协议信息会发生改变。为了保证后端能正确处理 CSRF、Cookie、URL 生成和跨域校验，必须在代理层传递这些信息，并在应用层明确信任该代理。

### Nginx 层的透传

当前配置已在 API 和 WebSocket 两个 upstream 转发块中设置：

- `Host` 透传原始域名；
- `X-Real-IP` 透传客户端 IP；
- `X-Forwarded-For` 透传完整客户端 IP 链；
- `X-Forwarded-Proto` 透传当前协议。

若中间还存在 CDN、负载均衡或另一个反向代理，应保持 `X-Forwarded-*` 不被非法伪造，只在受信任的代理链上逐跳追加。

### 应用层的信任开关

`.env` 中必须将 `TRUST_X_FORWARDED_PROTO` 设置为 `true`，让业务框架信任 Nginx 提供的协议信息。如果未启用该信任选项，Django 或相关中间件可能忽略 `X-Forwarded-Proto`，导致：

| 现象 | 根本原因 | 修复思路 |
| --- | --- | --- |
| 登录后立刻掉线 | 应用层仍认为当前是 HTTP，未设置 secure Cookie | 启用 `TRUST_X_FORWARDED_PROTO`，并确认后端已收到正确 proto。 |
| CSRF 校验失败 | 表单提交来源与实际协议不一致 | 同时配置 `CSRF_TRUSTED_ORIGINS`，让 HTTPS 可信。 |
| 生成的链接为 http | URL 生成基于错误的 scheme | 让 Nginx 透传 `X-Forwarded-Proto` 并信任它。 |
| HTTPS 下 Cookie 丢失 | Cookie 被标记为 `Secure` 但应用误判为 HTTP | 保证上游始终传 `X-Forwarded-Proto: https`。 |

| 配置层 | 键名 | 推荐值 | 说明 |
| --- | --- | --- | --- |
| Nginx | `X-Forwarded-Proto` | `$scheme` | 把当前实际协议传给后端。 |
| 应用 | `TRUST_X_FORWARDED_PROTO` | `true` | 允许信任 Nginx 传入的协议信息。 |
| 应用 | `ALLOWED_HOSTS` | `bcm.example.com` | 限制请求可接受的 Host。 |
| 应用 | `CORS_ALLOWED_ORIGINS` | `https://bcm.example.com` | 前后端跨域时需包含 HTTPS 来源。 |
| 应用 | `CSRF_TRUSTED_ORIGINS` | `https://bcm.example.com` | HTTPS 表单提交与令牌校验所需。 |
| 应用 | `SECURE_SSL_REDIRECT` | `true` | 强制 HTTP 请求进入应用层后再做二次跳转。 |
| 应用 | `SECURE_HSTS_SECONDS` | `31536000` | 与 Nginx HSTS 配合，延长安全提示。 |

**本节来源**
- [bcm.conf:79-96](file://deploy/nginx/bcm.conf#L79-L96)
- [bcm.conf:98-116](file://deploy/nginx/bcm.conf#L98-L116)
- [README.md:36-48](file://deploy/nginx/README.md#L36-L48)

---

## 常见错误排查

### 404 错误

前端 SPA 刷新返回 404 通常不是后端问题，而是 Nginx 找不到对应物理路径。`location /` 中必须保留 `try_files $uri $uri/ /index.html`，否则浏览器直接访问深层路由时，Nginx 会以为这是真实文件而不执行前端路由。

排查顺序：

1. 检查 `root` 是否指向实际构建产物目录；
2. 确认前端已构建；
3. 检查 `location /` 是否覆盖了默认行为；
4. 检查 Nginx 访问日志中返回的具体 URI。

**本节来源**
- [bcm.conf:64-72](file://deploy/nginx/bcm.conf#L64-L72)
- [README.md:52-55](file://deploy/nginx/README.md#L52-L55)

### 502 或后端不可达

出现 `502 Bad Gateway` 时，最常见的原因是上游服务未启动或监听了错误接口。本项目要求后端只监听本机：

- API 后端监听 `127.0.0.1:8000`；
- WebSocket 后端监听 `127.0.0.1:8001`。

请确认：

1. 业务服务进程正在运行；
2. 监听地址是 `127.0.0.1`，而不是 `0.0.0.0`；
3. `upstream bcm_http` 与 `bcm_ws` 的端口与后端一致；
4. Nginx 的 worker 有足够权限读写日志和 pid 文件；
5. SELinux 或其他安全策略没有阻止出站连接。

**本节来源**
- [bcm.conf:16-32](file://deploy/nginx/bcm.conf#L16-L32)
- [README.md:15-21](file://deploy/nginx/README.md#L15-L21)

### WebSocket 握手失败

WebSocket 失败的典型表现是客户端报告 `400`、`426` 或连接立即断开。这往往由以下原因造成：

| 现象 | 可能原因 | 解决方案 |
| --- | --- | --- |
| 426 Upgrade Required | 请求未携带 `Upgrade` 头，或后端拒绝升级 | 确保 `Location /ws/` 透传 `Upgrade` 和 `Connection`。 |
| 连接立即断开 | 使用了 HTTP/1.0 或不支持的 keepalive 协商 | 设置 `proxy_http_version 1.1`。 |
| 心跳超时断开 | 使用 API 前端的超时配置处理 WebSocket | 单独使用 `/ws/` upstream，并放宽 read/send timeout。 |
| token 出现在日志 | 查询串未过滤 | 保留 `access_log off` 并与 `log_format` 一起去掉 query。 |
| 被误代理到 API 端口 | `/ws/` 指向了 `bcm_http` | 修正为 `bcm_ws`。 |

调试时可先使用 WebSocket 客户端工具观察握手响应是否返回 `101 Switching Protocols`，再对照 Nginx 错误日志查看具体失败阶段。

**本节来源**
- [bcm.conf:28-32](file://deploy/nginx/bcm.conf#L28-L32)
- [bcm.conf:98-116](file://deploy/nginx/bcm.conf#L98-L116)
- [README.md:63-70](file://deploy/nginx/README.md#L63-L70)

### 跨域请求被浏览器拒绝

如果前端与后端并非同域，浏览器会在开发环境中发起预检请求，而跨域白名单必须与部署域名严格匹配：

| 环境变量 | 推荐值 | 说明 |
| --- | --- | --- |
| `ALLOWED_HOSTS` | `bcm.example.com` | Django 允许的 Host。 |
| `CORS_ALLOWED_ORIGINS` | `https://bcm.example.com` | 必须带 HTTPS 前缀。 |
| `CSRF_TRUSTED_ORIGINS` | `https://bcm.example.com` | HTTPS 下表单提交与令牌校验。 |
| `SECURE_SSL_REDIRECT` | `true` | 强制 HTTPS。 |
| `SECURE_HSTS_SECONDS` | `31536000` | 浏览器短期记住只走 HTTPS。 |

浏览器控制台出现 `Access-Control-Allow-Origin` 报错时，优先核对前端请求的真实 Origin、Nginx 是否把请求送到正确上游，以及后端 CORS 白名单是否写了 HTTP 而非 HTTPS。

**本节来源**
- [README.md:36-48](file://deploy/nginx/README.md#L36-L48)

### GZIP 压缩导致二进制响应异常

`nginx.conf` 启用了 gzip，但只针对文本类内容：

| gzip 配置 | 值 | 作用 |
| --- | --- | --- |
| `gzip` | `on` | 启用压缩。 |
| `gzip_vary` | `on` | 添加 `Vary: Accept-Encoding`，让缓存器按是否支持压缩区分缓存。 |
| `gzip_min_length` | `1024` | 小于 1KB 的请求体不参与压缩。 |
| `gzip_comp_level` | `6` | 平衡 CPU 与带宽。 |
| `gzip_types` | `text/plain text/css ... application/json application/javascript image/svg+xml` | 明确列出可压缩类型。 |

Gzip 只适合文本内容，不应压缩图片、视频、压缩包或二进制下载文件。若某接口原本返回未压缩内容，却被 Nginx 错误地当作可压缩类型处理，浏览器解压缩后就会出现乱码或解析失败。此时应当：

1. 从 `gzip_types` 中移除对应 MIME 类型；
2. 让后端通过 `Content-Encoding` 声明是否已压缩；
3. 用 `curl -I` 或开发者工具确认响应头中没有意外的 `Content-Encoding: gzip`。

**本节来源**
- [nginx.conf:38-50](file://deploy/nginx/nginx.conf#L38-L50)

### 上传 413 或超时

上传超过阈值时被拦截，通常是 Nginx 与应用层限制不一致：

| 层级 | 相关配置 | 建议 |
| --- | --- | --- |
| Nginx | `client_max_body_size 100m` | 与后端上传上限对齐。 |
| Nginx | `client_body_timeout 120s` | 给大文件上传留出读取时间。 |
| Nginx | `proxy_send_timeout 300s` | API 请求写耗时较长。 |
| Nginx | `proxy_read_timeout 300s` | API 响应耗时较长。 |
| Nginx | `proxy_request_buffering off` | 上传不落本地临时目录。 |

**本节来源**
- [bcm.conf:56-62](file://deploy/nginx/bcm.conf#L56-L62)
- [bcm.conf:79-96](file://deploy/nginx/bcm.conf#L79-L96)

### 日志中出现 token 泄露风险

`/ws/` 路径常以查询串携带身份令牌。当前配置已通过两种方式降低风险：

1. Nginx 的 `log_format` 不包含查询串；
2. `location /ws/` 中将 `access_log` 设置为 `off`。

排查时应确认两条措施都仍在生效，尤其避免人为在 `/ws/` 下重新开启默认访问日志。

**本节来源**
- [nginx.conf:24-30](file://deploy/nginx/nginx.conf#L24-L30)
- [bcm.conf:115-116](file://deploy/nginx/bcm.conf#L115-L116)
- [README.md:49-55](file://deploy/nginx/README.md#L49-L55)

---

## 部署后验证方法

部署完成后，可以用命令行快速验证 Nginx 是否正常接管请求、是否正确转发 API、以及 gzip 是否生效。

### 验证语法与重载流程

在生产机执行以下基本动作：

1. 执行配置语法检测；
2. 平滑重载 Nginx；
3. 检查错误日志；
4. 依次验证首页、API、WebSocket、跨域和 HTTPS。

**本节来源**
- [README.md:22-35](file://deploy/nginx/README.md#L22-L35)

### 用 curl 检查响应头与 gzip

可用以下思路验证主要响应头：

| 命令用途 | 请求方向 | 期望结果 |
| --- | --- | --- |
| 检查 HTTP 是否返回正确头部 | 请求站点根路径 | 状态码 200，存在安全头。 |
| 检查 API 是否可达 | 请求 `/api/health` | 后端返回 200 且业务正常。 |
| 检查 gzip 压缩 | 请求文本资源或 API | 响应头中出现 `Content-Encoding: gzip`。 |
| 检查 HSTS | 请求 HTTPS | 存在 `Strict-Transport-Security`。 |
| 检查服务器版本 | 请求任意路径 | `Server` 头不再显示详细版本号。 |

`curl -I` 主要显示响应头，因此适合判断：

- `Content-Type` 是否符合预期；
- `Content-Encoding` 是否被正确压缩；
- `Cache-Control` 是否对静态资源设置了长期缓存；
- `Vary` 是否在压缩响应中包含 `Accept-Encoding`；
- `X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy` 是否出现。

若希望进一步确认压缩效果，可以使用请求头方式对比带 `Accept-Encoding` 与不带该请求头的响应大小，并结合响应头中的 `Content-Encoding` 判断是否真正发生了 gzip。

**本节来源**
- [nginx.conf:38-50](file://deploy/nginx/nginx.conf#L38-L50)
- [bcm.conf:56-62](file://deploy/nginx/bcm.conf#L56-L62)
- [bcm.conf:72-77](file://deploy/nginx/bcm.conf#L72-L77)
- [bcm.conf:120-123](file://deploy/nginx/bcm.conf#L120-L123)
- [README.md:49-70](file://deploy/nginx/README.md#L49-L70)

---

## 最佳实践建议

### 运维层面

1. **不要公网暴露 8000 或 8001**，只暴露 Nginx 的 `:80` 和 `:443`。
2. **始终保持 `nginx -t` 先行**，确认语法无误后再 reload。
3. **将站点配置与主配置分离**，使 `nginx.conf` 在不同系统间保持一致，只调整 `conf.d/bcm.conf`。
4. **WS 路径的访问日志保持关闭**，避免 token 落入磁盘日志。
5. **Nginx 与后端上传上限保持一致**，避免出现部分拦截、部分透传的矛盾行为。
6. **HTTPS 部署时确保证书存在且私钥可被 Nginx 读取**。

### 安全层面

1. 使用 `TLSv1.2` 与 `TLSv1.3`，避免启用旧协议。
2. 通过 `ssl_session_cache` 提升握手性能，但不要过度增大共享内存。
3. 开启 HSTS，并将最大存活时间与应用侧 `SECURE_HSTS_SECONDS` 保持一致。
4. 关闭 `server_tokens`，隐藏服务器版本。
5. 同时配置 `X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy`。
6. 应用层设置 `SESSION_COOKIE_SECURE` 等安全 Cookie 时，必须先完成 HTTPS 部署。

### 可靠性和性能层面

1. API upstream 保留 `keepalive`，可减少 TIME_WAIT。
2. API 请求适当放宽 `proxy_read_timeout` 和 `proxy_send_timeout`。
3. `/ws/` 使用独立 upstream、独立超时和关闭 buffering。
4. gzip 只针对文本资源，谨慎修改 `gzip_types`。
5. 大型二进制下载不经过文本压缩逻辑。

### 监控与排障优先级

遇到问题时，建议按如下顺序定位：

1. Nginx 语法是否正确；
2. 上游进程是否启动；
3. 端口是否被防火墙或容器网络阻断；
4. API 响应头和状态码；
5. WebSocket 握手是否返回 101；
6. 应用层日志中的 IP、Origin、Scheme、Cookie、CSRF 信息；
7. gzip、缓存、跨域三者的组合影响。