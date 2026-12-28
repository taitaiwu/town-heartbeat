<!--
  有街道底圖的地圖，公車會依 GPS 位置連續移動（F-12）。
  畫面比實際慢 delay_ms 毫秒，才能知道車子接下來開到哪裡；兩次 GPS 位置之間以直線推估。
  動畫只在使用者的瀏覽器計算，不會增加 TDX 的呼叫次數。頁面關閉就停止。
-->
<template>
  <div>
    <div ref="map" class="bus-map" :style="{ height: height + 'px' }"></div>
    <div class="bus-map-clock">{{ clockText }}</div>
  </div>
</template>

<script>
module.exports = {
  // app.py 傳進來的值：
  //   areas、towns  服務範圍與鄉鎮市界（GeoJSON）
  //   stops         站牌，每個是 [緯度, 經度, 站名, 這個時段是否有車]
  //   names         鄉鎮市名稱，每個是 [緯度, 經度, 名稱]，關閉底圖時才顯示
  //   show_base     是否顯示街道底圖
  //   bounds        要顯示的範圍 [[南, 西], [北, 東]]
  //   buses         tracks（每輛車的位置）、server_now、refresh_ms、delay_ms、replay
  //   height、color
  // 和 countdown.vue 一樣，不要用 props 宣告這些名稱
  data() {
    return { clockText: "" };
  },

  mounted() {
    this.closed = false;
    this.startMap();
  },

  // Vue 3 的名稱；Vue 2 的 beforeDestroy 在這裡不會執行
  beforeUnmount() {
    this.closed = true;
    clearInterval(this.moveTimer);
    clearTimeout(this.refreshTimer);
    if (this.sizeObserver) {
      this.sizeObserver.disconnect();
    }
    if (this.map) {
      this.map.remove();
      this.map = null;
    }
  },

  watch: {
    areas() { this.drawAreas(); },
    stops() { this.drawStops(); },
    bounds() { this.fitMap(); },
    show_base() { this.switchBase(); },
    buses() { this.receiveBuses(); },
  },

  methods: {
    // 下載 Leaflet。Solara 頁面使用 RequireJS，所以要透過它載入
    loadLeaflet() {
      const FOLDER = "https://unpkg.com/leaflet@1.9.4/dist/";
      const style = new Promise((resolve, reject) => {
        if (document.getElementById("leaflet-style")) {
          resolve();
          return;
        }
        const link = document.createElement("link");
        link.id = "leaflet-style";
        link.rel = "stylesheet";
        link.href = FOLDER + "leaflet.css";
        link.onload = () => resolve();
        link.onerror = () => {
          link.remove(); // 移除後，下次打開才會重新下載
          reject(new Error("無法下載 Leaflet 樣式"));
        };
        document.head.appendChild(link);
      });
      const script = new Promise((resolve, reject) => {
        window.requirejs.config({ paths: { leaflet: FOLDER + "leaflet" } });
        window.requirejs(["leaflet"], resolve, (error) => {
          window.requirejs.undef("leaflet");
          reject(error);
        });
      });
      const timeout = new Promise((resolve, reject) => {
        setTimeout(() => reject(new Error("下載 Leaflet 逾時")), 10000);
      });
      return Promise.race([Promise.all([style, script]).then((results) => results[1]), timeout]);
    },

    async startMap() {
      try {
        const leaflet = await this.loadLeaflet();
        if (this.closed) {
          return; // 下載完成前使用者就關掉了
        }
        this.L = leaflet;
        this.createMap();
      } catch (error) {
        console.error("公車地圖無法載入", error);
        if (!this.closed) {
          this.failed(); // 請 app.py 改用原本的 Plotly 地圖
        }
      }
    },

    createMap() {
      const L = this.L;
      this.map = L.map(this.$refs.map, { preferCanvas: true, zoomSnap: 0.5 });
      // 鄉鎮市名稱放在站牌上面、公車（600）下面
      this.map.createPane("names").style.zIndex = 550;
      this.baseLayer = L.tileLayer("https://wmts.nlsc.gov.tw/wmts/EMAP/default/GoogleMapsCompatible/{z}/{y}/{x}", {
        maxZoom: 19,
        attribution: '底圖：<a href="https://maps.nlsc.gov.tw/" target="_blank" rel="noopener">內政部國土測繪中心</a>',
      });
      this.nameLayer = this.makeNames();
      this.switchBase();
      this.fitMap();
      L.geoJSON(this.towns, { style: { color: "#555", weight: 1.5, fill: false }, interactive: false }).addTo(this.map);
      this.areaLayer = L.layerGroup().addTo(this.map);
      this.stopLayer = L.layerGroup().addTo(this.map);
      this.drawAreas();
      this.drawStops();

      this.markers = {};
      this.receiveBuses();
      // 每 0.2 秒移動一小步，看起來就是連續的
      this.moveTimer = setInterval(() => this.moveBuses(), 200);
      // 視窗或欄位寬度改變時，請 Leaflet 重新計算大小
      this.sizeObserver = new ResizeObserver(() => this.map && this.map.invalidateSize());
      this.sizeObserver.observe(this.$refs.map);
    },

    // 底圖上已經有地名，所以名稱只在關閉底圖時顯示
    makeNames() {
      const layer = this.L.layerGroup();
      for (const [lat, lon, name] of this.names) {
        const label = this.makeLabel([name]);
        this.L.tooltip([lat, lon], {
          permanent: true, direction: "center", className: "bus-map-name", pane: "names",
        })
          .setContent(label)
          .addTo(layer);
      }
      return layer;
    },

    // 關閉底圖時，瀏覽器也不會再下載圖磚，來源標示會跟著消失
    switchBase() {
      if (!this.map) {
        return;
      }
      if (this.show_base) {
        this.nameLayer.remove();
        this.baseLayer.addTo(this.map);
      } else {
        this.baseLayer.remove();
        this.nameLayer.addTo(this.map);
      }
    },

    fitMap() {
      if (this.map) {
        this.map.fitBounds(this.bounds);
      }
    },

    drawAreas() {
      if (!this.map) {
        return;
      }
      this.areaLayer.clearLayers();
      this.L.geoJSON(this.areas, {
        style: { color: "#e8833a", weight: 1, fillColor: "#e8833a", fillOpacity: 0.25 },
        interactive: false,
      }).addTo(this.areaLayer);
    },

    drawStops() {
      if (!this.map) {
        return;
      }
      this.stopLayer.clearLayers();
      for (const [lat, lon, name, hasBus] of this.stops) {
        const style = { radius: 3, stroke: false, fillOpacity: 0.9, fillColor: hasBus ? "#b5480b" : "#8a8a8a" };
        const label = this.makeLabel([name, hasBus ? "有車的站牌" : "沒有車的站牌"]);
        this.L.circleMarker([lat, lon], style).bindPopup(label).addTo(this.stopLayer);
      }
    },

    // 用文字節點組成說明，站名或路線名稱中的符號就不會被當成 HTML
    makeLabel(lines) {
      const box = document.createElement("div");
      for (const line of lines) {
        const row = document.createElement("div");
        row.textContent = line;
        box.appendChild(row);
      }
      return box;
    },

    // 收到 app.py 的新資料：對時、安排下次更新
    receiveBuses() {
      const buses = this.buses;
      // 伺服器時間沒變，表示只是查詢完成後補上車輛，不必重新對時
      if (buses.server_now !== this.serverNow) {
        this.serverNow = buses.server_now;
        this.clockOffset = buses.server_now - Date.now();
      }
      clearTimeout(this.refreshTimer);
      this.refreshTimer = setTimeout(() => this.refresh(), buses.refresh_ms);
      this.moveBuses();
    },

    // 畫面現在要顯示哪個時刻
    getShownTime() {
      const replay = this.buses.replay;
      if (!replay) {
        return Date.now() + this.clockOffset - this.buses.delay_ms;
      }
      if (this.replayKey !== replay.start) {
        this.replayKey = replay.start;
        this.replayBegan = Date.now();
      }
      // 快照播放完就從頭開始
      const length = Math.max(replay.end - replay.start, 1);
      return replay.start + ((Date.now() - this.replayBegan) % length);
    },

    // 算出某輛車在某個時刻的位置與方向。samples 由舊到新；angle 是 null 表示停著或方向不明
    findPosition(samples, time) {
      const MAX_GAP = 5 * 60 * 1000; // 隔太久才回報，中間的路線無法推估
      const last = samples[samples.length - 1];
      if (time <= samples[0].time) {
        return { lat: samples[0].lat, lon: samples[0].lon, angle: samples[0].azimuth, sample: samples[0] };
      }
      if (time >= last.time) {
        return { lat: last.lat, lon: last.lon, angle: last.azimuth, sample: last };
      }
      const index = samples.findIndex((sample) => sample.time > time);
      const from = samples[index - 1];
      const to = samples[index];
      if (to.time - from.time > MAX_GAP) {
        return { lat: from.lat, lon: from.lon, angle: from.azimuth, sample: from };
      }
      const part = (time - from.time) / (to.time - from.time);
      const north = to.lat - from.lat;
      const east = (to.lon - from.lon) * Math.cos((from.lat * Math.PI) / 180);
      // 移動不到約 20 公尺，可能只是 GPS 誤差，不畫成行駛中
      const isMoving = Math.hypot(north, east) > 0.0002;
      return {
        lat: from.lat + north * part,
        lon: from.lon + (to.lon - from.lon) * part,
        angle: isMoving ? (Math.atan2(east, north) * 180) / Math.PI : null,
        sample: from,
      };
    },

    // 箭頭朝上，再依方向旋轉；沒有方向時畫圓點
    makeIcon(angle) {
      const shape = angle === null
        ? '<circle cx="14" cy="14" r="7"/>'
        : `<path d="M14 2 L24 25 L14 19 L4 25 Z" transform="rotate(${Math.round(angle)} 14 14)"/>`;
      return this.L.divIcon({
        className: "bus-map-icon",
        iconSize: [28, 28],
        html: `<svg width="28" height="28" fill="${this.color}" stroke="white" stroke-width="2">${shape}</svg>`,
      });
    },

    // 把每輛車放到這個時刻的位置，並移除不再顯示的車
    moveBuses() {
      if (!this.map) {
        return;
      }
      const MAX_AGE = 5 * 60 * 1000; // 和 live.py 的 MAX_POSITION_AGE 相同
      const time = this.getShownTime();
      const shown = new Set();
      for (const track of this.buses.tracks) {
        const samples = track.samples;
        if (time - samples[samples.length - 1].time > MAX_AGE) {
          continue;
        }
        // 快照中途才出現的車，等到它第一次回報前 1 分鐘內才畫
        if (this.buses.replay && samples[0].time - time > 60000) {
          continue;
        }
        shown.add(track.plate);
        this.moveBus(track, this.findPosition(samples, time));
      }
      for (const plate of Object.keys(this.markers)) {
        if (!shown.has(plate)) {
          this.markers[plate].remove();
          delete this.markers[plate];
        }
      }
      this.showClock(time);
    },

    moveBus(track, position) {
      const point = [position.lat, position.lon];
      let marker = this.markers[track.plate];
      if (!marker) {
        marker = this.L.marker(point, { icon: this.makeIcon(position.angle), keyboard: false });
        marker.shownAngle = position.angle;
        marker.bindPopup("").addTo(this.map);
        this.markers[track.plate] = marker;
      }
      marker.setLatLng(point);
      // 方向改變才換圖示，否則每次重畫會讓使用者點不到
      if (marker.shownAngle !== position.angle) {
        marker.shownAngle = position.angle;
        marker.setIcon(this.makeIcon(position.angle));
      }
      const report = `上一次回報位置：${this.formatClock(position.sample.time)}`;
      if (marker.shownText !== track.name + report) {
        marker.shownText = track.name + report;
        marker.setPopupContent(this.makeLabel([track.name, report]));
      }
    },

    // 一律用臺灣時間，不受使用者裝置的時區影響
    formatClock(milliseconds) {
      return new Date(milliseconds).toLocaleTimeString("zh-TW", { timeZone: "Asia/Taipei", hour12: false });
    },

    showClock(time) {
      const prefix = this.buses.replay ? "快照播放中，當時時間" : "畫面時間";
      const text = `${prefix} ${this.formatClock(time)}`;
      if (this.clockText !== text) {
        this.clockText = text;
      }
    },
  },
};
</script>

<style id="bus-map-style">
/* 建立自己的圖層順序，地圖才不會蓋住下拉選單 */
.bus-map.leaflet-container { background: white; }
/* 白邊讓文字疊在橘色範圍上也看得清楚；前面加 .bus-map 才能蓋過 Leaflet 的樣式 */
.bus-map .bus-map-name {
  background: none; border: none; box-shadow: none; padding: 0; color: #222; font-size: 12px; font-weight: 700;
  text-shadow: -1px -1px 2px white, 1px -1px 2px white, -1px 1px 2px white, 1px 1px 2px white, 0 0 4px white;
}
.bus-map { width: 100%; z-index: 0; isolation: isolate; border-radius: 8px; }
.bus-map-icon { background: none; border: none; }
.bus-map-clock { margin-top: 6px; font-weight: 700; font-variant-numeric: tabular-nums; min-height: 24px; }
</style>
