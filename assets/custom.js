// 避免頁面還開著，Solara 卻以為使用者要離開而關閉連線（B-02）。
//
// 在 LINE 裡，LIFF 初始化會導向 liff:// 來通知 LINE；撥打電話會導向 tel:。
// 這些都不會離開頁面，瀏覽器卻會發出 beforeunload。Solara 收到就關閉連線，
// 之後選單可以選，畫面卻不再更新。
//
// 做法：有程式要監聽 beforeunload 時，改成監聽 pagehide，也就是頁面真的離開時。
// Solara 會在自己的程式之前載入這個檔案，檔名固定是 custom.js，不能改名。
(function () {
  const addListener = window.addEventListener;

  window.addEventListener = function (type, listener, options) {
    if (type !== "beforeunload") {
      return addListener.call(window, type, listener, options);
    }
    return addListener.call(window, "pagehide", listener, options);
  };

  // 按上一頁回來時，瀏覽器可能拿出暫存的舊頁面，但它的連線已經關閉，所以重新載入
  addListener.call(window, "pageshow", (event) => {
    if (event.persisted) {
      window.location.reload();
    }
  });
})();
