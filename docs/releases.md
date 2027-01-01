# 发布

PyPI 发布全自动。业务 PR 合入 main 后，release-please 按 Conventional Commits 判断下一个版本，维护发布 PR。

程序只合并同时满足三个条件的发布 PR：由机器人生成，通过全部检查，且只改版本元数据。合并后生成 tag 和 GitHub Release，再自动启动 PyPI 发布。

不需要人工改版本号、推 tag 或上传 Python 包。

`fix:` 通常递增 patch，`feat:` 通常递增 minor。0.x 的破坏性变更递增 minor。仓库的 Python 版本和锁文件由同一个发布 PR 同步。

## 检查在哪里跑

全部检查写在 `scripts/check.py`，本地、PR 和发布共用，workflow 里不另写一份。

- 合并前：`ci.yml` 检查 PR。
- 合并后：`release.yml` 检查 main 或发布候选，`ci.yml` 不再对 main 重复跑一遍。
- 打 tag 后：`publish.yml` 检查要上传的产物。

## 流程与权限

- `.github/workflows/release.yml` 用仓库自己的 `GITHUB_TOKEN` 创建和合并发布 PR，不保存个人访问 token。
- 仓库的 Settings → Actions → General 必须允许 GitHub Actions 创建 PR。程序不绕过 branch protection，也不绕过人工审核规则。以后收紧 main 的规则，自动合并受同样的限制。
- 发布 PR 按完整 SHA 验证。非机器人、来自外部仓库、非 main 基线、或改动超出非版本文件范围的 PR，都不进入自动合并。版本 JSON 和 TOML 里除版本号之外的内容也不得改变。检查之后如果候选或 main 有更新，合并会中止，下一次执行重新生成并验证。
- `GITHUB_TOKEN` 创建的 PR 触发普通 PR workflow 时[需要人工批准](https://docs.github.com/en/actions/concepts/security/github_token)。版本 PR 已在发布流程内用同一套检查验证过完整候选，所以它的分支提交带 [`[skip ci]`](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/skip-workflow-runs)，避免产生重复的待批准运行。普通 PR 不受影响。合并脚本校验发布标题，显式移除这个标记，用固定正文生成 squash 提交，防止标记进入 main 或版本 tag。候选验证和发布 tag 的完整 CI 仍然必须通过，不使用个人 token，也不降低批准策略。
- 工作流固定使用 Ubuntu 24.04，避免 `ubuntu-latest` 自动迁移改变构建环境。actions 固定到核对过的完整提交 SHA。Python 3.11 由 uv 提供。
- `GITHUB_TOKEN` 创建的 tag 不会触发另一个 push workflow，所以程序显式 dispatch `publish.yml` 到版本 tag，不依赖 tag 事件级联。发布始终由 `publish.yml` 执行，保留既有 PyPI Trusted Publisher 的 workflow 身份。

## 上传与回读

`publish.yml` 只接受与元数据一致的稳定版本 tag，并要求该提交属于 main 历史。

tag 必须通过 `scripts/check.py` 才能上传：构建、在构建出的 wheel 上跑 Python 3.11 测试、lint、敏感标识扫描和版本契约检查。上传的就是测试过的那份 wheel。手工推 tag 和手工运行 publisher 受同样的检查约束，不能从 main 分支直接运行 publisher 上传。

上传前用 PyPI 官方 Simple JSON 安装索引，对照已存在文件的 SHA256，不一致就拒绝。项目首次发布时安装索引还没有该名字，404 视为尚无已发布文件。上传使用专用的 pypi environment 和 OIDC，没有长期 PyPI API token。只有上传 job 有 `id-token:write`，安装验证 job 没有这个权限。

上传后从 PyPI 安装精确版本，验证 CLI 版本，并对照发布工件哈希。安装索引还没可见时最多有限重试 10 次。新版本 JSON 路由返回的 404 不当作安装索引可见。失败明确保留失败状态，不能把上传成功当成安装验证成功。

## 恢复

自动发布流程按仓库串行，publisher 按 tag 串行。发布准备、合并、生成 tag、上传、安装验证是独立阶段。看两个 workflow 的实际结论，不用 GitHub Release 或 tag 的存在代替 PyPI 成功。

同一次发布运行可以重跑失败的 job。已上传的文件只有在哈希和检查过的产物一致时才跳过，缺失文件继续上传。产物冲突不能用删 tag、覆盖文件或再 bump 一次版本来掩盖。

如果 tag 和 release 已生成而发布没启动，执行：

```bash
gh workflow run publish.yml --ref v<版本>
```

重新执行 `release.yml` 会继续处理已合并且待生成 tag 的发布 PR，不需要重新提交业务代码。

只想暂停自动版本发布时，禁用 Automatic PyPI release 工作流。手动 publisher 通道仍然存在。
