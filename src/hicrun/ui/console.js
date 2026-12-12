document.addEventListener('click', function (event) {
  var button = event.target.closest('[data-copy]');
  if (button && navigator.clipboard) {
    navigator.clipboard.writeText(button.dataset.copy).then(function () { button.textContent = 'Copied'; });
  }
});
var state = document.querySelector('[data-filter-status]'), text = document.querySelector('[data-filter-text]');
function filter() {
  var want = state ? state.value : '', words = text ? text.value.toLowerCase() : '';
  document.querySelectorAll('tr[data-status]').forEach(function (row) {
    row.hidden = (want && row.dataset.status.split(' ').indexOf(want) < 0)
      || (words && row.textContent.toLowerCase().indexOf(words) < 0);
  });
}
if (state) state.addEventListener('change', filter);
if (text) text.addEventListener('input', filter);
var profile = document.getElementById('profile');
if (profile) profile.addEventListener('change', function () {
  var chosen = profile.options[profile.selectedIndex];
  var select = document.getElementById('model'), first = null;    // the profile's own models; the first chosen
  for (var i = 0; i < select.options.length; i++) {
    var option = select.options[i];
    if (option.dataset.profile) option.hidden = option.dataset.profile !== chosen.value;
    if (option.dataset.profile === chosen.value && first === null) first = option;
  }
  if (first) first.selected = true;
  showOther();
});
var model = document.getElementById('model'), other = document.getElementById('model-other-label');
function showOther() { if (model && other) other.hidden = model.value !== 'other'; }
if (model) model.addEventListener('change', showOther);

/* A page that changes while a session goes (ui.shell: body data-refresh, its seconds; with the script off it
   reloads) pulls itself again and morphs into the new copy: an element whose tag is the same is kept and only its
   attributes and text change, so a figure whose address did not change does not reload and the page does not move.
   A step the reader opened or closed stays so (data-toggled), a field being written in stays as it is, the Sessions
   filter is applied again. The live page of a session going (ui.live) follows its thread's end when the reader is
   there, and when the session ends it becomes its overview from the top. */
document.addEventListener('click', function (event) {
  var summary = event.target.closest('summary');
  if (summary && summary.parentElement.tagName === 'DETAILS') summary.parentElement.dataset.toggled = '1';
});
document.addEventListener('keydown', function (ev) {      // Ctrl+Enter sends a reply to the agent
  var ta = ev.target;
  if (ta.tagName === 'TEXTAREA' && ta.form && ta.form.hasAttribute('data-ask-form') && (ev.metaKey || ev.ctrlKey)
      && ev.key === 'Enter') {
    ev.preventDefault();
    if (ta.form.requestSubmit) ta.form.requestSubmit(); else ta.form.submit();
  }
});
function morph(a, b) {
  if (a.nodeType !== b.nodeType || a.nodeName !== b.nodeName) {
    a.parentNode.replaceChild(document.importNode(b, true), a);
    return;
  }
  if (a.nodeType !== 1) {
    if (a.nodeValue !== b.nodeValue) a.nodeValue = b.nodeValue;
    return;
  }
  if (a === document.activeElement && /^(TEXTAREA|INPUT|SELECT)$/.test(a.tagName)) return;
  var kept = a.dataset.toggled ? { open: 1, 'data-toggled': 1 } : {};
  for (var i = a.attributes.length - 1; i >= 0; i--) {
    var name = a.attributes[i].name;
    if (!b.hasAttribute(name) && !kept[name]) a.removeAttribute(name);
  }
  for (var j = 0; j < b.attributes.length; j++) {
    var at = b.attributes[j];
    if (!kept[at.name] && a.getAttribute(at.name) !== at.value) a.setAttribute(at.name, at.value);
  }
  var from = a.childNodes, to = b.childNodes, n = 0;
  for (; n < to.length; n++) {
    if (n < from.length) morph(from[n], to[n]); else a.appendChild(document.importNode(to[n], true));
  }
  while (a.childNodes.length > to.length) a.removeChild(a.lastChild);
}
(function () {
  var main = document.querySelector('main');
  if (!main || !window.fetch) return;
  function live() { return document.querySelector('[data-live-session]'); }
  function asking() { var l = live(); return l && l.dataset.liveState === 'asking'; }
  function atEnd() { return window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 160; }
  var title = document.title.replace(/^\(Reply needed\) /, '');
  function mark() { document.title = asking() ? '(Reply needed) ' + title : title; }
  if (live()) {
    window.scrollTo(0, document.documentElement.scrollHeight);
    var ta = document.querySelector('[data-ask-form] textarea');
    if (ta) ta.focus({ preventScroll: true });
  }
  mark();
  var busy = false, last = null;
  function pull() {
    if (busy || !document.body.dataset.refresh) return;
    busy = true;
    fetch(location.pathname + location.search, { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.text() : null; })
      .then(function (text) {
        if (!text || text === last) return;
        last = text;
        var doc = new DOMParser().parseFromString(text, 'text/html'), next = doc.querySelector('main');
        var was = !!live(), end = atEnd(), height = document.documentElement.scrollHeight;
        var ended = was && !next.querySelector('[data-live-session]');
        if (ended) { main.style.transition = 'none'; main.style.opacity = '0'; }
        morph(main, next);
        title = doc.title;
        mark();
        if (doc.body.dataset.refresh) document.body.dataset.refresh = doc.body.dataset.refresh;
        else delete document.body.dataset.refresh;
        if (typeof filter === 'function') filter();
        if (ended) {                    // the session ended: its overview, from the top
          window.scrollTo(0, 0);
          void main.offsetHeight;
          main.style.transition = 'opacity .25s ease';
          main.style.opacity = '1';
        } else if (was && end && document.documentElement.scrollHeight > height) {
          window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'smooth' });
        }
      })
      .catch(function () {})
      .finally(function () { busy = false; });
  }
  function tick() {               // a tab out of sight pulls too (the browser slows it): back in it, the page is current
    pull();
    var seconds = parseFloat(document.body.dataset.refresh || '3');
    setTimeout(tick, Math.max(1, seconds) * 1000);
  }
  if (document.body.dataset.refresh) setTimeout(tick, parseFloat(document.body.dataset.refresh) * 1000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) pull(); });
})();
