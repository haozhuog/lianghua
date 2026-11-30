# Windows 迁移说明

> 本项目原在 VirtualBox 的 Ubuntu 虚拟机里（`/home/vboxuser/Desktop/py_envs`），
> 现迁移到外置硬盘的 `量化项目\` 文件夹，用 Windows 原生 Python 运行。
> 迁移日期：2026-11-30

## 目录结构

```
<盘符>:\量化项目\
├── 主体\              项目本体
│   ├── main_body\  data\  操控面板\  tools\  归档\
│   ├── .git\  .vscode\  .gitignore  .gitattributes  requirements.txt
│   ├── 零散文件\       启动脚本 / 说明文档 / 旧 .sh
│   ├── 备份\           VM_Backup（虚拟机整目录快照）
│   └── 安装包\         Python / VSCode / MinGit 安装包
├── VSCode启动\
│   └── runtime\        python\  vscode\  git\
├── AI\                给 AI 的文档
└── 打开VSCode.bat     唯一入口，双击打开编辑器
```

完整命名约定见 `AI\目录与入口约定.md`。

## 怎么启动

| 用途 | 双击 |
|---|---|
| 编辑器 | `量化项目\打开VSCode.bat` |
| 分析面板 | `量化项目\主体\零散文件\启动-分析面板.bat` |
| 备份/回档面板 | `量化项目\主体\零散文件\启动-备份面板.bat` |
| 命令行跑批 | `量化项目\主体\零散文件\启动-命令行.bat` |
| 任意脚本 | `量化项目\主体\零散文件\启动.bat <脚本.py>` |

## 启动器的工作方式

`启动.bat`（纯 ASCII，只发现 `python.exe`）→ `_run.py`（UTF-8 源码，解析中文路径）→ 目标脚本。

**为什么不能把中文路径写进 `.bat`：** 批处理由 cmd 按不可预期的代码页解析。
实测同一台机器上，`.bat` 里 `set "CODE=%ROOT%\VSCode启动\...`"` 再做 `if exist`
判断恒为「不存在」，而用 `dir /s` 扫出的同一条路径完全可用。
Python 源码固定按 UTF-8 解析，所以中文路径解析统一放在 `_run.py`。

启动器按特征发现位置（含 `main_body\main.py` 的是项目根），
**文件夹改名、盘符变化都不影响**。

## 与 Linux 版的差异

| 项目 | Linux 版 | Windows 版 |
|---|---|---|
| 解释器 | `venv/bin/python` | `runtime/python/python.exe`（不用 venv） |
| 依赖 | venv 内 | 直接装进便携 Python |
| tkinter | `extralibs/` 手动挂 Tcl/Tk | Python 自带 8.6，**extralibs 整个不需要** |
| 启动脚本 | `启动*.sh` | `启动*.bat`（原 .sh 保留在 `零散文件\` 供参考） |
| GUI 限制 | 需桌面会话（`DISPLAY`） | 无此限制 |
| 路径 | 写死 `/home/vboxuser/...` | 从 `__file__` 推导 |

## 版本管理

用便携 MinGit，仓库自带 51 个提交历史完整可用：

```
主体\零散文件\..\..\VSCode启动\runtime\git\cmd\git.exe -C 主体 status
```

已设 `core.fileMode=false`——Windows 没有 Linux 可执行权限位，否则每个文件都显示「已修改」。
`.gitattributes` 固定 `*.bat=CRLF`、`*.sh=LF`。

## 已验证

- 依赖导入：13 项全部 OK（pandas 3.0.5 / numpy 2.5.2 / akshare 1.18.94 / matplotlib 3.11.1 …）
- 核心模块：`config.settings` + `core.*` 共 10 个模块导入成功
- 自带冒烟测试：`tools/smoke_test.py` **31 项全过，0 失败**
- GUI：分析面板 168 个控件、备份面板 476 个控件，布局刷新正常
- 数据：300 只 ETF 历史 CSV 完整
- 结构调整后重新验证：启动器、smoke test、便携 VSCode 均正常

## 磁盘维护提示

这块外置盘（ACASIS EC-6609Air）**2026-11-30 一天内两次 NTFS 索引损坏**，
两次都用 `chkdsk <盘符>: /f` 修复成功（零坏扇区，硬件正常）。
判断是**写入过程中拔线/断电**导致。

- 拔盘前务必停掉 VSCode 和面板，用「安全删除硬件」
- 出现 `The file or directory is corrupted and unreadable` 时，先 `chkdsk <盘符>: /f`
- 这是项目唯一存放处，建议另存副本
