<!-- 倒數計時。計時在使用者的瀏覽器執行，頁面關閉就停止，伺服器不必輪詢 -->
<template>
  <div>
    <div v-if="last_ms" style="padding: 16px; border-radius: 8px; background: #10151c; color: #f5f0e6;">
      <div>距離斷線還有</div>
      <div style="font-size: 40px; font-weight: bold; line-height: 1.4; color: #f2b544;">{{ remainingText(last_ms, last_estimated) }}</div>
      <div v-if="next_ms === last_ms">下一班就是末班車</div>
      <div v-else>下一班車：{{ remainingText(next_ms, next_estimated) }}</div>
    </div>
  </div>
</template>

<script>
module.exports = {
  // app.py 傳進來的值：next_ms、next_estimated、last_ms、last_estimated
  // （發車時間的毫秒數、是否為推估；沒有末班車可倒數時 last_ms 是 null）。
  // 不要用 props 宣告這些名稱：ipyvue 會把值放進 data，宣告後 template 反而讀不到。
  data() {
    return { now: Date.now(), refreshedAt: Date.now() };
  },

  mounted() {
    this.timer = setInterval(() => this.tick(), 1000);
  },

  // Vue 3 的名稱；Vue 2 的 beforeDestroy 在這裡不會執行
  beforeUnmount() {
    clearInterval(this.timer);
  },

  methods: {
    // 每秒更新倒數。每分鐘，或下一班車開走時，請 app.py 重新計算一次
    tick() {
      this.now = Date.now();
      const passed = this.now - this.refreshedAt;
      const busLeft = this.next_ms && this.now > this.next_ms;
      // 手機時鐘可能比伺服器快一點，所以車開走後每 5 秒再確認一次
      if (passed >= 60000 || (busLeft && passed >= 5000)) {
        this.refreshedAt = this.now;
        this.refresh();
      }
    },

    // 把剩餘時間換成文字。不足一分鐘的部分捨去，寧可少算
    remainingText(target, estimated) {
      const minutes = Math.floor((target - this.now) / 60000);
      if (minutes < 0) {
        return "時間已到";
      }
      if (minutes < 1) {
        return "不到 1 分鐘";
      }
      const hours = Math.floor(minutes / 60);
      const prefix = estimated ? "約 " : "";
      const hourText = hours > 0 ? `${hours} 小時 ` : "";
      return `${prefix}${hourText}${minutes % 60} 分`;
    },
  },
};
</script>
