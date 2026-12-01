"""通用进程内周期后台任务接口与任务声明注册表。"""

from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from typing import Any, TypeVar

from src.com.damon.ming.app.background.scheduler import BackgroundTaskScheduler

TaskFactory = TypeVar(
    "TaskFactory", bound=Callable[["BackgroundTaskContext"], Callable[[], None]]
)


@dataclass(frozen=True)
class BackgroundTaskContext:
    """启动时注入应用级配置，具体使用哪些字段由业务任务决定。"""

    config: Any


_task_factories: dict[str, Callable[[BackgroundTaskContext], Callable[[], None]]] = {}
_task_factories_lock = Lock()


def background_task(name: str) -> Callable[[TaskFactory], TaskFactory]:
    """声明周期后台任务；装饰时只登记定义，调度器就绪后才创建任务。"""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("后台任务名称不能为空")

    def decorate(factory: TaskFactory) -> TaskFactory:
        with _task_factories_lock:
            if name in _task_factories:
                previous = _task_factories[name]
                if (
                    previous.__module__ != factory.__module__
                    or previous.__qualname__ != factory.__qualname__
                ):
                    raise ValueError(f"后台任务名称重复: {name}")
            _task_factories[name] = factory
        return factory

    return decorate


def register_declared_tasks(
    scheduler: BackgroundTaskScheduler, context: BackgroundTaskContext
) -> None:
    """实例化已声明任务并注册到通用调度器。"""
    with _task_factories_lock:
        factories = tuple(_task_factories.items())
    for name, factory in factories:
        scheduler.register_periodic(name, factory(context))


__all__ = [
    "BackgroundTaskContext",
    "BackgroundTaskScheduler",
    "background_task",
    "register_declared_tasks",
]
