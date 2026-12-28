<!-- 預覽訊息，並用 LINE 傳給家人（F-06）。text 是空字串時不顯示，只先準備好 LIFF。
     可以直接選聊天室時傳卡片，否則傳純文字；預覽的樣子和傳出去的相同 -->
<template>
  <div>
    <div v-if="text">
      <div v-if="can_pick && card" style="max-width: 300px; border: 1px solid #e5e7eb; border-radius: 12px; overflow: hidden; background: white; color: #111827; line-height: 1.5; overflow-wrap: anywhere;">
        <div :style="{ padding: '12px 16px', background: card.color, color: 'white', fontSize: '18px', fontWeight: 700 }">{{ card.title }}</div>
        <div style="padding: 12px 16px;">
          <div v-if="card.route" style="font-size: 14px; color: #5b6472;">{{ card.route }}</div>
          <div v-if="card.clock" style="font-size: 30px; font-weight: 700;">{{ card.clock }}</div>
          <div v-if="card.clock" style="font-size: 12px; color: #5b6472; margin-bottom: 12px;">{{ card.clock_note }}</div>
          <div>{{ card.message }}</div>
        </div>
        <div style="padding: 4px 16px 12px; text-align: center; color: #42659a;">開啟末班車查詢</div>
      </div>
      <div v-else style="padding: 12px 16px; border-radius: 12px; background: #e3f7d9; color: #111827; line-height: 1.6; overflow-wrap: anywhere;">{{ text }}</div>
      <div style="display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px;">
        <button
          v-if="can_pick" type="button" :disabled="sending" @click="share"
          style="min-height: 44px; padding: 8px 20px; border: 0; border-radius: 8px; background: #10151c; color: #f5f0e6; font-weight: 700;"
        >選擇聊天室並傳送</button>
        <a
          v-else :href="shareUrl()" target="_blank" rel="noopener"
          style="min-height: 44px; padding: 10px 20px; border-radius: 8px; background: #10151c; color: #f5f0e6; font-weight: 700; text-decoration: none;"
        >開啟 LINE 傳送</a>
        <button
          type="button" @click="copy"
          style="min-height: 44px; padding: 8px 20px; border: 1px solid #5b6472; border-radius: 8px; background: white; color: #111827;"
        >複製文字</button>
      </div>
      <div v-if="!can_pick" style="margin-top: 8px; font-size: 14px; color: #5b6472;">需要手機的 LINE App。使用電腦時，請複製文字後貼到 LINE。</div>
      <div role="status" style="margin-top: 8px;">{{ status }}</div>
    </div>
  </div>
</template>

<script>
module.exports = {
  // app.py 傳進來的值：liff_ids（開發版與正式版的 LIFF ID）、text（純文字訊息）、
  // card（卡片預覽的文字）、flex（要送出的 LINE 卡片）。
  // 不要用 props 宣告這些名稱，原因見 countdown.vue
  data() {
    return { can_pick: false, sending: false, status: "" };
  },

  watch: {
    // 換了訊息，就清掉上一則的傳送結果
    text() {
      this.status = "";
    },
  },

  mounted() {
    this.prepare();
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

    // 依網址的 channel 參數選擇 LIFF ID。開發版與正式版要用各自的 ID 才能初始化
    getLiffId() {
      const channel = new URLSearchParams(window.location.search).get("channel");
      return channel === "published" ? this.liff_ids.published : this.liff_ids.developing;
    },

    // 初始化 LIFF，並把 liff 物件留在 window，讓頁面上的其他 line_share 共用
    async startLiff() {
      const liff = await this.loadSdk();
      await liff.init({ liffId: this.getLiffId() });
      window.townLiff = liff;
    },

    // 整頁只初始化一次。失敗時不影響查詢，改用一般的 LINE 分享連結
    async prepare() {
      try {
        if (!window.townLiffReady) {
          window.townLiffReady = this.startLiff();
        }
        await window.townLiffReady;
        this.can_pick = window.townLiff.isApiAvailable("shareTargetPicker");
      } catch (error) {
        console.warn("LIFF 無法使用，改用 LINE 分享連結", error);
      }
    },

    // LINE 的分享連結，會開啟 LINE 並帶入文字
    shareUrl() {
      return "https://line.me/R/share?text=" + encodeURIComponent(this.text);
    },

    // 開啟 LINE 的好友與群組清單，由使用者選擇後才送出
    async share() {
      this.sending = true;
      this.status = "";
      try {
        // Vue 會把資料包成 Proxy，先轉成一般物件再交給 LIFF
        const message = JSON.parse(JSON.stringify(this.flex));
        const result = await window.townLiff.shareTargetPicker([message]);
        this.status = result ? "已傳送。" : "沒有傳送。";
      } catch (error) {
        this.can_pick = false;
        this.status = `無法直接傳送（${error.message || error}），請改用「開啟 LINE 傳送」。`;
      }
      this.sending = false;
    },

    async copy() {
      try {
        await navigator.clipboard.writeText(this.text);
        this.status = "已複製，請貼到 LINE 聊天室。";
      } catch (error) {
        this.status = "無法自動複製，請長按上方文字自行複製。";
      }
    },
  },
};
</script>
