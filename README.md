# dev-change-report · 跨平台版 v4

本版在原 Windows Skill 的基础上增加 macOS / Linux 便携入口，保留原报告输入格式、OA 样式和 `.xls` 导入模板。

## 安装

将压缩包内文件完整解压至原 `dev-change-report` 技能目录，例如 `~/.agents/skills/dev-change-report/`，确保 `SKILL.md`、`build-report.ps1`、`build-report.py`、`xls_template.py`、`requirements.txt` 与 `导入模板_明细表.xls` 位于同一级目录。不要仅替换 `SKILL.md`。如 VS Code 从其他目录加载 Skill，使用实际目录。

Windows 原入口无需新增依赖。macOS 如已安装 Python 3.9+ 和 Pillow，可直接使用 `python3`；否则建议创建独立环境（安装前确保网络可访问对应 Python 包源）：

```bash
skill_dir="$HOME/.agents/skills/dev-change-report"
python3 -m venv "$HOME/.cache/dev-change-report/venv"
"$HOME/.cache/dev-change-report/venv/bin/python" -m pip install -r "$skill_dir/requirements.txt"
```

纯 XLS、明确的纯文字 HTML 或仅引用 OA 图片 URL 时无需 Pillow。一般 macOS 系统自带中文字体；如果检测不到，设置 `DCR_FONT` 为已安装中文字体的实际文件路径。Python 入口不要求安装 Office、WPS 或 PowerShell。

在 VS Code 聊天中正常提出“整理这次改动，生成 OA 开发描述和导入明细”即可。Skill 根据终端实际操作系统选择入口，在项目根目录的 `.dev-report/<本轮编号>/` 中生成报告。在 Git 项目中，Skill 会先确保 `.gitignore` 包含 `/.dev-report/`；临时 JSON 和素材副本由 Skill 在核验或失败后清理。手动调用脚本时，忽略规则和临时输入由调用者管理。

## 手动调用（已有输入 JSON 时）

```bash
# 在业务项目目录运行；替换为实际 Skill 及 JSON 路径
"$HOME/.cache/dev-change-report/venv/bin/python" \
  "$HOME/.agents/skills/dev-change-report/build-report.py" \
  --input-file "/实际路径/report-input.json" --repo "$PWD"
```

`--only html` 仅生成 HTML，`--only xls` 仅生成 XLS，`--code-text` 仅在明确需要纯文字代码时使用。其他参数见 SKILL.md。

## 兼容边界

- Python 版专门适配随附的 OA BIFF8 模板；单个明细字段最多 4000 个 UTF-16 单元，不支持任意复杂 `.xls` 文件或 `.xlsx` 模板。使用其他模板时，若结构校验不通过，需回到 Windows 原入口或调整模板。
- Windows 原脚本保留，不改变其现有 COM 调用流程。跨平台入口使用同一 JSON 结构，并保留默认图片要求、输入校验和保存后回读。
- 在 Linux 环境完成生成和回读测试；未在真实 macOS 或目标 OA 系统中测试。首次在 Mac 使用请核对中文截图及 OA 导入结果，不将本地回读视为已通过 OA 导入。
