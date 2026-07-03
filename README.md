# ReportGen

ReportGen 是一个本地运行的 EduCoder 实验报告生成工具。用户 clone 仓库后安装依赖，配置自己的 LLM API、EduCoder 账号和老师提供的 `.docx`/`.pdf` 模板，就可以创建多个实验报告项目，采集 EduCoder 数据，并导出 `docx`、`tex` 或 `pdf`。

当前定位是 CLI/TUI 工具，不提供云端服务。所有账号、API key、模板和生成物都保存在本机工作区。

## 功能

- 多项目工作区：每门课或每份报告一个项目，默认保存在 `report_projects/`。
- 启动式配置：TUI 启动时要求输入 LLM Base URL、Model、API key、EduCoder 用户名和密码。
- LLM 必填：模板语义分析和正文生成都走 LLM，不再提供离线凑文本模式。
- EduCoder 采集：使用 Playwright 登录并采集课堂实训作业、关卡、通过状态、代码和截图证据。
- 模板适配：`.docx` 模板优先复用 Word 样式、目录、页面、正文段落格式；`.pdf` 模板走视觉近似。
- 多格式导出：默认只导出 `docx`，显式指定后可导出 `tex`、`pdf` 或多格式。
- 进度可视化：采集、构建、LLM 写作和导出阶段都会在终端打印进度。

## 安装

需要 Python 3.11+。

```powershell
git clone https://github.com/Wu-LQUE/AutoReport.git
cd AutoReport
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
python -m pip install -e .
python -m playwright install chromium
```

PowerShell 里不是 `source`，而是 `.\.venv\Scripts\Activate.ps1`。macOS/Linux 用户可以用 `source .venv/bin/activate`。

`Activate.ps1` 只负责激活虚拟环境；`pip install -e .` 负责安装 ReportGen 和 Python 依赖；`playwright install chromium` 负责下载 EduCoder 采集要用的浏览器内核。

安装后可以使用模块入口或命令入口：

```powershell
python -m reportgen --help
reportgen --help
```

如果需要导出 PDF，还需要本机安装 XeLaTeX 和 `latexmk`。如果需要在 Windows 上刷新 Word 原生目录字段，需要安装 Microsoft Word 或 LibreOffice 相关工具链。

## 快速使用

推荐从 TUI 开始：

```powershell
python -m reportgen --workspace report_projects tui
```

首次启动会要求输入：

- `LLM base URL`
- `LLM model`
- `LLM API key`
- `EduCoder username`
- `EduCoder password`

进入菜单后，选择 `Create project`，输入项目名、模板路径和 EduCoder 课堂链接。EduCoder 链接可以是课堂首页或子页面，例如：

```text
https://www.educoder.net/classrooms/aimfyw6z/
https://www.educoder.net/classrooms/aimfyw6z/announcement
https://www.educoder.net/classrooms/aimfyw6z/shixun_homework
```

程序会自动归一化到实训作业列表地址。创建后选择 `Generate active project` 即可采集数据、调用 LLM 写正文并导出报告。

## LLM 配置

ReportGen 使用 OpenAI-compatible Chat Completions 接口。可以运行下面命令查看常见 provider 示例：

```powershell
python -m reportgen llm-presets
```

常见写法：

```text
OpenAI
base_url: https://api.openai.com/v1
model: gpt-4o-mini

DeepSeek
base_url: https://api.deepseek.com/v1
model: deepseek-chat

阿里云百炼 DashScope
base_url: https://dashscope.aliyuncs.com/compatible-mode/v1
model: qwen-plus

智谱 BigModel
base_url: https://open.bigmodel.cn/api/paas/v4
model: glm-4-flash
```

`base_url` 可以填 provider 根地址、`/v1` 地址，也可以直接填完整 `/chat/completions` 地址。工具会自动拼接请求地址。

命令行配置工作区：

```powershell
python -m reportgen --workspace report_projects projects config `
  --educoder-username "your-account" `
  --educoder-password "your-password" `
  --llm-base-url "https://api.openai.com/v1" `
  --llm-model "gpt-4o-mini" `
  --llm-api-key "your-api-key"
```

## 多项目 CLI

创建项目：

```powershell
python -m reportgen --workspace report_projects projects create `
  --name discrete-math `
  --template "C:\path\teacher-template.docx" `
  --url "https://www.educoder.net/classrooms/aimfyw6z/announcement" `
  --formats docx
```

生成项目：

```powershell
python -m reportgen --workspace report_projects projects run discrete-math `
  --formats docx,tex,pdf `
  --llm-workers 3
```

只从已有 `report_data.json` 重新导出：

```powershell
python -m reportgen --workspace report_projects projects export discrete-math `
  --formats docx
```

## 工作区结构

```text
report_projects/
  workspace.json
  discrete-math/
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

`workspace.json` 保存多项目索引、EduCoder 账密和 LLM 配置。`project.json` 只保存单项目的模板路径、EduCoder 链接、输出格式等信息。

## 安全说明

按照当前需求，TUI/CLI 会把 LLM API key 和 EduCoder 账密明文保存到本地 `report_projects/workspace.json`，配置时也会明文显示。默认 `.gitignore` 已排除 `report_projects/`、`artifacts/`、`.env`、`.venv/` 和本地模板目录。

开源或提交代码前，请确认没有提交：

- `report_projects/`
- `artifacts/`
- `.env`
- 真实模板、报告、截图
- `workspace.json`
- IDE 本地配置

## 测试

```powershell
python -m unittest discover -s tests -v
python -m compileall -q src tests
```
