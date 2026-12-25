# 部署到 Render 用的映像檔設定
# 本機測試：
#   docker build -t town-heartbeat .
#   docker run --rm -p 10000:10000 town-heartbeat
#   再用瀏覽器開啟 http://localhost:10000

# 與本機開發相同的 Python 3.13；slim 是精簡版，映像檔較小
FROM python:3.13-slim

# 讓 print 與錯誤訊息立刻出現在 Render 的 Logs
ENV PYTHONUNBUFFERED=1

# 關閉 Solara 右下角的浮水印，避免在手機上遮住車班卡片的文字
ENV SOLARA_THEME_SHOW_BANNER=false

WORKDIR /app

# 先安裝套件再複製程式：只改程式時，Docker 可以沿用已裝好的套件，不必重裝
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 複製其餘檔案（.dockerignore 列出的除外）
COPY . .

# Render 會用環境變數 PORT 指定連接埠；本機沒有設定時使用 10000
ENV PORT=10000
EXPOSE 10000

# 用 sh -c 才能讀到 $PORT；exec 讓 Solara 直接收到 Render 的停止訊號
CMD ["sh", "-c", "exec solara run app.py --host=0.0.0.0 --port=$PORT --production"]
