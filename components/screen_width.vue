<!-- 把瀏覽器的寬度告訴 app.py，畫面上不顯示任何東西 -->
<template>
  <div style="display: none;"></div>
</template>

<script>
module.exports = {
  mounted() {
    this.width = window.innerWidth;
    this.loaded(this.width);
    window.addEventListener("resize", this.wait);
  },

  beforeUnmount() {
    window.removeEventListener("resize", this.wait);
    clearTimeout(this.timer);
  },

  methods: {
    // 拖曳視窗時會連續觸發，等停下來 0.3 秒才通知一次
    wait() {
      clearTimeout(this.timer);
      this.timer = setTimeout(() => this.report(), 300);
    },

    // 手機捲動時網址列會收起，只有高度改變，不必通知
    report() {
      if (window.innerWidth !== this.width) {
        this.width = window.innerWidth;
        this.resized(this.width);
      }
    },
  },
};
</script>
