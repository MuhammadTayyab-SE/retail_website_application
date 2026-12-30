(() => {
  const layout = document.querySelector('.customer-account-layout');
  const menu = layout?.querySelector('.customer-account-sidebar');
  if (!menu) return;
  const smallestMenu = 200;
  let fullHeight = 0;

  // Shorten the menu as the footer arrives; otherwise short pages push it under the header.
  function fit() {
    const room = layout.getBoundingClientRect().bottom - parseFloat(getComputedStyle(menu).top);
    menu.style.maxHeight = room < fullHeight ? `${Math.max(room, smallestMenu)}px` : '';
  }

  function measure() {
    layout.style.minHeight = '';
    menu.style.maxHeight = '';
    fullHeight = menu.offsetHeight;
    // Hold the page height so shortening the menu cannot move the footer.
    if (fullHeight) layout.style.minHeight = `${layout.offsetHeight}px`;
    fit();
  }

  new ResizeObserver(measure).observe(layout.querySelector('.customer-account-main'));
  window.addEventListener('resize', measure);
  window.addEventListener('scroll', fit, { passive: true });
  measure();
})();
