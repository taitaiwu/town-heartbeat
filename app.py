"""
你的家鄉，今晚幾點斷線？：彰化縣大城、芳苑、竹塘三鄉的末班車 App。

目前是空白頁，用來確認能部署到 Render，並從 LINE 開啟（F-01）。

執行方式（Windows）：py -3.13 -m solara run app.py --no-open
"""

import solara


@solara.component
def Page():
    solara.Title("你的家鄉，今晚幾點斷線？")

    with solara.Column(gap="8px", style={"padding": "24px"}):
        solara.Markdown("# 你的家鄉，今晚幾點斷線？")
        solara.Text("大城、芳苑、竹塘的末班車查詢，製作中。")
