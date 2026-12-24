> **Chatgpt代充：[aishopvip.com](https://aishopvip.com)**

# Jed Agent PCcleaner

[English](README.md) | [中文](README.zh-CN.md)

给 Claude Code 和 Codex 用的清理 skill：找出 Windows 电脑上的大文件，在本地网页里逐项讲清楚是什么，然后按你的选择处理。

![判别网页：大小、说明、截图，以及删、移走归档、留三个按钮](docs/review-zh.png)

*图中是演示数据，不是真实文件。*

普通清理软件只管缓存。真正占满硬盘的，往往是没有工具敢替你判断的东西：旧的 AI 模型、渲染中间文件、忘掉的项目。这个 skill 让 AI 去查清楚，由你来决定。

## 怎么用

1. **扫描**：列出最大的文件夹和文件，只读。
2. **说明**：AI 逐项查看，写清楚它是什么、删了会怎样、还能不能找回来。
3. **选择**：打开带截图的网页，每项选「删」「移走归档」或「留」，顶部会算出各盘能腾出多少空间。
4. **复制**：点「复制我的选择」，粘贴给 AI。
5. **暂存**：选了「删」的先移进暂存文件夹。你照常用电脑，少了什么随时还原。
6. **永久删除**：你再次同意之后才真正删除。

归档的项目会先复制到另一个盘，逐个文件校验，全部一致才删掉原件。

## C 盘反复变满

有时文件删掉了，Windows 却没有真正释放。它留在隐藏目录 `C:\$Extend\$Deleted` 里继续占空间，普通扫描看不到。有一台电脑上，35 个这样的文件占了 14 GB。这个 skill 能把它们列出来，近期的还能查出是谁留下的，你同意后再释放。

## 安装

需要 Windows 和 Python 3.9 以上，不用装别的包。[ffmpeg](https://ffmpeg.org/) 可选，装了网页里会有截图。

Claude Code：

```powershell
git clone https://github.com/jedliuai/Jed-agent-PCcleaner-skill "$HOME\.claude\skills\jed-agent-pccleaner-skill"
```

Codex：

```powershell
git clone https://github.com/jedliuai/Jed-agent-PCcleaner-skill "$HOME\.codex\skills\jed-agent-pccleaner-skill"
```

然后对 AI 说：

```text
帮我看看 C 盘和 D 盘被什么占满了，做个网页让我选哪些可以删。
```

## 安全

- 没选的一律不动。
- 网页做好之后又有改动的项目会自动跳过。
- 盘根目录、Windows 文件夹、凭证文件夹、整个用户文件夹（如「下载」）会被拒绝。
- 不跟随链接，也不会把只在云端的文件下载下来。
- 查找没释放的残留需要管理员权限。你同意之前只列出、不删除，可能还有程序在用的一律不碰。
- 网页离线可用，本身不能删除任何文件。里面有你的真实路径和截图，不要发给别人。

AI 的说明可能有错，请自己看一遍，用一段时间电脑再永久删除。暂存期间文件仍然占空间，永久删除后才会释放。

## 单独使用脚本

不用 AI 也能运行 `scripts/pccleaner.py`，加 `--help` 查看用法。清单格式见 [references/plan-format.md](references/plan-format.md)（英文）。

```powershell
python scripts/pccleaner.py scan C: D: --out scan.json
python scripts/pccleaner.py unfreed C:    # 在管理员终端里运行
```

运行测试：`python -m unittest discover tests`

## 联系方式

[jedliuai.com](https://jedliuai.com/) · [ryjedliu@gmail.com](mailto:ryjedliu@gmail.com)

MIT License
