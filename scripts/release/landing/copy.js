const command = document.querySelector("#install-command");
const button = document.querySelector("#copy");
const status = document.querySelector("#copy-status");
let reset;

button.hidden = false;
button.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(command.textContent);
    button.textContent = "Copied";
    status.textContent = "Install command copied.";
  } catch {
    const range = document.createRange();
    range.selectNodeContents(command);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    if (document.execCommand("copy")) {
      selection.removeAllRanges();
      button.textContent = "Copied";
      status.textContent = "Install command copied.";
    } else {
      status.textContent = "Install command selected. Use your copy shortcut.";
    }
  }
  clearTimeout(reset);
  reset = setTimeout(() => { button.textContent = "Copy"; }, 1800);
});
