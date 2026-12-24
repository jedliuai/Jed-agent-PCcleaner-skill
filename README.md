> **Chatgpt代充：[aishopvip.com](https://aishopvip.com)**

# Jed Agent PCcleaner

[English](README.md) | [中文](README.zh-CN.md)

A skill for Claude Code and Codex that finds the big files on your Windows PC, explains each one on a local web page, and does what you choose.

![Review page with sizes, explanations, previews and Delete, Archive, Keep buttons](docs/review-en.png)

*Demo data, not real files.*

Cleaning tools handle caches. What fills a drive is usually the things no tool dares to judge: old AI models, render folders, forgotten projects. Here your agent investigates them, and you decide.

## How it works

1. **Scan.** Lists the largest folders and files. Read only.
2. **Explain.** The agent looks into each one and writes what it is, what happens if it goes, and whether you can get it back.
3. **Choose.** You open a page with previews and pick Delete, Archive or Keep. It shows how much space each drive would have.
4. **Copy.** Press *Copy my choices* and paste the text back to the agent.
5. **Stage.** Items marked Delete move to a holding folder first. Use your PC, and restore anything you miss.
6. **Purge.** Only after you agree again are they permanently deleted.

Archived items are copied to another drive, compared by hash, and removed from the old place only if every file matches.

## When C: keeps filling up

Sometimes Windows never frees a deleted file. It stays in the hidden folder `C:\$Extend\$Deleted`, takes up space, and no normal scan shows it. On one PC, 35 of them held 14 GB. The skill can list these files, show where recent ones came from, and free them after you agree.

## Install

Needs Windows and Python 3.9 or later. No packages. [ffmpeg](https://ffmpeg.org/) is optional and adds previews.

Claude Code:

```powershell
git clone https://github.com/jedliuai/Jed-agent-PCcleaner-skill "$HOME\.claude\skills\jed-agent-pccleaner-skill"
```

Codex:

```powershell
git clone https://github.com/jedliuai/Jed-agent-PCcleaner-skill "$HOME\.codex\skills\jed-agent-pccleaner-skill"
```

Then ask:

```text
Find what fills my C: and D: drives and give me a page where I can choose what to delete.
```

## Safety

- Anything you do not mark stays untouched.
- An item that changed after the page was made is skipped.
- Drive roots, the Windows folder, credential folders and whole profile folders are refused.
- Links are never followed. Cloud-only files are not downloaded.
- Looking for deleted files that were never freed needs administrator rights. It only lists them until you agree, and never touches one that a program may still be using.
- The page works offline and cannot delete anything. It contains your real paths and previews, so do not share it.

The agent's explanations can be wrong. Read them, and keep the staged files until you have used your PC for a while. Staged files still take up space until you purge them.

## Use the script yourself

`scripts/pccleaner.py` also works without an agent. Run it with `--help`. The plan format is in [references/plan-format.md](references/plan-format.md).

```powershell
python scripts/pccleaner.py scan C: D: --out scan.json
python scripts/pccleaner.py unfreed C:    # in an administrator terminal
```

Run the tests with `python -m unittest discover tests`.

## Contact

[jedliuai.com](https://jedliuai.com/) · [ryjedliu@gmail.com](mailto:ryjedliu@gmail.com)

MIT License

---

<!-- jedliuai-footer -->
Maintained by **[Jed Liu](https://jedliuai.com/)** (杰德Jed) — rebuilding work, life and creativity with AI.<br />
[All open-source projects](https://jedliuai.com/open-source/) · [GitHub](https://github.com/jedliuai) · [YouTube](https://www.youtube.com/@jedliuai)
