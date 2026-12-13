(function () {
  var path = window.location.pathname || "";
  if (path.indexOf("/nudg") === 0 || path.indexOf("/app") === 0) return;
  if (window.nudgSettings && window.nudgSettings.websiteToken) return;

  fetch("/api/method/nudg.widget_api.get_site_auto_embed_token")
    .then(function (r) { return r.json(); })
    .then(function (res) {
      var token = res && res.message && res.message.website_token;
      if (!token) return;
      window.nudgSettings = { websiteToken: token, baseUrl: window.location.origin };
      var s = document.createElement("script");
      s.src = "/assets/nudg/js/sdk.js";
      s.async = true;
      s.onload = function () {
        try {
          var u = window.frappe && frappe.session && frappe.session.user;
          if (u && u !== "Guest" && window.nudgSDK) {
            window.nudgSDK.setUser(u, {
              name: frappe.session.user_fullname || u,
              email: u.indexOf("@") !== -1 ? u : undefined,
            });
          }
        } catch (e) {}
      };
      document.body.appendChild(s);
    })
    .catch(function () {});
})();
