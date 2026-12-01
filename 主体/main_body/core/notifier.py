"""
推送模块 - PushPlus（个人微信接收）
"""
import json
import os
import requests
from config import settings as cfg
from config.app_paths import secret_file

from core.logging_setup import get_logger as _get_logger

_log = _get_logger(__name__)


def _secret_path():
    """secret.json 位置：<app_home>/config/secret.json（开发态回退到 main_body/config/secret.json）。"""
    return secret_file()


def _token():
    """按优先级取 token：环境变量 → config/secret.json → settings.PUSHPLUS_TOKEN

    2026-11-25 外置（P1-1）：token 曾明文写在 settings.py 并进了 git 历史，
    现改为外部文件（已 .gitignore）+ 环境变量，settings 里只留空占位。
    """
    v = os.environ.get("PUSHPLUS_TOKEN", "").strip()
    if v:
        return v
    try:
        with open(secret_file(), "r", encoding="utf-8") as f:
            d = json.load(f)
        v = (d.get("PUSHPLUS_TOKEN") or "").strip()
        if v:
            return v
    except Exception as e:
        _log.debug("_token 失败: %s", e, exc_info=True)
    return (getattr(cfg, "PUSHPLUS_TOKEN", "") or "").strip()


def send_pushplus_html(html_content, title="量化信号", token=None):
    """用 html 模板推送（支持内嵌 SVG）"""
    if token is None:
        token = _token()

    if not token:
        return False, "PushPlus token 未配置（在「设置」页填写，或写入 config/secret.json 的 PUSHPLUS_TOKEN）"

    payload = {
        "token": token,
        "title": title,
        "content": html_content,
        "template": "html",
    }

    try:
        resp = requests.post(
            "https://www.pushplus.plus/send",
            headers={"Content-Type": "application/json"},
            data=json.dumps(payload),
            timeout=15
        )
        result = resp.json()
        if result.get("code") == 200:
            return True, "发送成功"
        return False, f"发送失败: {result}"
    except Exception as e:
        return False, f"网络错误: {e}"
