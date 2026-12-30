/* Dashboard card stack: clicking a card filters the page without a reload,
   so the cards can slide to their new places (CSS transitions, clipped by
   the panel). The links work on their own too -- anything unexpected just
   falls back to loading the page. */
(function () {
  "use strict";
  var stack = document.querySelector(".card-stack");
  if (!stack) return;
  var latest = 0;

  function cardIn(root, id) { return root.querySelector('.stack-card[data-account="' + id + '"]'); }

  function show(url, push) {
    var request = ++latest;
    fetch(url).then(function (r) {
      if (!r.ok || r.redirected) throw new Error("load the page instead");
      return r.text();
    }).then(function (html) {
      if (request !== latest) return;  // a newer click won
      var page = new DOMParser().parseFromString(html, "text/html");
      var cards = Array.prototype.slice.call(stack.children);
      var same = page.querySelectorAll(".stack-card").length === cards.length &&
        cards.every(function (c) { return cardIn(page, c.dataset.account); });
      if (!same) throw new Error("different cards");

      cards.forEach(function (card) {
        var next = cardIn(page, card.dataset.account);
        card.className = next.className;
        card.setAttribute("href", next.getAttribute("href"));
        if (next.hasAttribute("aria-current")) card.setAttribute("aria-current", "true");
        else card.removeAttribute("aria-current");
      });
      document.getElementById("show-all").hidden = page.getElementById("show-all").hidden;
      document.querySelector(".period-bar").replaceWith(page.querySelector(".period-bar"));
      // Keep the Living/Total choice.
      var total = document.getElementById("dash_total").checked;
      document.getElementById("month-view").replaceWith(page.getElementById("month-view"));
      if (total) document.getElementById("dash_total").checked = true;
      if (push) history.pushState(null, "", url);
    }).catch(function () { if (request === latest) location.href = url; });
  }

  document.addEventListener("click", function (ev) {
    var link = ev.target.closest && ev.target.closest(".stack-card, #show-all");
    if (!link || ev.button || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    ev.preventDefault();
    show(link.href, true);
  });
  window.addEventListener("popstate", function () { show(location.href, false); });
})();
