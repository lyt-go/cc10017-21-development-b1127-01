"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import borrowing, resource

# borrowing 路由含 /api/borrowing/<固定路径>，必须排在通用资源路由
# （含 /api/{module}/{entry_id} 动态路径）之前，否则固定路径会被抢先匹配。
ROUTERS = [borrowing, resource]
