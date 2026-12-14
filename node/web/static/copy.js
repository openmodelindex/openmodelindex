// omi-web: optional copy buttons and small comforts for the result rows. Everything works without this script:
// the row menus are native <details> elements that open and close with a click, Enter or Space, and the Get column
// header always links to the download help.
(function () {
  var menus = document.querySelectorAll("details.getmenu");
  function openMenus() {
    var out = [];
    for (var i = 0; i < menus.length; i++) { if (menus[i].open) { out.push(menus[i]); } }
    return out;
  }
  if (menus.length) {
    // Escape closes the open menu and returns focus to its button.
    document.addEventListener("keydown", function (e) {
      swallow = false;
      if (e.key !== "Escape") { return; }
      var open = openMenus();
      for (var i = 0; i < open.length; i++) {
        open[i].open = false;
        if (open[i].contains(document.activeElement) || document.activeElement === document.body) {
          open[i].querySelector("summary").focus();
        }
      }
    });
    // A press outside an open menu only closes it: the click that follows does not activate what is underneath.
    var swallow = false;
    document.addEventListener("pointerdown", function (e) {
      swallow = false;
      var open = openMenus();
      for (var i = 0; i < open.length; i++) {
        if (!open[i].contains(e.target)) { open[i].open = false; swallow = true; }
      }
    }, true);
    document.addEventListener("click", function (e) {
      if (swallow) {
        swallow = false;
        e.preventDefault();
        e.stopPropagation();
      }
    }, true);
  }
  // After a magnet link in a result row is clicked, a short line in that row explains what to do when nothing
  // happened (no BitTorrent app set up). No page load, no navigation change.
  document.addEventListener("click", function (e) {
    if (e.defaultPrevented || !e.target.closest) { return; }
    var a = e.target.closest("a[href^='magnet:']");
    var cell = a && a.closest("td.getvia");
    if (!cell || cell.querySelector(".maghint")) { return; }
    var p = document.createElement("span");
    p.className = "maghint";
    p.setAttribute("role", "status");
    p.appendChild(document.createTextNode("Nothing happened? You need a BitTorrent app: "));
    var help = document.createElement("a");
    help.href = "/help/download#magnet";
    help.textContent = "How to download";
    p.appendChild(help);
    cell.appendChild(p);
  });
  if (!navigator.clipboard) { return; }
  var buttons = document.querySelectorAll("button.copy[data-copy]");
  for (var j = 0; j < buttons.length; j++) {
    buttons[j].hidden = false;
    buttons[j].addEventListener("click", function (e) {
      var b = e.currentTarget;
      navigator.clipboard.writeText(b.getAttribute("data-copy")).then(function () {
        b.textContent = "Copied";
        setTimeout(function () { b.textContent = "Copy"; }, 1500);
      }, function () { b.textContent = "Copy failed"; });
    });
  }
})();
