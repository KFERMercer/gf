# 独立桌面沙箱

沙箱把整个 gf CLI 放进本机 Docker 容器。有窗口的 Chromium 跑在虚拟桌面里。

搜索、详情、扫码登录和登录态刷新都不会在宿主机弹出浏览器窗口，也不接管已有标签页。

Docker 不可用或沙箱已停止时，命令直接失败，不会回退到本机浏览器。

## 要求

- Python 3.11 及以上。
- 运行中的本机 Docker Desktop 或 Docker Engine。
- 首次构建镜像时的网络连接。首次构建会下载 Playwright 的 Ubuntu 镜像和桌面依赖。

容器默认上限是 3 CPU、3 GB 内存，另有 1 GB 共享内存。Chromium 能不能跑通仍取决于平台响应，沙箱不保证通过登录或风控验证。

## 安装

```sh
pip install --upgrade gf-cli
```

`gf` 和 `docker` 必须在执行命令的终端 PATH 里。找不到 `gf` 时，先跑 `command -v gf` 确认可执行文件路径。

## 启动和登录

```sh
gf sandbox start
# http://127.0.0.1:16080/vnc.html?autoconnect=1&resize=scale

gf sandbox login
```

手动打开上面的观察链接。用手机闲鱼 App 扫码，并在手机上确认。

登录命令默认等 600 秒，可以用 `--timeout` 调整。扫码数据保存后会调账号接口确认登录有效。日志不输出 cookie、账号 ID 或昵称。

二维码过期时，在虚拟桌面里刷新，或重新执行登录命令。

命令不会自动打开宿主机浏览器，只有用户主动打开观察链接才会显示虚拟桌面。观察端口只绑定 `127.0.0.1`，VNC 端口没有映射到宿主机。不要把观察端口转发到公网或不可信网络。

## 执行 CLI

```sh
gf sandbox run auth status --format json
gf sandbox run search items '机械键盘' --limit 3 --format json
gf sandbox run item view <商品 ID> --format json
gf sandbox status
gf sandbox stop
```

`sandbox run` 保留参数和业务命令的退出码。命令跑在容器内，文件路径也指容器路径，宿主机文件不会自动挂载。

要上传本机图片，先把它拷进容器，再把容器内路径传给命令：

```sh
docker cp /本机图片 goofish-sandbox:/tmp/图片
```

发布、消息发送这类写操作仍走原来的风控、限流和结果校验，不因沙箱模式改变。

直接运行 `gf <业务命令>` 仍是本机模式，不经沙箱。

## 平台验证

沙箱里的 `item view` 和 `item get` 都读商品页自己发出的详情响应，并核对请求和返回的商品 ID。页面加载完之后不会补发详情 API 请求。

`item get` 保持原有 JSON 结构。本机模式的直签路径不变。

平台要求验证时，命令以风控退出码 `76` 结束，并保留当前页面。这时运行：

```sh
gf sandbox browse --item-id <商品 ID> --timeout 900
```

打开观察链接，亲自完成平台验证。这个命令在同一个页面等待目标商品的真实成功响应。商品已经显示时，手动刷新一次。成功后重新执行查询。

它不会自动解滑块，不会反复重试，也不会切换到宿主机浏览器。

停止容器会结束浏览器进程。磁盘登录态可以恢复，但平台可能在重启、会话过期或后续访问时重新要求人工验证。保持登录不等于保证免验证。

宿主机 CLI 和镜像应使用同一版本。更新安装后重建镜像。

## 登录态与升级

### 状态卷

登录态、设备标识、限流和熔断状态都放在专属卷 `goofish-sandbox-state` 里，容器内挂载点是 `/gf-state`。

容器把 `XDG_CONFIG_HOME`、`XDG_STATE_HOME` 和 `XDG_CACHE_HOME` 指向这个卷，宿主机目录不参与。它也不会读取或导入日常浏览器的 cookie。

CLI cookie 和额外会话快照继续用现有加密格式，浏览器 profile 由 Chromium 管理。容器 hostname 和用户是固定的，停机、重启和重建之后才能解密。

这个卷含敏感登录信息，按本机凭证保护。加密机制不提供对 Docker 管理员的访问隔离。

### 浏览器复用

沙箱启动时跑一个常驻 Chromium，浏览器命令串行复用它，用同一个页面。命令结束只断开控制连接，页面、sessionStorage 和人工验证后的上下文继续保留。

另一个浏览器任务正在运行或等待人工验证时，新任务直接提示忙碌，不会打开第二个窗口。纯 HTTP 查询不占浏览器锁。

### 登录态文件

浏览器 profile 在状态卷缓存目录下的 `desktop-profile/`。完整 cookie 属性另存为加密的 `desktop-session.enc`，用来恢复重启时浏览器丢弃的会话 cookie。

CLI 从同一个文件读 cookie 记录和版本摘要。退出时加锁检查版本，再原子回写，旧的浏览器任务不会覆盖期间发生的新登录。显式注入的 cookie 不自动回写 CLI 登录文件。账号不一致时直接报错，要求在沙箱内重新登录。

### 停止和升级

`stop` 终止容器内的浏览器，保留登录态。再次 `start` 用同一个容器和卷。升级 CLI 后执行：

```sh
gf sandbox stop
gf sandbox start --rebuild
```

镜像从当前安装的 CLI 代码构建，不会退回 PyPI 上的其他版本。`--rebuild` 只替换已停止、且由 gf 创建的容器，保留状态卷。

旧版本把文件直接放在卷根。现在的布局是 `/gf-state` 下的 `config`、`state`、`cache` 三个目录。旧文件不再读取，沙箱内需要重新登录一次。

首次启动可以用 `--port 16081` 选观察端口。已有容器继续用原端口。换端口要先停止，再 `start --rebuild --port 16081`。

排查桌面启动问题：

```sh
docker logs goofish-sandbox
docker exec goofish-sandbox cat /tmp/xvfb.log /tmp/browser.log /tmp/novnc.log
```

沙箱用 Docker init 回收浏览器子进程。停止后宿主机没有沙箱浏览器窗口，也没有鼠标键盘操作。

## 常见情况

| 现象 | 处理 |
|---|---|
| `sandbox` 命令不存在 | 升级 `gf-cli`；确认客户端调用的是同一个可执行文件 |
| Docker 不可用或沙箱未运行 | 启动 Docker，在终端执行 `gf sandbox start`；不会回退到本机浏览器 |
| 账号与 CLI 登录态不同 | 在沙箱内执行 `gf sandbox login` 重新登录；不会混用账号 |
| 浏览器任务忙碌 | 完成正在运行的任务或人工验证，再发起下一次浏览器任务 |
| 详情返回风控错误 | 在终端执行 `gf sandbox browse --item-id <商品 ID>`，亲自完成平台验证后重试 |
