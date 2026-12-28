<!-- 快到站時震動，並用整個畫面提醒（F-17）。公車上需要安靜，所以不發出聲音。
     計時在使用者的瀏覽器執行，頁面關閉就停止，伺服器不必輪詢 -->
<template>
  <div>
    <div
      v-if="open" role="alertdialog" aria-live="assertive"
      style="position: fixed; top: 0; right: 0; bottom: 0; left: 0; z-index: 3000; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 32px; padding: 24px; background: #f2b544; color: #10151c; text-align: center;"
    >
      <div style="font-size: 36px; font-weight: 700; line-height: 1.4; overflow-wrap: anywhere;">{{ message }}</div>
      <button
        type="button" @click="open = false"
        style="min-height: 56px; padding: 12px 40px; border: 0; border-radius: 8px; background: #10151c; color: #f5f0e6; font-size: 20px; font-weight: 700;"
      >知道了</button>
    </div>
    <button
      v-if="can_vibrate" type="button" @click="vibrate"
      style="min-height: 44px; margin-bottom: 8px; padding: 8px 20px; border: 1px solid #5b6472; border-radius: 8px; background: white; color: #111827;"
    >試一下震動</button>
    <div style="font-size: 14px; color: #5b6472;">
      {{ can_vibrate ? "提醒時會震動並顯示大字，不會發出聲音。" : "這個瀏覽器不能震動，提醒時只會顯示大字，不會發出聲音，請留意畫面。" }}
      {{ awake ? "提醒期間螢幕會保持開啟。" : "螢幕可能會自動關閉，請留意。" }}請不要關閉頁面或切換到其他 App，否則收不到提醒。
    </div>
  </div>
</template>

<script>
module.exports = {
  // app.py 傳進來的值：alert（"" 是還沒到，其他文字代表要提醒）、message（提醒的大字）、
  // timer（id 與 ms，過 ms 毫秒後請 app.py 更新；id 每次更新都會改變，才會重新計時）。
  // 不要用 props 宣告這些名稱，原因見 countdown.vue
  data() {
    return { awake: false, open: false, can_vibrate: Boolean(navigator.vibrate) };
  },

  watch: {
    alert(value) {
      this.open = Boolean(value);
      if (value) {
        this.vibrate();
      }
    },
    timer() {
      this.startTimer();
    },
  },

  mounted() {
    this.onVisible = () => this.keepAwake();
    document.addEventListener("visibilitychange", this.onVisible);
    this.startTimer();
    this.keepAwake();
  },

  // Vue 3 的名稱；Vue 2 的 beforeDestroy 在這裡不會執行
  beforeUnmount() {
    this.closed = true;
    clearTimeout(this.refreshTimer);
    document.removeEventListener("visibilitychange", this.onVisible);
    if (this.lock) {
      this.lock.release();
    }
  },

  methods: {
    startTimer() {
      clearTimeout(this.refreshTimer);
      this.refreshTimer = setTimeout(() => this.refresh(), this.timer.ms);
    },

    // 請瀏覽器不要關閉螢幕。切換到其他 App 後會失效，回到頁面時要再要求一次
    async keepAwake() {
      if (!navigator.wakeLock || document.visibilityState !== "visible") {
        return;
      }
      try {
        const lock = await navigator.wakeLock.request("screen");
        // 等待期間使用者可能已關閉提醒
        if (this.closed) {
          lock.release();
          return;
        }
        this.lock = lock;
        this.awake = true;
        lock.addEventListener("release", () => {
          this.awake = false;
        });
      } catch (error) {
        console.warn("無法讓螢幕保持開啟", error);
      }
    },

    // 手機不支援震動時，仍有整個畫面的提醒
    vibrate() {
      if (navigator.vibrate) {
        navigator.vibrate([400, 200, 400, 200, 400]);
      }
    },
  },
};
</script>
