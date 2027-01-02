# 安装、升级与卸载

安装的完整步骤见 [Agent 安装指南](https://github.com/KFERMercer/gf/blob/main/docs/agent-install.md)。动手前先读这份远程文档，确认安装方式有没有变化。有变化时按远程文档操作。

## 安装

按 Agent 安装指南中的步骤装 CLI 和 skill。

## 升级

### CLI

先 `gf version` 看版本，再用当初装 gf 的安装器升级：

- uv：`uv tool upgrade gfsk`
- pipx：`pipx upgrade gfsk`
- pip：`python3 -m pip install --user --upgrade gfsk`

升级后重跑 `gf version` 确认。

### skill

按远程指南的 skill 安装步骤，用 `gf version` 报出的版本覆盖安装到 `<技能目录>/gf`。skill 和 CLI 保持同一版本。

## 卸载

按 skill、CLI、数据目录的顺序删。数据目录里有登录态，删之后告知用户下次使用要重新登录。可选清理 uv 缓存和探测产生的临时文件。

### skill

安装器有卸载命令就用它，没有就删技能目录：

```bash
rm -rf <技能目录>/gf
```

按安装时确定的技能目录删除。删完确认 harness 不再列出 `gf`。

### CLI

- uv：`uv tool uninstall gfsk`
- pipx：`pipx uninstall gfsk`
- pip：`python3 -m pip uninstall gfsk`（Windows 用 `python`）

确认 `gf` 命令已不存在：Linux 和 macOS 看 `command -v gf`，Windows 看 `Get-Command gf`。

### 缓存（可选）

uv 安装会在 `~/.cache/uv` 留下解包的 wheel 和 gfsk 工具环境。要彻底清理时跑：

```bash
uv cache clean gfsk
```

只清 gfsk 相关条目，不动其他包。不清理也不影响使用。

### 数据目录

数据目录由 `core/paths.py` 的 platformdirs 调用决定：

| 目录 | 内容 |
|---|---|
| 配置目录 | `cookies.json`、`device.json`、`external-session.enc` 和 `.lock` 文件（删掉后登录态丢失） |
| 状态目录 | `limiter.json`、`circuit.json`、`im_token.json` 和 `.lock` 文件 |
| 缓存目录 | `profiles/` |

快速确定三个目录（和 `core/paths.py` 同一组调用）：

```bash
uvx --with platformdirs python -c "from platformdirs import user_config_dir, user_state_dir, user_cache_dir; print(user_config_dir('gf', appauthor=False)); print(user_state_dir('gf', appauthor=False)); print(user_cache_dir('gf', appauthor=False))"
```

没有 uv 时按系统默认路径找：

- Linux：配置 `${XDG_CONFIG_HOME:-$HOME/.config}/gf`，状态 `${XDG_STATE_HOME:-$HOME/.local/state}/gf`，缓存 `${XDG_CACHE_HOME:-$HOME/.cache}/gf`。
- macOS：配置和状态都在 `~/Library/Application Support/gf`，缓存在 `~/Library/Caches/gf`。
- Windows：配置和状态都在 `%LOCALAPPDATA%\gf`，缓存在 `%LOCALAPPDATA%\gf\Cache`。

检查 [环境变量速查表](env-vars.md) 里“文件路径”一节的变量是否设置。有设置就提醒用户清理对应的环境变量。除非用户明确要求，不要代用户修改环境变量，也不要读取、写入或删除变量指向的文件。

确认路径后删除目录。先 `ls` 看一眼，确认路径存在且属于 gf：

```bash
rm -rf <配置目录> <状态目录> <缓存目录>
```

### 临时文件和探测进程

安装探测产生的临时文件放在 `/tmp`。卸载时删掉自己创建的那些，`/tmp` 下先存在的同名目录不一定是本次留下的，先确认归属再删。

探测时如果自己开过浏览器或 Xvfb，按记录的 PID 结束进程再删文件。不要用 `pkill -f` 匹配命令行，它会匹配到执行命令的 shell 自己。

### 卸载完成后

gf 卸载完后，问用户是否要一并卸载本次为 gf 安装的工具（如有）：

- Xvfb 虚拟显示
- scrot 或其他截图工具
- Playwright 安装的 Chromium
- Playwright

这些工具可能被其他软件共用，不是 gf 独占。用户同意前不要卸载。卸载命令按当初的安装方式：Playwright 本身用当初的安装器卸载，它安装的 Chromium 可以跑 `playwright uninstall`。
