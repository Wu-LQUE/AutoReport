# ReportGen CLI/TUI 使用说明

## 交互式入口

```powershell
python -m reportgen --workspace report_projects tui
```

启动后会先要求配置运行时凭据：

- LLM Base URL：必填，例如 `https://api.openai.com/v1`。
- LLM Model：必填，例如 `gpt-4o-mini`、`deepseek-chat`、`qwen-plus`。
- LLM API key：必填。
- EduCoder 用户名：必填。
- EduCoder 密码：必填。

这些配置会保存到工作区的 `workspace.json`。其中 LLM API key 和 EduCoder 密码是本地明文保存，默认 `report_projects/` 已加入 `.gitignore`，不要提交到版本库。
交互式配置时会在终端明文显示已有值和新输入值；`projects config` 查看配置时也会明文打印已保存的 key 和密码。

进入菜单后可以：

- 查看项目列表。
- 创建实验报告项目，并用已配置的 LLM 辅助分析 DOCX 模板语义。
- 选择当前项目。
- 采集 EduCoder、构建数据、生成正文并导出。
- 从已有 `report_data.json` 重新导出。
- 查看当前项目路径和配置。

## LLM provider 示例

ReportGen 使用 OpenAI-compatible Chat Completions 接口。查看内置示例：

```powershell
python -m reportgen llm-presets
```

`--llm-base-url` 支持三种常见输入：

```text
https://api.openai.com
https://api.openai.com/v1
https://api.openai.com/v1/chat/completions
```

工具会自动补全到实际 `/chat/completions` 请求地址。DashScope、智谱、Moonshot、DeepSeek、PPIO、SiliconFlow 等兼容接口也可以按 provider 文档填写。

## 多项目命令

配置工作区凭据：

```powershell
python -m reportgen --workspace report_projects projects config `
  --educoder-username "your-account" `
  --educoder-password "your-password" `
  --llm-base-url "https://api.openai.com/v1" `
  --llm-model "gpt-4o-mini" `
  --llm-api-key "your-key"
```

创建项目：

```powershell
python -m reportgen --workspace report_projects projects create `
  --name discrete-report `
  --template "template.docx" `
  --url "https://www.educoder.net/classrooms/demo/shixun_homework" `
  --formats docx,tex,pdf
```

创建 `.docx` 模板项目时会使用工作区保存的 LLM Base URL、Model 和 API key 做模板语义分析；缺少 LLM 配置会失败。PDF 模板按视觉近似规则解析。
EduCoder URL 可以填写课堂首页或课堂子页面，例如 `/classrooms/<id>/`、`/classrooms/<id>/announcement`；程序会自动归一化为 `/classrooms/<id>/shixun_homework` 用于采集。

列出项目：

```powershell
python -m reportgen --workspace report_projects projects list
```

选择项目：

```powershell
python -m reportgen --workspace report_projects projects select discrete-report
```

生成项目：

```powershell
python -m reportgen --workspace report_projects projects run discrete-report `
  --formats docx,tex,pdf
```

生成时会在终端打印采集、构建、LLM 写作和导出进度。LLM 关卡小节默认使用 3 路并发，可用 `--llm-workers` 调整：

```powershell
python -m reportgen --workspace report_projects projects run discrete-report `
  --formats docx `
  --llm-workers 2
```

TUI 中选择 “Generate active project” 时会提示 `LLM workers [3]`，直接回车使用默认值。如果服务商 RPM 限制较低，把 `--llm-workers` 调到 1；如果模型和接口响应稳定，可以调到 4 或更高。

生成正文必须使用 LLM；缺少 LLM Base URL、Model 或 API key 时会直接失败。

只从已有数据重新导出：

```powershell
python -m reportgen --workspace report_projects projects export discrete-report `
  --formats tex,pdf
```

## 安装依赖

推荐安装：

```powershell
python -m pip install -e .
python -m playwright install chromium
```

导出 PDF 需要系统安装 XeLaTeX 和 `latexmk`。Windows 上刷新 Word 目录字段需要额外安装 Word 或 LibreOffice 工具链。

## 目录结构

工作区默认是 `report_projects/`，每个项目是独立目录：

```text
report_projects/
  workspace.json
  discrete-report/
    project.json
    raw/
    normalized/
      template_profile.json
      report_data.json
    screenshots/
    output/
      final_report.docx
      final_report.tex
      final_report.pdf
```

`workspace.json` 保存多项目索引、EduCoder 账密和 LLM 配置。`project.json` 只保存模板路径、EduCoder 链接、输出格式等单项目配置。
