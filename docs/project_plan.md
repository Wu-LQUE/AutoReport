# 项目方案

## 目标

本项目面向本地运行，不代替学生判断和核验。工具负责把 EduCoder 页面、学生提交代码、通过状态和截图整理成证据，再根据老师 Word 模板生成实验报告草稿。

## 架构

```text
EduCoder Playwright 采集
  -> artifacts/raw
  -> artifacts/normalized/course.json, homeworks.json, submissions.json
  -> report_data.json
  -> LLM 草稿生成
  -> docx 渲染
  -> validation_report.json/html
```

## Python 包结构

```text
reportgen
  models              数据模型和 JSON 序列化
  report_builder      归并采集数据，生成报告输入
  section_writer      正文草稿生成
  educoder
    collector         登录、接口监听、截图
    parser            页面 DOM/text 解析兜底
  docx
    template          模板分析
    render            Word 输出
    validate          格式和事实检查
  llm
    prompts           LLM prompt
```

## 数据模型

核心对象包括：

- `CourseInfo`：课程名、教师、班级、课堂 URL。
- `Homework`：分类、标题、状态、进度、截止时间、入口链接。
- `ChallengeSubmission`：关卡标题、说明、提交代码、通过状态、截图路径。
- `ExperimentSubmission`：某个作业下的关卡提交集合。
- `SectionDraft`：给 Word 渲染的报告段落草稿。
- `ReportData`：最终渲染所需的完整结构。
- `TemplateProfile`：模板字段、章节、样式和格式规则。

当前实现使用标准库 dataclass，接口保持 Pydantic 风格的 `to_dict/from_dict`，后续可以平滑切换到 Pydantic v2。

## EduCoder 采集策略

优先级：

1. Playwright 监听网络响应，保存 JSON 接口。
2. 读取渲染后的 DOM 和链接。
3. 保存页面 HTML、截图和可见文本，作为调试证据。
4. 如果登录、验证码或页面结构变化导致失败，使用有界的人工辅助。

多项目工作区会按用户配置把 EduCoder 账密和 LLM key/base URL 保存到本地 `workspace.json`。该文件位于默认忽略的 `report_projects/` 下，不写入单个项目配置或生成物。Cookie/profile 属于敏感运行时产物，默认放入忽略目录。

## Word 模板解析方案

模板解析采用“OOXML 精确抽取 + LLM 语义标注 + 本地校验”的混合模式：

- `word/document.xml` 提取正文、目录和封面字段线索。
- `word/styles.xml` 提取样式 ID 和中文样式名。
- LLM 只基于抽取后的段落、样式 ID、样式名和已知章节清单判断封面字段别名、章节映射、目录位置和正文起点。
- 程序校验 LLM 返回的样式必须来自真实模板，章节/字段必须有模板文本或规范章节依据，避免把猜测写成格式事实。
- 输出 `template_profile.json`，作为渲染与校验的格式真相源。

## docx 渲染方案

MVP 渲染器会：

- 生成封面字段摘要。
- 写入目录占位字段，交给 Word/LibreOffice 更新页码。
- 按章节插入标题、实验目的、实验内容、实验过程。
- 插入核心代码片段和截图引用。
- 如果截图文件存在，写入图片；否则写入“待补充”提示。
- 尽量复用模板 zip 包中的样式和资源。

后续安装 `python-docx` 后，可以增强为更精细的模板内替换和样式继承。

## 格式和事实检查

校验分三类：

- 结构：封面、目录、五大章节、总结与建议。
- 证据：完成状态、截图文件、代码片段、数据来源。
- 格式：标题样式、正文字体、代码字体、图片宽度。

MVP 当前先做结构和证据检查；更细的格式检查可在引入 `lxml` 后直接校验 OOXML 节点。

## CLI

```text
reportgen init
reportgen analyze-template
reportgen collect
reportgen build-data
reportgen write
reportgen render
reportgen check
reportgen run
```

## MVP 路线

1. 建立包结构、模型、模板分析、渲染和校验。
2. 接入 Playwright 登录和页面采集，保存原始证据。
3. 针对目标 EduCoder 课堂调试作业列表解析。
4. 针对“查看作品/开始学习”页面补充关卡、代码、通过状态、截图采集。
5. 引入必需的 LLM 模板语义分析和写作接口，缺少 LLM 配置或生成失败时中止对应步骤。
6. 使用真实模板和真实采集数据生成最终 docx。
