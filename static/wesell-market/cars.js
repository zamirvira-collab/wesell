for (const button of document.querySelectorAll(".cars-toggle")) {
  const panel = document.getElementById(button.getAttribute("aria-controls"));
  if (!panel) continue;
  const setOpen = open => {
    button.setAttribute("aria-expanded", String(open));
    button.textContent = open ? button.dataset.close : button.dataset.open;
  };
  setOpen(false);
  button.hidden = false;
  button.addEventListener("click", () => setOpen(button.getAttribute("aria-expanded") !== "true"));
  panel.addEventListener("keydown", event => {
    if (event.key === "Escape" && button.offsetWidth) {
      setOpen(false);
      button.focus();
    }
  });
}

const shop = document.querySelector('.ws-shop');
const launcher = document.getElementById('ws-chat-launcher');
if (shop && launcher) shop.append(launcher);

if (location.pathname === '/dealerships') {
  document.querySelector('#car-finder .modes')?.addEventListener('change', event => {
    const condition = event.target.value;
    if (!['used', 'new'].includes(condition)) return;
    const url = new URL(location.href);
    url.searchParams.set('condition', condition);
    history.replaceState(history.state, '', url);
    document.title = (condition === 'new' ? 'New' : 'Used') + ' cars | WE-SELL';
  });
}
