# 岗位搜索工具

这个目录把岗位搜索流程打包成了一个可重复运行的小工具。它会根据 `config.json` 里的简历关键词、目标岗位、招聘网站和薪资规则，搜索上海岗位并生成 Markdown 和 CSV 报告。

## 输出位置

默认输出到：

```text
F:/work/AI Agent/output
```

每次运行会生成两个文件：

```text
shanghai_jobs_auto_YYYY-MM-DD.md
shanghai_jobs_auto_YYYY-MM-DD.csv
```

## 运行方式

在 PowerShell 中执行：

```powershell
cd "F:\work\AI Agent\job_search_agent"
.\run.ps1
```

多找一些岗位：

```powershell
.\run.ps1 -MaxQueries 120 -PerQuery 12
```

指定搜索源：

```powershell
.\run.ps1 -Engine duckduckgo -MaxQueries 120 -PerQuery 12
```

如果招聘网站详情页抓取很慢或经常失败，只用搜索摘要：

```powershell
.\run.ps1 -MaxQueries 120 -PerQuery 12 -NoFetchDetails
```

也可以直接运行 Python：

```powershell
python .\search_jobs.py --config .\config.json --max-queries 120 --per-query 12 --engine auto
```

## 调整搜索范围

编辑 `config.json`：

- `target_roles`：增加或减少岗位方向。
- `skill_keywords`：增加简历关键词，用于匹配打分。
- `job_sites`：增加招聘网站域名。
- `salary_rules`：调整薪资门槛。
- `company_type_overrides`：手动指定公司性质，影响薪资规则。

## 注意事项

- 招聘网站和搜索引擎经常使用登录、验证码或动态渲染，脚本会优先使用 DuckDuckGo HTML，再尝试 Bing；抓不到详情时，会保留搜索结果标题、摘要和链接。
- 薪资解析基于页面文本中的 `15-25K`、`1.5-2.5万`、`12-22K/月` 等格式。没有公开薪资的岗位会进入“候选岗位”，需要手动打开确认。
- 建议每隔几天运行一次，并把 CSV 作为投递跟踪表继续维护。
