"""FastAPI 路由汇总"""
from .system import router as system_router
from .data import router as data_router
from .tasks import router as tasks_router
from .portfolio import router as portfolio_router
from .backup import router as backup_router


def all_routers():
    return [system_router, data_router, tasks_router, portfolio_router, backup_router]
