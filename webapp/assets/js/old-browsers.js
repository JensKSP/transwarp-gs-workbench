// What Chrome 49 and Firefox 52, the last browsers for Windows XP, lack but the Workbench uses.
// Only browsers that need it load this file. Keep it in ES5, because nothing converts it.
(function (window) {
  "use strict";

  var document = window.document;

  function define(target, name, value) {
    if (!target || name in target) return;
    Object.defineProperty(target, name, { value: value, configurable: true, writable: true });
  }

  define(window, "globalThis", window);

  // Language library
  define(Array.prototype, "flat", function (depth) {
    var rest = depth === undefined ? 1 : Number(depth);
    return this.reduce(function (all, item) {
      return all.concat(Array.isArray(item) && rest > 1 ? item.flat(rest - 1) : item);
    }, []);
  });
  define(Array.prototype, "flatMap", function (change, self) {
    return this.map(change, self).flat();
  });
  define(Object, "entries", function (object) {
    return Object.keys(object).map(function (key) {
      return [key, object[key]];
    });
  });
  define(Object, "values", function (object) {
    return Object.keys(object).map(function (key) {
      return object[key];
    });
  });
  define(Object, "getOwnPropertyDescriptors", function (object) {
    var result = {};
    Object.getOwnPropertyNames(object).forEach(function (name) {
      result[name] = Object.getOwnPropertyDescriptor(object, name);
    });
    return result;
  });
  define(Object, "fromEntries", function (entries) {
    var result = {};
    Array.from(entries).forEach(function (entry) {
      result[entry[0]] = entry[1];
    });
    return result;
  });
  function pad(text, length, fill) {
    var missing = Math.max(0, length - text.length);
    var filler = fill === undefined ? " " : String(fill);
    return filler ? filler.repeat(Math.ceil(missing / filler.length)).slice(0, missing) : "";
  }
  define(String.prototype, "padStart", function (length, fill) {
    return pad(String(this), length, fill) + this;
  });
  define(String.prototype, "padEnd", function (length, fill) {
    return this + pad(String(this), length, fill);
  });
  define(Promise.prototype, "finally", function (done) {
    return this.then(
      function (value) {
        return Promise.resolve(done()).then(function () {
          return value;
        });
      },
      function (error) {
        return Promise.resolve(done()).then(function () {
          throw error;
        });
      }
    );
  });

  // Lists of elements
  [window.NodeList, window.HTMLCollection, window.DOMTokenList].forEach(function (List) {
    if (!List) return;
    define(List.prototype, Symbol.iterator, Array.prototype[Symbol.iterator]);
    if (List !== window.HTMLCollection) define(List.prototype, "forEach", Array.prototype.forEach);
  });

  // Changing the page
  function fragmentOf(nodes) {
    var fragment = document.createDocumentFragment();
    Array.from(nodes).forEach(function (node) {
      var isNode = node instanceof window.Node;
      fragment.appendChild(isNode ? node : document.createTextNode(String(node)));
    });
    return fragment;
  }
  [window.Element, window.Document, window.DocumentFragment].forEach(function (Parent) {
    define(Parent.prototype, "append", function () {
      this.appendChild(fragmentOf(arguments));
    });
    define(Parent.prototype, "prepend", function () {
      this.insertBefore(fragmentOf(arguments), this.firstChild);
    });
    define(Parent.prototype, "replaceChildren", function () {
      var added = fragmentOf(arguments);
      while (this.lastChild) this.removeChild(this.lastChild);
      this.appendChild(added);
    });
  });
  define(window.Element.prototype, "toggleAttribute", function (name, force) {
    var isOn = force === undefined ? !this.hasAttribute(name) : Boolean(force);
    if (isOn) this.setAttribute(name, "");
    else this.removeAttribute(name);
    return isOn;
  });
  if (!("dataset" in window.SVGElement.prototype)) {
    Object.defineProperty(window.SVGElement.prototype, "dataset", {
      configurable: true,
      get: function () {
        var element = this;
        function attribute(name) {
          return "data-" + String(name).replace(/[A-Z]/g, "-$&").toLowerCase();
        }
        return new window.Proxy({}, {
          get: function (_target, name) {
            var value = typeof name === "string" ? element.getAttribute(attribute(name)) : null;
            return value === null ? undefined : value;
          },
          has: function (_target, name) {
            return element.hasAttribute(attribute(name));
          },
          set: function (_target, name, value) {
            element.setAttribute(attribute(name), value);
            return true;
          },
        });
      },
    });
  }

  // Drawings used to name their pictures and icons with "xlink:href" only.
  var SVG = "http://www.w3.org/2000/svg";
  var XLINK = "http://www.w3.org/1999/xlink";
  var probe = document.createElementNS(SVG, "use");
  probe.setAttribute("href", "#probe");
  if (!probe.href || probe.href.baseVal !== "#probe") {
    var setAttribute = window.SVGElement.prototype.setAttribute;
    window.SVGElement.prototype.setAttribute = function (name, value) {
      setAttribute.call(this, name, value);
      if (name === "href") this.setAttributeNS(XLINK, "xlink:href", value);
    };
    document.addEventListener("DOMContentLoaded", function () {
      Array.from(document.querySelectorAll("use[href]")).forEach(function (icon) {
        icon.setAttributeNS(XLINK, "xlink:href", icon.getAttribute("href"));
      });
    });
  }

  // Scrolling has to leave room for the header, and only newer browsers can center an element.
  if (!window.CSS.supports("scroll-margin-top", "0")) {
    var scrollToTop = window.Element.prototype.scrollIntoView;
    window.Element.prototype.scrollIntoView = function (options) {
      scrollToTop.call(this, true);
      var box = this.getBoundingClientRect();
      var room = document.querySelector("header").getBoundingClientRect().height + 8;
      if (options && options.block === "center") {
        room = Math.max(room, (window.innerHeight - box.height) / 2);
      }
      window.scrollBy(0, box.top - room);
    };
  }

  // Keyboard
  if (!("key" in window.KeyboardEvent.prototype)) {
    var keys = { 9: "Tab", 13: "Enter", 27: "Escape", 32: " ", 37: "ArrowLeft", 38: "ArrowUp" };
    keys[39] = "ArrowRight";
    keys[40] = "ArrowDown";
    Object.defineProperty(window.KeyboardEvent.prototype, "key", {
      configurable: true,
      get: function () {
        return keys[this.keyCode] || "Unidentified";
      },
    });
  }

  // The mouse takes the part of the pointer, which moves and selects in the three viewers.
  if (!window.PointerEvent) {
    var captured = null;
    var sendPointer = function (type, event, target, bubbles) {
      var pointer = new window.MouseEvent(type, {
        bubbles: bubbles,
        cancelable: true,
        view: window,
        clientX: event.clientX,
        clientY: event.clientY,
        screenX: event.screenX,
        screenY: event.screenY,
        ctrlKey: event.ctrlKey,
        shiftKey: event.shiftKey,
        altKey: event.altKey,
        metaKey: event.metaKey,
        button: event.button,
        buttons: event.buttons,
        relatedTarget: event.relatedTarget,
      });
      Object.defineProperty(pointer, "pointerId", { value: 1 });
      Object.defineProperty(pointer, "pointerType", { value: "mouse" });
      Object.defineProperty(pointer, "isPrimary", { value: true });
      if (!target.dispatchEvent(pointer)) event.preventDefault();
    };
    define(window.Element.prototype, "setPointerCapture", function () {
      captured = this;
    });
    define(window.Element.prototype, "hasPointerCapture", function () {
      return captured === this;
    });
    define(window.Element.prototype, "releasePointerCapture", function () {
      if (captured === this) captured = null;
    });
    var targetOf = function (event) {
      if (captured && document.documentElement.contains(captured)) return captured;
      return event.target.dispatchEvent ? event.target : document;
    };
    document.addEventListener("mousedown", function (event) {
      sendPointer("pointerdown", event, targetOf(event), true);
    }, true);
    document.addEventListener("mousemove", function (event) {
      sendPointer("pointermove", event, targetOf(event), true);
    }, true);
    document.addEventListener("mouseup", function (event) {
      sendPointer("pointerup", event, targetOf(event), true);
      captured = null;
    }, true);
    document.addEventListener("mouseout", function (event) {
      if (captured) return;
      var left = event.target;
      while (left && left !== document && !left.contains(event.relatedTarget)) {
        sendPointer("pointerleave", event, left, false);
        left = left.parentNode;
      }
    }, true);
  }

  // Sizes
  if (!window.ResizeObserver) {
    window.ResizeObserver = function (report) {
      var watched = [];
      var observer = this;
      function check() {
        var changed = watched.filter(function (entry) {
          var box = entry.target.getBoundingClientRect();
          var isSame = entry.width === box.width && entry.height === box.height;
          entry.width = box.width;
          entry.height = box.height;
          entry.contentRect = box;
          return !isSame;
        });
        if (changed.length) report(changed, observer);
      }
      this.observe = function (target) {
        watched.push({ target: target });
        window.requestAnimationFrame(check);
      };
      this.unobserve = function (target) {
        watched = watched.filter(function (entry) {
          return entry.target !== target;
        });
      };
      this.disconnect = function () {
        watched = [];
      };
      window.addEventListener("resize", check);
      window.setInterval(function () {
        if (watched.length && !document.hidden) check();
      }, 500);
    };
  }

  // Dialogs
  if (window.HTMLDialogElement) {
    // Early dialogs leave the keyboard nowhere when they close.
    var dialog = window.HTMLDialogElement.prototype;
    var showModal = dialog.showModal;
    var close = dialog.close;
    var returnFocus = function (event) {
      var before = event.target.focusBefore;
      var now = document.activeElement;
      // For a moment, a button inside the closed dialog still counts as focused.
      var isLost = !now || now === document.body || event.target.contains(now);
      if (before && isLost) before.focus();
      event.target.focusBefore = null;
    };
    dialog.showModal = function () {
      this.focusBefore = document.activeElement;
      this.addEventListener("close", returnFocus);
      showModal.call(this);
    };
    dialog.close = function (result) {
      if (result === undefined) close.call(this);
      else close.call(this, result);
      returnFocus({ target: this });
    };
  } else {
    var opened = null;
    var backdrop = document.createElement("div");
    backdrop.className = "dialog-backdrop";
    var dialogs = window.HTMLElement.prototype;
    define(dialogs, "showModal", function () {
      opened = { dialog: this, focus: document.activeElement };
      this.setAttribute("open", "");
      this.setAttribute("role", "dialog");
      this.parentNode.insertBefore(backdrop, this);
      var button = this.querySelector("button");
      if (button) button.focus();
    });
    define(dialogs, "close", function () {
      if (!opened || opened.dialog !== this) return;
      var before = opened.focus;
      opened = null;
      this.removeAttribute("open");
      backdrop.parentNode.removeChild(backdrop);
      if (before && before.focus) before.focus();
      this.dispatchEvent(new window.Event("close"));
    });
    if (!("open" in dialogs)) {
      // <details> has its own "open" further down the chain, so this one is for dialogs only.
      Object.defineProperty(dialogs, "open", {
        configurable: true,
        get: function () {
          return this.localName === "dialog" ? this.hasAttribute("open") : undefined;
        },
      });
    }
    backdrop.addEventListener("click", function () {
      if (opened) opened.dialog.close();
    });
    document.addEventListener("keydown", function (event) {
      if (opened && event.keyCode === 27) opened.dialog.close();
    });
  }
})(window);
