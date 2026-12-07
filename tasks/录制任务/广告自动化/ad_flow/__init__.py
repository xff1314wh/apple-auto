# -*- coding: utf-8 -*-
"""广告自动化流程包。

分层（依赖只向下，页面模块之间互不 import）：

    log / coords                零依赖
    collect / actions           只依赖 quick / ocr
    pops                        依赖 collect 的 items/nodes
    forms                       表单字段填写库（纯工具）
    common                      跨页面复用：进咨询、填表
    recover                     唯一回链实现
    registry + pages/*          页面插件
    engine                      主循环

入口仍是 tasks/录制任务/广告自动化/广告咨询.py。
"""
