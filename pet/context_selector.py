# -*- coding: utf-8 -*-
"""上下文动作选择器：按时间/前台程序/交互空闲度/工作完成事件选动作。

双层体系的第二层：物理目录管触发池（idle/turn/click/...），本模块管内容
语义（rest/food/work/...）。两者正交——语义选择从**全库动作**里挑，不局限
于 acts 池，因此物理池互斥与否都不影响这里。

触发优先级（高→低）：
    工作完成特效（一次性，有冷却）
    > 工作场景（前台 claude/codex/vscode）
    > 饭点（7-9 / 11-13 / 17-19 点）
    > 夜间（22:00-06:00）
    > 久未互动（idle_minutes 分钟无点击/拖拽）
    > 普通 acts（退回调用方原逻辑）

回退策略：宽松——某标签选不出（空/全被排除）就继续往下走，不冷场。
"""
from __future__ import annotations

import datetime as _dt
import logging
import time
from typing import Any, Iterable

log = logging.getLogger("dsh-pet-standalone")

# ---------------------------------------------------------------- 语义标签表
# 按用户提供的九类清单归档；未列出的动作无标签（只走普通 acts 池）。
TAGS: dict[str, str] = {
    # 1. 休息与睡眠
    "原地小憩沉眠": "rest", "哈欠连天": "rest", "打瞌睡被惊醒": "rest",
    "超大伸懒腰": "rest", "原地漂浮踏步": "rest", "待机呼吸休闲": "rest",
    # 2. 饮食与生活
    "偷吃零食被抓住": "food", "吃冰淇淋融化": "food", "大口吃零食": "food",
    "是啊，吃什么": "food", "涮火锅": "food", "吃午餐": "food", "吃大闸蟹": "food",
    "吃年糕": "food", "吃早餐": "food", "吃晚餐": "food", "吃汤圆": "food",
    "吃白饭": "food", "吃粽子": "food", "吃糖葫芦": "food", "吃腊八粥": "food",
    "吃西瓜": "food", "吃重阳糕": "food", "吃长寿面": "food", "吃青团": "food",
    "吃饺子": "food", "晨间刷牙": "food",
    # 3. 工作与学习
    "工作状态-垂头叹气冒汗": "work", "工作状态-忙碌点按": "work",
    "工作状态-清点归档": "work", "写代码": "work", "吃Token": "work",
    "工作状态-思考冒泡": "work", "工作状态-雀跃庆祝": "work",
    "深度思考碎碎念": "work", "轻快记录": "work",
    # 4. 情绪、社交与互动
    "东张西望": "emotion", "合扇敲掌·等待不耐烦": "emotion",
    "挠痒咯咯笑": "emotion", "碎碎念-发呆碎碎念": "emotion",
    "碎碎念-对屏碎碎念": "emotion", "碎碎念-擦桌碎碎念": "emotion",
    "原地敲击桌面互动": "emotion", "拆礼物": "emotion", "收红包": "emotion",
    "余额-分文不剩": "emotion", "余额-数金皱眉": "emotion",
    "余额-袋空如洗": "emotion", "余额-金袋叮当": "emotion",
    "余额-钱袋如常": "emotion", "余额-钱袋满溢": "emotion",
    # 5. 游戏、玩具与运动
    "下五子棋": "game", "原地专心玩魔方": "game",
    "原地蹲下玩玩具汽车": "game", "抽陀螺": "game", "骑木马": "game",
    "原地跳跃抓碎头顶物品": "game", "原地重力下蹲压缩": "game",
    "玩水枪": "game", "荡秋千": "game", "踢毽子": "game",
    # 6. 表演、才艺与娱乐
    "优雅折扇舞": "performance", "可爱宅舞": "performance",
    "合扇敲掌": "performance", "吹笛子": "performance",
    "小提琴演奏": "performance", "三球抛接": "performance",
    "扑克魔术": "performance", "吹气球": "performance",
    "小幅度原地360度旋转展示": "performance", "摇扇纳凉": "performance",
    "淑女屈膝礼": "performance", "折扇吹泡泡特效": "performance",
    # 7. 节日、传统文化与季节
    "中秋赏月吃月饼": "festival", "写福字": "festival",
    "穿针乞巧": "festival", "舞狮头": "festival", "插茱萸赏菊": "festival",
    "放孔明灯": "festival", "放河灯": "festival", "堆雪人": "festival",
    "放烟花": "festival", "放风筝": "festival", "装点圣诞树": "festival",
    "讨糖南瓜灯": "festival",
    # 8. 奇幻、魔法与视觉特效（工作完成特效池）
    "凭空生花": "fantasy", "动物环绕": "fantasy", "变鸽子": "fantasy",
    "徽章灵雀现世": "fantasy", "萌化小幽灵": "fantasy",
    "蝴蝶蜜蜂环绕头顶开花": "fantasy", "被落叶淹没": "fantasy",
    # 9. 装扮与角色展示
    "整体换装试色": "display", "照镜子": "display",
    # 转向池里语义上属于点名/特效的补充
    "元气挥手": "emotion", "害羞惊讶": "emotion", "开心跃动": "emotion",
    "被吓一跳": "emotion", "轻快摇摆舞": "performance",
    "傲娇生气": "emotion", "悠闲哼歌": "performance", "撸猫": "game",
    "原地左转奔跑": "game", "螃蟹走路": "game",
    "工作状态-原地踱步张望": "work", "玩游戏气急败坏": "game",
}

# 默认阈值（config.context_actions 可覆盖）
DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "idle_minutes": 10.0,
    "night_start": 22,
    "night_end": 6,
    "meal_hours": [7, 8, 9, 11, 12, 13, 17, 18, 19],
    "effect_cooldown_seconds": 60.0,
}

_WORK_PROCESSES = ("claude", "codex", "vscode", "code.exe", "cursor")


def _norm_config(raw: Any) -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(raw, dict):
        cfg.update({k: raw[k] for k in DEFAULT_CONFIG if k in raw})
    cfg["enabled"] = bool(cfg["enabled"])
    cfg["idle_minutes"] = max(0.0, float(cfg["idle_minutes"]))
    cfg["effect_cooldown_seconds"] = max(0.0, float(cfg["effect_cooldown_seconds"]))
    hours = cfg.get("meal_hours")
    if not isinstance(hours, (list, tuple)):
        hours = DEFAULT_CONFIG["meal_hours"]
    cfg["meal_hours"] = {int(h) for h in hours if 0 <= int(h) <= 23}
    return cfg


def in_night(now: _dt.datetime | None = None, *, start: int = 22, end: int = 6) -> bool:
    """夜间判定（跨零点）。start <= hour 或 hour < end。"""
    hour = (now or _dt.datetime.now()).hour
    if start <= end:
        return start <= hour < end
    return hour >= start or hour < end


def in_meal(now: _dt.datetime | None = None, *, hours: Iterable[int] = ()) -> bool:
    return (now or _dt.datetime.now()).hour in set(hours)


def is_work_foreground(info: dict | None) -> bool:
    """前台进程是否为工作工具（claude/codex/vscode/cursor）。"""
    if not info:
        return False
    text = f"{info.get('process') or ''} {info.get('title') or ''}".lower()
    return any(k in text for k in _WORK_PROCESSES)


class ContextSelector:
    """无 Qt 依赖的动作选择器；由 BehaviorController 持有一份。"""

    def __init__(self, config: Any = None, *, clock=None, now=None) -> None:
        raw = config.get("context_actions", {}) if config is not None else None
        self.cfg = _norm_config(raw)
        self._clock = clock if callable(clock) else time.monotonic
        self._now = now if callable(now) else _dt.datetime.now
        self._last_activity_ts = self._clock()
        self._last_effect_ts = -1e9
        self._effect_pending = False
        self._foreground = None
        self._all_names: list[str] = []

    # ------------------------------------------------------------ 信号注入
    def note_activity(self) -> None:
        """任何用户交互（点击/拖拽/聊天）都刷新最后活动时间。"""
        self._last_activity_ts = self._clock()

    def set_foreground(self, info: dict | None) -> None:
        self._foreground = info

    def notify_work_complete(self) -> None:
        """Agent 工作完成事件：挂一次特效请求（冷却内忽略）。"""
        if not self.cfg["enabled"]:
            return
        cooldown = self.cfg["effect_cooldown_seconds"]
        if self._clock() - self._last_effect_ts < cooldown:
            return
        self._effect_pending = True

    def set_names(self, names: Iterable[str]) -> None:
        self._all_names = list(names)

    # ------------------------------------------------------------ 选择
    def _pool(self, category: str, exclude: str | None) -> list[str]:
        return [n for n in self._all_names
                if TAGS.get(n) == category and n != exclude]

    def pick(self, acts: list[str], exclude: str | None = None, *, rng=None) -> str | None:
        """按上下文挑一个动作；无标签候选时返回 None（调用方退回普通 acts）。"""
        random_mod = rng or __import__("random")
        if not self.cfg["enabled"] or not self._all_names:
            return None

        def choose(category: str) -> str | None:
            pool = self._pool(category, exclude)
            return random_mod.choice(pool) if pool else None

        # 1. 工作完成特效（一次性）
        if self._effect_pending:
            self._effect_pending = False
            name = choose("fantasy")
            if name:
                self._last_effect_ts = self._clock()
                log.info("上下文选动作: 工作完成特效 %s", name)
                return name

        # 2. 工作场景
        if is_work_foreground(self._foreground):
            name = choose("work")
            if name:
                log.info("上下文选动作: 工作场景 %s", name)
                return name

        # 3. 饭点
        if in_meal(self._now(), hours=self.cfg["meal_hours"]):
            name = choose("food")
            if name:
                log.info("上下文选动作: 饭点 %s", name)
                return name

        # 4. 夜间
        if in_night(self._now(), start=self.cfg["night_start"], end=self.cfg["night_end"]):
            name = choose("rest")
            if name:
                log.info("上下文选动作: 夜间 %s", name)
                return name

        # 5. 久未互动
        idle_sec = self._clock() - self._last_activity_ts
        if idle_sec >= self.cfg["idle_minutes"] * 60.0:
            name = choose("rest")
            if name:
                log.info("上下文选动作: 久未互动 %s", name)
                return name

        return None  # 普通 acts 兜底
