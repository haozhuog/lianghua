# 量化面板（桌面版）

ETF 量化项目的桌面版外壳：FastAPI 本地服务 + React 19 界面，复用 `main_body/core/*` 的全部策略、持仓、前向、盯盘逻辑。

## 目录

```
主体/
├── main_body/     原有后端（策略 / 数据 / 持仓 / 前向 / 盯盘 / 推送）
├── server/        FastAPI：任务管理（子进程 + SSE）、只读/写 API、计划任务
├── web/           React 19 + Vite + Tailwind v4 + shadcn/ui 前端（ECharts）
├── desktop.py     桌面入口：起服务 → pywebview 开窗（失败回退浏览器）
├── packaging/     PyInstaller spec + build.py + 便携包 README
└── tests/         pytest
```

## 开发态运行

```bash
# 安装依赖（已有便携 Python 可直接用它）
pip install -r requirements.txt
python desktop.py                 # 开窗；加 --no-window 仅起服务，--port 指定端口
python desktop.py --selftest      # 自检：目录可写 / 静态页 / 核心模块 / 任务管理器
python desktop.py --selftest --net   # 附带一次网络检查（get_dynamic_etf_list）
```

前端开发：`cd web && npm install && npm run dev`（Vite 代理 `/api` 到 127.0.0.1:8765）。
改完前端要 `npm run build`，`web/dist` 是提交到仓库里的产物，打包时直接使用，Windows 机不需要 Node。

运行目录由 `QUANT_HOME` 决定，未设置时：冻结版 = exe 所在目录，开发态 = `主体/`。
`data/`、`归档/backup/`、`config/app_config.json`、`config/secret.json` 都在运行目录下。

## 测试

```bash
python -m pytest tests -q
python tools/smoke_test.py
```

## 打包 Windows 便携包（必须在 Windows 上执行）

PyInstaller 不能跨平台。用 `VSCode启动\runtime\python\python.exe`（3.13）：

```
runtime\python\python.exe -m pip install -r requirements.txt
runtime\python\python.exe packaging\build.py            # 用仓库里的 web/dist
runtime\python\python.exe packaging\build.py --fresh    # 先 npm run build（需要 Node）
runtime\python\python.exe packaging\build.py --check    # 只检查依赖和前端产物
```

产物：`dist/量化面板/`（onedir 文件夹）和 `dist/量化面板-v<版本>-win64.zip`。
`build.py` 会复制 `data/`（不含 `qfq`/`minute` 缓存和日志）、`config/secret.example.json`，并运行 `量化面板.exe --selftest`。
PushPlus token 不随包：首次在「设置」页填写，写入 `config/secret.json`。

计划任务：程序内「计划任务」页注册 `QuantPanel-Daily`（工作日 15:40，可改），命令为 `"量化面板.exe" --job daily`。
文件夹移动后路径失效，页面会提示，点「重新注册」即可。

## 兜底方案

若 akshare / py-mini-racer / curl_cffi 在 PyInstaller 下有 DLL 漏打包，可先用 `--selftest --net` 定位缺失模块，在 `packaging/quant.spec` 补 `hiddenimports` / `collect_all`；
仍不行时退回“便携 Python 文件夹 + 启动.bat”路线：`python desktop.py` 本身无需打包即可运行。

## 外置盘注意

`data/ETF/*.csv` 已是原子写（先 `.tmp` 再替换），但外置 NTFS 盘曾在一天内两次损坏：拔盘前务必“安全弹出”，定期 `chkdsk`，备份快照不要和数据放同一块物理盘。
