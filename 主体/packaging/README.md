# 打包说明（Windows 便携包）

## 步骤

1. 用 `VSCode启动\runtime\python\python.exe -m pip install -r requirements.txt` 装齐依赖（含 fastapi / uvicorn / pywebview / pyinstaller）。
2. 在 `主体/` 下执行 `runtime\python\python.exe packaging\build.py`。
   - 已提交的 `web/dist` 会直接使用；`--fresh` 才会跑 `npm run build`。
   - 默认会运行 `dist/量化面板/量化面板.exe --selftest`，`--skip-selftest` 跳过；`--no-zip` 不压缩。
3. 把 `dist/量化面板-v<版本>-win64.zip` 解压到任意目录（含中文路径、外置盘根目录均可），双击 `量化面板.exe`。

## 运行时目录

```
量化面板/
├── 量化面板.exe
├── _internal/          PyInstaller 运行库
├── data/               ETF / holdings / ledger / cache（随包）
├── 归档/backup/         快照备份
├── config/             app_config.json（设置页写入）、secret.json（PushPlus token，不随包）
└── README.txt
```

## 排错

- `--selftest` 报“静态页面缺失”：`web/dist/index.html` 不存在，先 `npm run build`。
- 启动报 `_internal/...` 找不到模块：对应包的动态导入没被收集，在 `quant.spec` 的 `hiddenimports` 或 `collect_all` 里补上，再重新 build。
- WebView2 缺失（Win10 旧版本）：程序自动回退系统浏览器打开，功能一致。
- 计划任务路径失效：移动文件夹后在「计划任务」页重新注册。
