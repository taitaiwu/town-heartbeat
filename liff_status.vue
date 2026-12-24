<!-- 載入 LINE 的 LIFF SDK，並顯示初始化結果（F-01 測試用） -->
<template>
  <div style="padding: 12px; border: 1px solid #ccc; border-radius: 8px;">
    <div>LIFF SDK：{{ message }}</div>
    <div v-if="detail" style="font-size: 14px;">{{ detail }}</div>
  </div>
</template>

<script>
module.exports = {
  // liff_id 由 app.py 傳進來
  props: ["liff_id"],

  data() {
    return { message: "載入中…", detail: "" };
  },

  mounted() {
    this.startLiff();
  },

  methods: {
    // 下載 SDK，完成後回傳 liff 物件
    loadSdk() {
      // 常數要寫在函式裡：Solara 只執行 module.exports 的內容，寫在外面會讀不到
      const SDK_URL = "https://static.line-scdn.net/liff/edge/2/sdk.js";

      return new Promise((resolve, reject) => {
        if (window.liff) {
          resolve(window.liff);
          return;
        }

        const script = document.createElement("script");
        script.src = SDK_URL;
        script.onerror = () => reject(new Error("無法下載 LIFF SDK"));
        script.onload = () => {
          if (window.liff) {
            resolve(window.liff);
            return;
          }
          // Solara 頁面使用 RequireJS，這時 SDK 不會建立 window.liff，
          // 而是以 "liff" 這個名稱登記在 RequireJS 裡，要用名稱取出。
          window.requirejs(["liff"], resolve, reject);
        };
        document.head.appendChild(script);
      });
    },

    // 初始化，並把成功或失敗的原因顯示在畫面上
    async startLiff() {
      try {
        const liff = await this.loadSdk();
        if (!liff) {
          throw new Error("SDK 已下載，但找不到 liff 物件");
        }

        await liff.init({ liffId: this.liff_id });

        const place = liff.isInClient() ? "LINE 內" : "一般瀏覽器";
        const canShare = liff.isApiAvailable("shareTargetPicker") ? "可用" : "不可用";
        this.message = "初始化成功";
        this.detail = `開啟位置：${place}；分享功能：${canShare}；SDK 版本：${liff.getVersion()}`;
      } catch (error) {
        this.message = "初始化失敗";
        this.detail = `${error.code || ""} ${error.message || error}`.trim();
      }
    },
  },
};
</script>
