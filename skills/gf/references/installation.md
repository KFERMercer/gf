# 安装、升级与卸载

安装的完整步骤见 [Agent 安装指南](https://github.com/KFERMercer/gf/blob/main/docs/agent_install.md)。动手前先读这份远程文档，确认安装方式有没有变化。有变化时按远程文档操作。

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

按 skill、CLI、数据目录的顺序删。数据目录里有登录态，删之后告知用户下次使用要重新登录。

### skill

安装器有卸载命令就用它。没有就删除技能目录下的 `gf` 目录：

```bash
rm -rf <技能目录>/gf
```

常见位置是 `~/.agents/skills/gf`。删完确认 harness 不再列出 `gf`。

### CLI

- uv：`uv tool uninstall gfsk`
- pipx：`pipx uninstall gfsk`
- pip：`python3 -m pip uninstall gfsk`（Windows 用 `python`）

确认 `gf` 命令已不存在：Linux 和 macOS 看 `command -v gf`，Windows 看 `Get-Command gf`。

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

确认路径后删除目录：

```bash
rm -rf <配置目录> <状态目录> <缓存目录>
```
