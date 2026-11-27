"""命名兼容入口：判定与视图实现统一在 registration.py。"""
from registration import *  # noqa: F401,F403
import registration as _registration

globals().update({name: getattr(_registration, name)
                  for name in dir(_registration) if not name.startswith("_")})
