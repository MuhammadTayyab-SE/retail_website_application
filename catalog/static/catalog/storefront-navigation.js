(() => {
  const drawer = document.querySelector('#storefront-mobile-menu');
  const toggle = document.querySelector('.storefront-menu-toggle');
  if (!drawer || !toggle) return;

  toggle.addEventListener('click', () => {
    drawer.showModal();
    toggle.setAttribute('aria-expanded', 'true');
  });
  drawer.addEventListener('close', () => {
    toggle.setAttribute('aria-expanded', 'false');
    toggle.focus();
  });
  drawer.addEventListener('click', event => {
    if (event.target === drawer || event.target.closest('nav a')) drawer.close();
  });
  window.addEventListener('resize', () => {
    if (drawer.open && !toggle.getClientRects().length) drawer.close();
  });
})();
