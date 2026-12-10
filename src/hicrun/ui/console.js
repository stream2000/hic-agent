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
  var chosen = profile.options[profile.selectedIndex], own = document.getElementById('own-code');
  document.getElementById('model').placeholder = chosen.dataset.model || "the agent's default model";
  for (var i = 0; i < own.options.length; i++) {
    if (own.options[i].dataset.profile) own.options[i].hidden = own.options[i].dataset.profile !== chosen.value;
  }
  own.value = '';
});
