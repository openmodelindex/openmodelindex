// omi-web: optional copy buttons and small comforts for the row download menus. Everything works without this
// script: the menus are native <details> elements that open and close with a click, Enter or Space.
(function () {
  // Row menus: Escape closes the open menu and returns focus to its button; a click elsewhere closes open menus.
  var menus = document.querySelectorAll("details.getmenu");
  if (menus.length) {
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape") { return; }
      for (var i = 0; i < menus.length; i++) {
        if (menus[i].open) {
          menus[i].open = false;
          if (menus[i].contains(document.activeElement) || document.activeElement === document.body) {
            menus[i].querySelector("summary").focus();
          }
        }
      }
    });
    document.addEventListener("click", function (e) {
      for (var i = 0; i < menus.length; i++) {
        if (menus[i].open && !menus[i].contains(e.target)) { menus[i].open = false; }
      }
    });
  }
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
