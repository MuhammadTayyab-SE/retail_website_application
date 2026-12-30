(() => {
  const drawers = [...document.querySelectorAll('.storefront-nav-drawer')];
  let trigger;
  for (const drawer of drawers) {
    const controls = [...document.querySelectorAll(`button[aria-controls="${drawer.id}"]`)];
    for (const control of controls) {
      control.addEventListener('click', () => {
        if (!control.closest('dialog')) trigger = control;
        drawers.find(other => other !== drawer && other.open)?.close();
        drawer.showModal();
        controls.forEach(button => button.setAttribute('aria-expanded', 'true'));
      });
    }
    drawer.addEventListener('close', () => {
      controls.forEach(button => button.setAttribute('aria-expanded', 'false'));
      if (!drawers.some(other => other.open) && trigger?.getClientRects().length) trigger.focus();
    });
    drawer.addEventListener('click', event => {
      if (event.target === drawer || event.target.closest('nav a')) drawer.close();
    });
  }
  window.addEventListener('resize', () => {
    if (trigger && !trigger.getClientRects().length) drawers.find(drawer => drawer.open)?.close();
  });
})();
