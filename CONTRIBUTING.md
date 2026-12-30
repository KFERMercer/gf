# Contributing to goofish-cli

感谢参与 👋。本文档讲清楚：环境搭建、加命令的流程、写测试和验证的要求、合规红线。

## 环境

```bash
git clone https://github.com/fancyboi999/goofish-cli
cd goofish-cli
uv venv --python 3.11
uv pip install -e ".[dev]"
```

## 验证

```bash
uv run pytest             # 写代码时随手跑，几秒
python3 scripts/check.py  # 提交前跑：和 CI、发布流程完全相同的全部检查
```

单测全绿 **不等于** 功能可用。下面三种情况是硬门槛：

1. **新增 HTTP 命令** — 必须用 `goofish auth login` 后的真实 cookie 跑一次对应 `goofish <cmd>`，并把 ret/data 的要点贴到 PR。
2. **新增 WebSocket 行为** — 必须让 `message watch` 跑起来并实际收到一条远端消息（或 send 到真实 cid），贴出现场日志。
3. **改签名 / 风控相关** — 必须手工跑 `goofish auth status` 验证旧 cookie 仍有效，以及新逻辑不触发 `RGV587_ERROR` / `FAIL_SYS_USER_VALIDATE`。

"我只是小改" 也不能跳过。

## 版本与发布

PyPI 由程序自动维护版本 PR、验证、合并、生成 tag 并发布。触发规则、权限和失败恢复见 [发布流程](docs/releases.md)。新增自动化不能依赖个人 token，也不能跳过 tag、工件哈希或 PyPI 实装验证。

## 加命令：典型流程

1. 在 `src/goofish_cli/commands/<namespace>/<cmd>.py` 写一个函数
2. 函数加 `@command(namespace="...", name="...", description="...", strategy=..., columns=[...], write=True/False)` 装饰器
3. 入参用 `typer.Option / typer.Argument` 声明
4. 返回 `dict` / `list[dict]`，格式由 `--format` 渲染
5. 按下面的「测试」一节补用例
6. 跑一次真实 CLI 验证，贴输出到 PR

新命令自动被 `registry()` 发现，代码**无需**改别的地方。

## 测试

一条用例说明一件用户在乎、出错会造成损失的事，例如金额变了、发错会话、登录态被覆盖。

- 从命令函数或 CLI 入口进，断言发给平台的请求或用户看到的结果。中间的函数怎么拆分不属于测试内容，重构不应该改测试。
- 替身只放在进程边界，都在 `tests/conftest.py`：闲鱼网关（独立验签）、真实的本地 WebSocket 服务、浏览器标签页。不要 mock 自己的函数。
- 修 bug 先写用例，在旧代码上确认它会失败，再修。
- 写完把产品代码改坏一次（删掉判断、换掉单位），用例必须失败；改坏了还通过的用例不留。
- 不等真实时间。单条用例超过 10 秒按失败处理，通常说明产品代码在干等。
- 不写只能证明"代码没变"的用例，例如逐条核对常量、文案或内部函数返回值。

## 合规红线

- 任何情况下都**不要** commit cookie、`_m_h5_tk`、IM accessToken、可复现签名的 JSON fixture
- 新命令不得让工具更容易做：刷单、虚假交易、批量骚扰、规避平台封禁（例如"换设备重登"、"免滑块"）
- 风控能用人工解（`goofish auth reset-guard` + 浏览器滑块）就用，别 PR "自动过滑块"、"自动生成 x5sec" 这类
- 写 demo 请脱敏：itemId 可公开，unb/cid 掩码处理

## 风格

- `ruff check` 零告警
- 函数/类名用英文。用户可见的 description、log、error 用简体中文
- 每个文件开头一行中文说明它在干啥
- 避免无用注释 / 无用 docstring
