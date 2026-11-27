// Client-side conditional questions: show a question only when its condition is met by current inputs.
(function () {
  function valuesFor(key) {
    var els = document.querySelectorAll('[data-key="' + key + '"]');
    var vals = [];
    els.forEach(function (el) {
      if ((el.type === 'radio' || el.type === 'checkbox')) { if (el.checked) vals.push(el.value); }
      else if (el.value) vals.push(el.value);
    });
    return vals;
  }
  function evaluate() {
    document.querySelectorAll('[data-cond]').forEach(function (box) {
      var c = JSON.parse(box.getAttribute('data-cond'));
      var vals = valuesFor(c.key);
      var ok = false;
      if (c.op === 'eq') ok = vals.indexOf(c.value) >= 0;
      else if (c.op === 'neq') ok = vals.length && vals.indexOf(c.value) < 0;
      else if (c.op === 'in') ok = vals.some(function (v) { return c.value.indexOf(v) >= 0; });
      // keep server-known answers visible if inputs for the key are not on this page
      if (!document.querySelector('[data-key="' + c.key + '"]')) ok = box.getAttribute('data-server-visible') === '1';
      box.classList.toggle('hidden', !ok);
    });
  }
  document.addEventListener('change', evaluate);
  document.addEventListener('DOMContentLoaded', evaluate);
  // other-person free text
  document.addEventListener('change', function (e) {
    if (e.target.tagName === 'SELECT' && e.target.dataset.other) {
      var o = document.getElementById(e.target.dataset.other);
      if (o) o.classList.toggle('hidden', e.target.value !== '__other__');
    }
  });
})();
