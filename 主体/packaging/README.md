# 打包说明（Windows 便携包 / 安装包）

## 环境

- Windows 10/11 x64
- Python 3.13 x64（与 CI 一致）
- Node.js 22（仅 `--fresh` 或重新生成 `web/dist` 时需要）
- Inno Setup 6（仅 `--installer` 时需要）

```bat
cd 主体
runtime\python\python.exe -m pip install -r requirements.txt
```

`requirements.txt` 已固定 `pyinstaller==6.22.3`，并在 Windows 上显式安装
`pythonnet==3.2.1` / `clr_loader==0.3.1`（pywebview 的 WinForms + WebView2 后端）。

## 构建

```bat
cd 主体

:: 使用已提交的 web/dist
runtime\python\python.exe packaging\build.py

:: 先重新构建前端（需要 Node 22）
runtime\python\python.exe packaging\build.py --fresh

:: 同时生成 setup.exe（需要 Inno Setup 6）
runtime\python\python.exe packaging\build.py --installer

:: 只检查前置条件，不打包
runtime\python\python.exe packaging\build.py --check
```

常用参数：

| 参数 | 作用 |
| --- | --- |
| `--fresh` | 先执行 `npm run build` |
| `--installer` | 额外生成 Inno Setup 安装包 |
| `--require-etf-data` | `data/ETF` 没有 CSV 时中止（发布快照用） |
| `--sign` | 用 `signtool` 签名 exe / setup.exe |
| `--skip-selftest` | 跳过冻结产物自检 |
| `--no-zip` | 不生成便携 zip |

## 输出

```
dist/
├── 量化面板/                              便携文件夹
├── 量化面板-v<版本>-win64.zip             便携压缩包
├── 量化面板-v<版本>-win64.zip.sha256
├── 量化面板-v<版本>-win64-setup.exe       Inno Setup 安装包（--installer）
└── 量化面板-v<版本>-win64-setup.exe.sha256
```

## 发布前检查

1. `web/dist/version.json` 的 sha 与当前提交一致（或只落后 1 个提交）。
2. `python tools/check_dist_version.py --strict` 通过。
3. `data/ETF` 是否要随包：
   - 空目录：构建会打印警告，包内没有离线快照，首次抓取需要联网；
   - 发布离线快照：先抓数据，再加 `--require-etf-data` 构建。
4. `量化面板.exe --selftest` 全部通过（构建脚本默认执行）。
5. Windows 构建机生成的 zip / setup.exe 都有 `.sha256`。

## 签名

```bat
set WINDOWS_SIGN_CERT=D:\certs\quant.pfx
set WINDOWS_SIGN_PASSWORD=***
set WINDOWS_SIGN_TIMESTAMP=http://timestamp.digicert.com
runtime\python\python.exe packaging\build.py --installer --sign
```

也可以改用证书指纹：

```bat
set WINDOWS_SIGN_THUMBPRINT=<sha1 thumbprint>
runtime\python\python.exe packaging\build.py --installer --sign
```

未配置证书时不要加 `--sign`；构建仍会生成 SHA256 校验文件。

## 安装包行为

- 默认安装到 `%LOCALAPPDATA%\量化面板`，按当前用户安装，不需要管理员权限。
- 程序在 exe 旁写 `data/`、`config/`、`归档/`，因此不要安装到 `Program Files`。
- 升级不覆盖已有 `data/`（`onlyifdoesntexist`）。
- 卸载保留 `data/` 与 `config/`，并尝试删除计划任务 `QuantPanel-Daily`。

## 运行时目录

```
量化面板/
├── 量化面板.exe
├── _internal/          PyInstaller 运行库
├── data/               ETF / holdings / ledger / cache
├── 归档/backup/         快照备份
├── config/             app_config.json（设置页写入）、secret.json（PushPlus token，不随包）
└── README.txt
```

## 排错

- `--selftest` 报“静态页面缺失”：`web/dist/index.html` 不存在，先 `npm run build`。
- 启动报 `_internal/...` 找不到模块：对应包的动态导入没被收集，在 `quant.spec` 的 `hiddenimports` 或 `collect_all` 里补上，再重新 build。
- 自检报“WebView2 后端”失败：确认 `pythonnet` / `clr_loader` 已安装，且目标机器有 .NET + WebView2。
- WebView2 缺失（Win10 旧版本）：程序自动回退系统浏览器打开，功能一致。
- 计划任务路径失效：移动文件夹后在「计划任务」页重新注册。
