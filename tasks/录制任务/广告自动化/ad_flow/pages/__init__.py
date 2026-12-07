# -*- coding: utf-8 -*-
"""页面插件：一个页面一个文件。

每个文件导出三样东西，别的什么都可以私有：

    NAME   = "goods"                              # 必须等于文件名
    match(frame, ad) -> bool                      # 这一帧是不是我
    act(frame, ad)   -> "next"|"advanced"|"done"|"fail"

frame 是 collect.frame() 的返回：{"items","nodes","ocr","src","bundle","platform"}
ad    是一条广告的账本（engine.new_ad 建的那个）

铁律：
    1. 页面之间不许互相 import。公共逻辑放 ad_flow/common.py。
    2. 页面不许调 recover，也不许自己记账，搞不定就 return "fail"。
    3. 页面不许假设"点完之后会到哪个页面"，点完一律 return "advanced"，
       下一帧由 registry 重新认。
    4. 只有动作真的成功了才置 ad 里的里程碑（consult_done / form_done 等）。
"""
