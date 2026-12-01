"""
数据配置文件
"""
import os

# ====== 路径 ======
# 根目录走 app_home()：环境变量 QUANT_HOME > 冻结 exe 所在目录 > 源码根（主体/）
# 这样开发态与打包后的便携目录共用同一套相对结构（data/、归档/、config/）。
try:
    from config.app_paths import app_home, load_app_config, save_app_config
except ImportError:  # 以顶层模块方式导入时（sys.path 指向 main_body/config）
    from app_paths import app_home, load_app_config, save_app_config  # type: ignore

BASE_DIR = app_home()
DATA_DIR = os.path.join(BASE_DIR, "data")
ETF_DATA_DIR = os.path.join(DATA_DIR, "ETF")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
CONFIG_DIR = os.path.join(BASE_DIR, "config")
ARCHIVE_DIR = os.path.join(BASE_DIR, "归档")
BACKUP_DIR = os.path.join(ARCHIVE_DIR, "backup")
_APP_CFG = load_app_config()

# ====== 数据源 ======
# 只用新浪（前复权因子接口）
DATA_SOURCE = "sina"

# ====== 动态 ETF 列表 ======
USE_DYNAMIC_ETF = True
DYNAMIC_ETF_COUNT = 300

# 后备 ETF 池（动态获取失败时使用）
ETF_LIST = [
    # 宽基指数
    "510300", "510500", "159915", "510050", "159901", "510880",
    "159949", "510310", "510330", "512100", "512500", "159922",
    "159919", "159629", "159633", "159845", "560010", "563300",
    "588000", "588060", "588080", "588220", "159351", "159352",
    "159361", "159338", "512050", "563360",
    # 行业主题
    "512880", "512690", "159928", "512010", "512800", "512170",
    "512760", "515790", "512660", "515030", "512480", "159995",
    "512400", "512200", "512980", "512330", "512720", "512890",
    "515880", "512580", "512070", "512000", "515050", "515220",
    "159994", "159819", "159530", "159326", "159516", "159558",
    "560780", "562590", "588170", "588200", "588710", "589020",
    "159583", "159567", "159570", "159259", "159263", "159363",
    "158050", "159131", "159217", "159316",
    # 跨境
    "513100", "513500", "159920", "513050", "159740", "159792",
    "513010", "513130", "513180", "513330", "513090", "513120",
    "159509", "159518", "513350", "513190", "513310",
    # 商品
    "518880", "518800", "518850", "518680", "159934", "159937",
    "517520", "159980", "159981", "159985",
    # 医药创新药
    "159892", "159506", "159992", "515120", "513780", "520500",
    "520700", "520510", "589720",
]

# ====== 数据获取 ======
START_DATE = "20100101"
DELAY_MIN = 3
DELAY_MAX = 5
MAX_RETRIES = 3

# ====== 数据清洗 ======
MIN_TRADING_DAYS = 300
MAX_DAILY_RETURN = 0.30
MAX_GAP_DAYS = 30
MAX_GAP_RATIO = 0.05
MAX_LAST_DAYS = 10

# ====== 机制1：检测机制（跳过本地已最新）======
# True  = 开启检测：本地已有且最新的ETF跳过，不重抓
# False = 关闭检测：每次都全量重抓
ENABLE_SKIP_CHECK = False

# ====== 机制2：提醒机制（每N次强制全量重抓）======
# 每运行 N 次，强制忽略本地缓存，全量重抓一次（确保复权数据最新）
# 设为 0 表示永不强制重抓
FORCE_REFRESH_EVERY = 60


# ====== 微信推送（PushPlus）======
# 访问 https://www.pushplus.plus/ 微信扫码登录，获取 token
#
# 安全约定（2026-11-25 外置，P1-1）：
#   token **不再写死在本文件**，读取顺序见 core/notifier.py::_token()：
#     ① 环境变量 PUSHPLUS_TOKEN
#     ② main_body/config/secret.json   （已进 .gitignore，不进版本库）
#     ③ 本文件下面的 PUSHPLUS_TOKEN    （留空即可；仅在①②都没有时才用）
#   原 token 已移入 secret.json，请勿再把它写回这里。
PUSHPLUS_TOKEN = ""

# ====== 资金（面板左列滚轮调整 / Web 设置页，单位：元；全仓一只）======
# 用户改过的值持久化在 <app_home>/config/app_config.json（不进版本库），此处仅为默认值。
CAPITAL = 3000
if _APP_CFG.get("capital"):
    try:
        CAPITAL = int(_APP_CFG["capital"])
    except (TypeError, ValueError):
        pass

# ====== 桌面版默认值（可在 Web 设置页覆盖，持久化在 app_config.json）======
DEFAULT_PORT = int(_APP_CFG.get("port") or 8765)
DAILY_TIME = str(_APP_CFG.get("daily_time") or "15:40")


def set_capital(value):
    """更新回测资金并持久化；返回生效值。"""
    global CAPITAL
    CAPITAL = int(value)
    save_app_config({"capital": CAPITAL})
    return CAPITAL


def set_daily_time(value):
    """更新计划任务默认时间（HH:MM）并持久化。"""
    global DAILY_TIME
    DAILY_TIME = str(value)
    save_app_config({"daily_time": DAILY_TIME})
    return DAILY_TIME
