# issue-radar

> 找到你真的改得动的开源 issue —— 按「仓库是否友好 + 任务是否做得完」排序，而不是只按标签筛。

[![CI](https://github.com/wozhongguoai/issue-radar/actions/workflows/ci.yml/badge.svg)](https://github.com/wozhongguoai/issue-radar/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

## 为什么做这个

「想参与开源但不知道从哪下手」的常见建议是去 GitHub 搜 `label:"good first issue"`。
2026-12 实测：这个查询有 **7 万+** 个 open issue，而按「最近更新」排序时，第一页几乎全是
**只有个位数甚至 0 star、没有用户的小仓库**。照着标签找活，你会把时间花在没人看的 PR 上。

所以 issue-radar 反过来做：

1. **先找活着的、友好的仓库**（`good-first-issues:>1` 是仓库搜索限定符，能直接筛出"已经准备了新手任务"的项目）；
2. **再从这些仓库里取未被认领的新手 issue**；
3. 对每个仓库给出**可解释的分数**（响应速度、活跃度、影响力、队列健康度）；
4. 对每个 issue 估算**做完要几小时**，并按你的时间预算打分；
5. `plan` 命令把一条 issue 变成**一步步能照着敲的命令清单**（含一段可以直接发的认领评论）。

所有分数都会连同**理由**一起打印出来。看不懂的排名就是骗人的排名。

## 安装

零运行时依赖，只需 Python 3.10+：

```bash
git clone https://github.com/wozhongguoai/issue-radar.git
cd issue-radar
python -m pip install -e .
```

不装也能用：

```bash
PYTHONPATH=src python -m issue_radar --help
# Windows PowerShell
$env:PYTHONPATH = "src"; py -m issue_radar --help
```

## 用法

### 1. 找活

```bash
issue-radar find --lang python --hours 3 --limit 5
```

真实输出（2026-12-15 运行，节选，完整见 [`examples/sample-report.md`](examples/sample-report.md)）：

| # | Repository | Issue | Est. | Repo | Fit | Total |
|---|------------|-------|------|------|-----|-------|
| 1 | [cobbler/cobbler](https://github.com/cobbler/cobbler) | [Added newer versions of operating systems…](https://github.com/cobbler/cobbler/issues/2899) | 1.4h | 68.8 | 80 | **73.8** |
| 3 | [frappe/erpnext](https://github.com/frappe/erpnext) | [Payment Register](https://github.com/frappe/erpnext/issues/47847) | 1.4h | 69.5 | 76 | **72.4** |

常用参数：

| 参数 | 作用 |
|------|------|
| `-l, --lang` | 语言，如 `python` / `rust` / `go` |
| `-t, --topic` | 仓库主题，如 `cli`、`testing` |
| `-H, --hours` | 你这次打算投入几小时（默认 3） |
| `-n, --limit` | 最多检查几个仓库（默认 5） |
| `--min-stars` / `--max-stars` | 影响力范围（默认 300–50000） |
| `--deep` | 额外统计近 90 天 PR 合并率与项目规范程度（多花请求，谨慎用） |
| `--format short` | 一行一个候选，方便管道处理 |
| `-o, --out` | 写进 Markdown 文件 |
| `--print-queries` | 打印实际用到的 GitHub 搜索语句 |

### 2. 把一条 issue 变成行动计划

```bash
issue-radar plan "cobbler/cobbler#2644" --hours 3
```

它会自动识别仓库的工具链（`pyproject.toml` / `package.json` / `Cargo.toml` / `go.mod` /
CI workflow 里的测试命令），生成：

- 认领 issue 的英文评论草稿（改改就能发，别复制粘贴一个模板腔）
- fork / clone / 建分支的命令
- 安装 + 激活环境的命令（Windows 和 macOS/Linux 都给）
- **改动前先跑一遍基线测试**（红的早说，别默默当自己的任务）
- 小步提交与 PR 检查清单
- 没有检测到测试命令时，明确警告而不是瞎猜

真实输出见 [`examples/sample-plan.md`](examples/sample-plan.md)。

### 3. 缓存

```bash
issue-radar cache --stats
issue-radar cache --clear
issue-radar find --offline        # 只读缓存，不联网
```

## 分数怎么算

**仓库健康度（0–100）**

| 维度 | 权重 | 说明 |
|------|------|------|
| 活跃度 | 30 | 最近推送时间：7 天内满分，6 个月以上 1 分 |
| 影响力 | 20 | `4 × log10(stars + 10)`，上限 20 |
| 响应速度 | 25 | 近 90 天合并 PR 数 + 合并率；未测量时给中性 10 分并注明 |
| 新手上手度 | 15 | LICENSE 5 + CONTRIBUTING 5 + CI 5 |
| 队列健康度 | 10 | open issue ≤ 400 满分；> 3000 只给 2 分（没人分诊） |

已归档仓库直接压到 15 分以下，并在理由第一行写明 `ARCHIVED`。

**任务难度（小时）**：从 2 小时起步，按标签（newcomer 类 ×0.7、hard 类 ×2.5）、
关键词（typo/readme/docs ×0.75、crash/refactor/security ×1.8）、
描述长度、提到的文件数、评论数修正，最后夹在 0.5–12 小时。**这是个粗估**，看数量级就好。

**匹配度（0–100）**：时间预算匹配 34 + 描述清晰度 24 + 竞争度 22 + 新鲜度 20。

## 关于 API 配额

未登录时 GitHub 只给 **60 次 REST 请求/小时、10 次搜索/分钟**。所以：

- 默认跑一次 `find --limit 5` 大约花 6 次搜索请求；
- 缓存默认 6 小时，第二次跑同样的查询不再发请求；
- `--deep` 每个仓库额外花 2 次搜索 + 最多 2 次 contents 请求；
- 建议 `export GITHUB_TOKEN=...`（或 `GH_TOKEN`），配额变成 5000 次/小时。

## 已知限制

- 难度估计是启发式的，标签权重偏大，可能低估大工程里的小改动、高估陌生仓库的文档修改。
- 不是 AI 摘要器，不会替你读代码；`plan` 里的命令来自仓库里的真实文件，检测不到就明说。
- 输出是英文（上游仓库和 issue 基本都是英文优先）；中文说明在本文档里。
- 只覆盖 GitHub。

## 开发

```bash
python -m pip install -e ".[dev]"     # 可选，测试用标准库 unittest 即可
python -m unittest discover -s tests -t .   # 52 个测试，全离线，不需要网络
python -m compileall -q src tests
```

测试用注入的假 HTTP 层，不访问网络。加一条打分规则请同时加一个测试——理由见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## English

`issue-radar` finds open-source issues you can actually fix. It ranks **repositories
first** (alive + friendly + already advertising newcomer issues via the
`good-first-issues:>N` repo qualifier), then pulls **unassigned newcomer issues**
from them, then scores each issue against your time budget. Every score prints its
reasons. `issue-radar plan owner/repo#123` turns an issue into a step-by-step
command checklist, with the test command taken from the project's own CI when
present.

- Zero runtime dependencies (stdlib only), Python 3.10+.
- Cache-backed (6h TTL, ETag revalidation) because unauthenticated GitHub quota is tiny.
- Honest about limits: difficulty is a heuristic, output is English, GitHub only.

```bash
pip install -e .
issue-radar find --lang rust --hours 2 --limit 5 --deep
issue-radar plan rust-lang/rust#12345
```

## License

MIT © issue-radar contributors
