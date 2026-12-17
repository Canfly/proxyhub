const dialog = document.querySelector("#action-dialog");
const password = dialog.querySelector("#dialog-password");
dialog.querySelector("#dialog-cancel").onclick = () => dialog.close();

export function ask({ title, message, action, needsPassword = false }) {
  if (dialog.open) return Promise.resolve(null);
  const previousFocus = document.activeElement;
  dialog.querySelector("#dialog-title").textContent = title;
  dialog.querySelector("#dialog-message").textContent = message;
  dialog.querySelector("#dialog-ok").textContent = action;
  password.classList.toggle("hidden", !needsPassword);
  password.value = "";
  dialog.returnValue = "";
  dialog.showModal();
  if (needsPassword) password.focus();
  else dialog.querySelector("#dialog-cancel").focus();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => {
      const result = dialog.returnValue === "ok" ? (needsPassword ? password.value : true) : null;
      password.value = "";
      previousFocus?.focus();
      resolve(result);
    }, { once: true });
  });
}
