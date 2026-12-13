(function () {
  if (window.nudgSDK) return;

  var settings = window.nudgSettings || {};
  var token = settings.websiteToken || "";
  if (!token) return;

  var currentScript = document.currentScript;
  var baseUrl = (settings.baseUrl || "").replace(/\/+$/, "");
  if (!baseUrl && currentScript && currentScript.src) {
    try {
      baseUrl = new URL(currentScript.src).origin;
    } catch (e) {
      baseUrl = window.location.origin;
    }
  }
  if (!baseUrl) baseUrl = window.location.origin;

  baseUrl = new URL(baseUrl, window.location.href).origin;

  var isOpen = false;
  var iframeReady = false;
  var pendingUser = settings.user || null;
  var unreadCount = 0;
  var side = settings.side === "left" ? "left" : "right";
  var bottomPx = typeof settings.bottom === "number" ? settings.bottom : 20;
  var colorCacheKey = "nudg_color_" + token;
  var cachedColor = "";
  try { cachedColor = localStorage.getItem(colorCacheKey) || ""; } catch (e) {}
  var brandColor = settings.color || cachedColor || "#16a34a";
  var hasInitialColor = !!(settings.color || cachedColor);

  function hasCornerOverlap() {
    try {
      var nodes = document.querySelectorAll("a, button, div");
      for (var i = 0; i < Math.min(nodes.length, 300); i++) {
        var el = nodes[i];
        if (el.id === "nudg-widget-holder" || el.id === "nudg-widget-frame") continue;
        var st = window.getComputedStyle(el);
        if (st.position !== "fixed") continue;
        var rect = el.getBoundingClientRect();
        if (rect.width > 0 && rect.width < 120 && rect.height > 0 && rect.height < 120) {
          var nearBottom = window.innerHeight - rect.bottom < 90;
          var nearSide = side === "right" ? window.innerWidth - rect.right < 90 : rect.left < 90;
          if (nearBottom && nearSide) return true;
        }
      }
    } catch (e) {}
    return false;
  }

  var chatSvg =
    '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>';
  var closeSvg =
    '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>';

  var iframe = document.createElement("iframe");
  iframe.id = "nudg-widget-frame";
  iframe.src = baseUrl + "/nudg-widget?token=" + encodeURIComponent(token);
  iframe.title = "Nudg Live Chat";
  iframe.style.cssText =
    "display:none;position:fixed;bottom:" +
    (bottomPx + 68) +
    "px;" +
    side +
    ":20px;width:370px;max-width:calc(100vw - 40px);height:540px;max-height:calc(100vh - 110px);" +
    "border:none;border-radius:16px;box-shadow:0 16px 48px rgba(15,23,42,0.22);background:#fff;z-index:2147483001;";

  var holder = document.createElement("div");
  holder.id = "nudg-widget-holder";
  holder.style.cssText =
    "position:fixed;bottom:" +
    bottomPx +
    "px;" +
    side +
    ":20px;z-index:2147483000;font-family:system-ui,-apple-system,sans-serif;display:flex;align-items:center;gap:10px;" +
    (side === "left" ? "flex-direction:row-reverse;" : "flex-direction:row;");

  var tooltip = document.createElement("div");
  tooltip.style.cssText =
    "opacity:0;pointer-events:none;transform:translateY(4px);transition:opacity .18s ease,transform .18s ease;" +
    "padding:8px 14px;background:#0f172a;color:#fff;font-size:13px;font-weight:500;border-radius:10px;" +
    "box-shadow:0 8px 24px rgba(15,23,42,0.18);white-space:nowrap;max-width:240px;overflow:hidden;text-overflow:ellipsis;";
  tooltip.textContent = settings.greeting || "Need help? Chat with us";

  var btn = document.createElement("button");
  btn.type = "button";
  btn.setAttribute("aria-label", "Open chat");
  btn.style.cssText =
    "position:relative;width:54px;height:54px;border-radius:9999px;border:none;cursor:pointer;display:flex;" +
    "align-items:center;justify-content:center;background:" +
    brandColor +
    ";color:#fff;box-shadow:0 8px 24px rgba(15,23,42,0.22);transition:opacity .15s ease,transform .15s ease,box-shadow .15s ease;" +
    (hasInitialColor ? "opacity:1;" : "opacity:0;pointer-events:none;");
  btn.innerHTML = chatSvg;

  var badge = document.createElement("span");
  badge.style.cssText =
    "display:none;position:absolute;top:-4px;right:-4px;min-width:20px;height:20px;padding:0 5px;" +
    "border-radius:9999px;background:#ef4444;color:#fff;font-size:11px;font-weight:700;" +
    "line-height:20px;text-align:center;box-shadow:0 2px 6px rgba(0,0,0,0.28);pointer-events:none;";
  btn.appendChild(badge);

  function showTooltip(show, customText) {
    if (isOpen) show = false;
    if (customText) tooltip.textContent = customText;
    else tooltip.textContent = settings.greeting || "Need help? Chat with us";
    tooltip.style.opacity = show ? "1" : "0";
    tooltip.style.transform = show ? "translateY(0)" : "translateY(4px)";
  }

  function renderBadge(count) {
    unreadCount = Math.max(0, Number(count || 0));
    if (!unreadCount || isOpen) {
      badge.style.display = "none";
      badge.textContent = "";
      return;
    }
    badge.style.display = "block";
    badge.textContent = unreadCount > 9 ? "9+" : String(unreadCount);
  }

  function setOpen(next) {
    isOpen = !!next;
    iframe.style.display = isOpen ? "block" : "none";
    btn.innerHTML = isOpen ? closeSvg : chatSvg;
    btn.appendChild(badge);
    btn.setAttribute("aria-label", isOpen ? "Close chat" : "Open chat");
    if (isOpen) {
      showTooltip(false);
      renderBadge(0);
      iframe.contentWindow && iframe.contentWindow.postMessage({ type: "nudg:opened" }, baseUrl);
    } else {
      iframe.contentWindow && iframe.contentWindow.postMessage({ type: "nudg:closed" }, baseUrl);
    }
  }

  btn.addEventListener("mouseenter", function () {
    btn.style.transform = "scale(1.05)";
    if (!isOpen) showTooltip(true);
  });
  btn.addEventListener("mouseleave", function () {
    btn.style.transform = "scale(1)";
    if (!unreadCount) showTooltip(false);
  });
  btn.addEventListener("focus", function () {
    if (!isOpen) showTooltip(true);
  });
  btn.addEventListener("blur", function () {
    if (!unreadCount) showTooltip(false);
  });
  btn.addEventListener("click", function () {
    setOpen(!isOpen);
  });

  window.addEventListener("message", function (event) {
    if (event.origin !== baseUrl || event.source !== iframe.contentWindow) return;
    var data = event.data || {};
    if (data.type === "nudg:close") setOpen(false);
    if (data.type === "nudg:theme" && data.color) {
      brandColor = data.color;
      btn.style.background = brandColor;
      btn.style.opacity = "1";
      btn.style.pointerEvents = "auto";
      try { localStorage.setItem(colorCacheKey, brandColor); } catch (e) {}
      iframeReady = true;
      if (!pendingUser) {
        try {
          var fu = window.frappe && window.frappe.session && window.frappe.session.user;
          if (fu && fu !== "Guest") {
            pendingUser = {
              type: "nudg:setUser",
              identifier: fu,
              payload: {
                name: window.frappe.session.user_fullname || fu,
                email: fu.indexOf("@") !== -1 ? fu : undefined,
              },
            };
          }
        } catch (e) {}
      }
      if (pendingUser && iframe.contentWindow) {
        iframe.contentWindow.postMessage(pendingUser, baseUrl);
        pendingUser = null;
      }
    }
    if (data.type === "nudg:unread") {
      renderBadge(data.count);
      if (!isOpen && Number(data.count || 0) > 0 && data.preview) {
        showTooltip(true, data.preview);
      } else if (Number(data.count || 0) === 0) {
        showTooltip(false);
      }
    }
  });

  holder.appendChild(tooltip);
  holder.appendChild(btn);

  function mount() {
    if (typeof settings.bottom !== "number" && hasCornerOverlap()) {
      bottomPx = 92;
      holder.style.bottom = bottomPx + "px";
      iframe.style.bottom = bottomPx + 68 + "px";
    }
    document.body.appendChild(iframe);
    document.body.appendChild(holder);
  }
  if (document.body) mount();
  else document.addEventListener("DOMContentLoaded", mount);

  window.nudgSDK = {
    open: function () { setOpen(true); },
    close: function () { setOpen(false); },
    toggle: function () { setOpen(!isOpen); },
    setUser: function (identifier, payload) {
      var msg = { type: "nudg:setUser", identifier: identifier, payload: payload || {} };
      if (iframeReady && iframe.contentWindow) {
        iframe.contentWindow.postMessage(msg, baseUrl);
      } else {
        pendingUser = msg;
      }
    },
  };
})();
