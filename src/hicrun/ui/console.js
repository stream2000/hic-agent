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
  ['own-code', 'model'].forEach(function (id) {       // each profile's own options; the first of them chosen
    var select = document.getElementById(id), first = null;
    for (var i = 0; i < select.options.length; i++) {
      var option = select.options[i];
      if (option.dataset.profile) option.hidden = option.dataset.profile !== chosen.value;
      if (option.dataset.profile === chosen.value && first === null) first = option;
    }
    if (id === 'own-code') select.value = ''; else if (first) first.selected = true;
  });
  showOther();
});
var model = document.getElementById('model'), other = document.getElementById('model-other-label');
function showOther() { if (model && other) other.hidden = model.value !== 'other'; }
if (model) model.addEventListener('change', showOther);
