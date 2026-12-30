# -*- coding: utf-8 -*-
"""坐标单一来源，全部按基准 414×896 写。

命名规则「页面_控件」，页面模块只按名字取，不写字面量：
    tap(*coords.get("player_capsule_x"))

机型适配在 core/screen.py：tap / swipe 出口统一按当前设备逻辑尺寸等比换算，
OCR 坐标也归一化到同一基准，所以这里只维护"iPhone 11 上量出来的值"。
换机型不用改这张表，只有两种情况要动：
    · 底部一排（输入框 / 领取奖励）跟底边走，等比缩会偏 —— 见 BOTTOM_ANCHORED
    · 真机上新量出来的值
"""
import re

SCREEN_W = 414
SCREEN_H = 896

COORDS = {
    # —— 任务中心 ——
    "center_popup_close": (371, 187),   # 运营弹窗右上角 ×
    "center_red_ball": (47, 212),       # 信息流左上红包挂件（实测中心）
    "center_city_cancel": (127, 509),   # 城市切换询问：取消
    # —— 广告播放页 / 胶囊 ——
    "player_capsule_x": (174, 89),      # 胶囊关闭 ×（8100 实测：胶囊右端 × 中心）
    "player_capsule_y": (0, 78),        # 只用 y；x 由候选表给出
    # 这里曾经有一条 "player_consult_open": (207, 834)，本意是量播放页底部的咨询入口，
    # 实际量到的是底部导航中间的「+」（真机 (207,845)，圆形按钮热区比它更宽）。
    # 它从来没有调用点，已删除 —— 谁再照着 834 点下去就是发布页。
    # —— H5 容器 ——
    "h5_back": (31, 70),                # 左上箭头
    "h5_close": (78, 71),               # 次左 ×（关整页）
    "ks_back": (26, 70),                # 快手活动页返回
    "h5_detail_close": (339, 415),      # 详情页挽留卡右上 ×
    "activity_popup_close": (374, 185),  # 活动金币浮层右上关闭 ×
    "h5_leave_continue": (137, 612),    # 离开挽留：继续浏览
    # —— 第三方 App ——
    "third_back_ks": (46, 38),          # 顶部「返回快手」小条
    # —— 在线咨询 ——
    "chat_input": (107, 826),
    "chat_return": (361, 794),
    "chat_kb_hide": (207, 300),
    # —— 系统弹窗 ——
    "sys_allow_location": (274, 508),
    # —— 直播间 ——
    "live_promo_close": (207, 606),
    "live_promo_close_alt": (207, 625),
    "live_exit_x": (391, 67),
    "live_exit_x_alt1": (391, 55),
    "live_exit_x_alt2": (385, 61),
    # —— 「再看1个」浮层 ——
    "promo_reward": (208, 515),
    # —— 空结果页 ——
    "empty_refresh": (207, 594),
    # —— App Store ——
    "appstore_get": (202, 239),          # 产品详情页蓝色「获取」钮（OCR 优先，坐标兜底）
    "appstore_confirm_close": (385, 595),  # 底部安装确认弹窗右上灰色 ×（图形，OCR 读不到）
}

# 胶囊文字长短不同，× 落在两个候选 x 之一
CAPSULE_X_CANDIDATES = (151, 270)
CAPSULE_Y = 78


# 跟屏幕底边走的坐标：等比缩放会让它们跑偏。
# 例：chat_input 基准 y=826，iPhone SE（375×667）等比算成 615，
# 但它真实位置是"距底边 70"，即 597 —— 差 18pt，点出去就是框外空白。
# 这几个按"距底边多少"换算：返回一个基准 y，使得出口 scaled 之后正好落在 h-dy。
BOTTOM_ANCHORED = {"chat_input", "chat_return"}


def get(name):
    """按名字取坐标；名字不存在直接报错，避免悄悄点到 (0,0)。"""
    if name not in COORDS:
        raise KeyError("未定义的坐标名：%s（先在 coords.py 里加）" % name)
    x, y = COORDS[name]
    if name in BOTTOM_ANCHORED:
        try:
            import screen
            w, h = screen.size()
            # 同 collect._to_base：只认真实逻辑尺寸，别拿截图尺寸去换算
            if 320 <= w <= 460 and 560 <= h <= 1000 and abs(h - SCREEN_H) > 0.5:
                return x, (h - (SCREEN_H - y)) * SCREEN_H / h
        except Exception:
            pass
    return x, y


def check():
    """校验所有坐标在屏内且无重名近似值；返回问题列表。"""
    problems = []
    seen = {}
    for name, (x, y) in COORDS.items():
        if not (0 <= x <= SCREEN_W and 0 <= y <= SCREEN_H):
            problems.append("%s 越界：%r" % (name, (x, y)))
        if not re.match(r"^[a-z][a-z0-9_]+$", name):
            problems.append("%s 命名不合规" % name)
        if (x, y) in seen:
            problems.append("%s 与 %s 坐标完全相同" % (name, seen[(x, y)]))
        seen[(x, y)] = name
    return problems
