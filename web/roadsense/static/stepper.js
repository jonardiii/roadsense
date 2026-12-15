/* The glass stepper on a number field (.num-field > input + .stepper): up and down, as on a Mac. Pressed and
   held, it keeps counting, slowly at first, then faster. The browser's own small arrows are hidden (style.css);
   the keyboard's up and down arrows still work in the field. */
(function () {
  "use strict";

  function decimals(x) { var s = String(x); var i = s.indexOf("."); return i < 0 ? 0 : s.length - i - 1; }

  // how much one press changes the value: the field's step, or, where any value is allowed (step="any"), one
  // unit of the value's last decimal (10 -> 11, 0.1 -> 0.2, 0.25 -> 0.26)
  function increment(input) {
    var st = input.getAttribute("step");
    if (st && st !== "any" && !isNaN(parseFloat(st))) return parseFloat(st);
    return Math.pow(10, -Math.min(decimals(input.value.trim() || "0"), 3));
  }

  function bump(input, dir) {
    var inc = increment(input);
    var v = parseFloat(input.value);
    var min = input.min !== "" ? parseFloat(input.min) : null, max = input.max !== "" ? parseFloat(input.max) : null;
    if (isNaN(v)) v = min !== null ? min : 0;
    else v += dir * inc;
    if (min !== null && v < min) v = min;
    if (max !== null && v > max) v = max;
    var d = Math.max(decimals(inc), input.getAttribute("step") === "any" ? decimals(input.value.trim() || "0") : 0);
    var text = v.toFixed(Math.min(d, 6));
    if (text === input.value) return false;
    input.value = text;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  }

  var timer = null, held = null;
  function stop() {
    if (timer) clearTimeout(timer);
    timer = null;
    if (held) {
      held.btn.classList.remove("held");
      held.input.dispatchEvent(new Event("change", { bubbles: true }));
      held = null;
    }
  }
  /* Every number field gets its stepper: the field is wrapped (span.num-field) and two buttons are added after it.
     The buttons are not in the tab order (the field's own arrow keys do the same) and are named for screen readers. */
  var UP = '<svg viewBox="0 0 10 10" aria-hidden="true"><path d="M2 6.4 5 3.4l3 3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  var DOWN = '<svg viewBox="0 0 10 10" aria-hidden="true"><path d="M2 3.6 5 6.6l3-3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  function enhance(root) {
    var fields = (root || document).querySelectorAll('input[type="number"]:not([data-no-stepper])');
    for (var i = 0; i < fields.length; i++) {
      var input = fields[i];
      if (input.parentNode && input.parentNode.classList && input.parentNode.classList.contains("num-field")) continue;
      var wrap = document.createElement("span");
      wrap.className = "num-field";
      input.parentNode.insertBefore(wrap, input);
      wrap.appendChild(input);
      var box = document.createElement("span");
      box.className = "stepper";
      var label = input.labels && input.labels[0] ? input.labels[0].cloneNode(true) : null;
      if (label) { var hints = label.querySelectorAll(".hint"); for (var h = 0; h < hints.length; h++) hints[h].remove(); }
      var name = (label ? label.textContent : input.name || "value").replace(/\s+/g, " ").trim();
      [[1, "Increase ", UP], [-1, "Decrease ", DOWN]].forEach(function (b) {
        var btn = document.createElement("button");
        btn.type = "button";
        btn.tabIndex = -1;
        btn.setAttribute("data-step", String(b[0]));
        btn.setAttribute("aria-label", b[1] + name);
        btn.innerHTML = b[2];                    // (a fixed icon)
        box.appendChild(btn);
      });
      wrap.appendChild(box);
    }
  }
  enhance();
  window.roadsenseSteppers = enhance;            // for fields added later

  document.addEventListener("pointerdown", function (e) {
    var b = e.target.closest ? e.target.closest(".stepper button") : null;
    if (!b || e.button) return;
    var input = b.closest(".num-field").querySelector("input");
    if (!input || input.disabled || input.readOnly) return;
    e.preventDefault();                          // the field keeps (or takes) the focus, not the little button
    input.focus({ preventScroll: true });
    var dir = parseInt(b.getAttribute("data-step"), 10) || 1;
    stop();
    held = { btn: b, input: input };
    b.classList.add("held");
    bump(input, dir);
    var wait = 420;                              // held: after a moment it repeats, a little faster each time
    (function again() {
      timer = setTimeout(function () { if (!held) return; bump(input, dir); wait = Math.max(45, wait * 0.72); again(); }, wait);
    })();
  });
  document.addEventListener("pointerup", stop, true);
  document.addEventListener("pointercancel", stop, true);
  window.addEventListener("blur", stop);
})();
