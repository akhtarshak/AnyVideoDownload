// IDM-style floating download button on any page with a <video>
(function () {
  if (window.__avdButton) return;
  window.__avdButton = true;
  const btn = document.createElement('button');
  btn.textContent = '⬇ Download';
  btn.style.cssText = 'position:fixed;top:14px;right:14px;z-index:2147483647;background:#e62117;color:#fff;border:none;border-radius:8px;padding:10px 16px;font:bold 14px Arial;cursor:pointer;box-shadow:0 2px 10px rgba(0,0,0,.45);display:none';
  btn.onclick = () => {
    const v = document.querySelector('video');
    const src = (v && v.currentSrc && !v.currentSrc.startsWith('blob:')) ? v.currentSrc : location.href;
    location.href = 'anyvideodownload://' + encodeURIComponent(src);
  };
  document.documentElement.appendChild(btn);
  setInterval(() => {
    btn.style.display = document.querySelector('video') ? 'block' : 'none';
  }, 1000);
})();
