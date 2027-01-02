(() => {
  'use strict';
  document.querySelectorAll('.list-toolbar').forEach(form => {
    // Leave unused filters out of the address.
    form.addEventListener('formdata', event => {
      for (const [name, value] of Array.from(event.formData)) if (!value) event.formData.delete(name);
    });
    const button = form.querySelector('.list-filter-button');
    const panel = form.querySelector('.list-filters');
    if (!button || !panel) return;
    const setOpen = open => {
      panel.hidden = !open;
      button.setAttribute('aria-expanded', String(open));
    };
    button.addEventListener('click', () => setOpen(panel.hidden));
    form.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || panel.hidden) return;
      setOpen(false);
      button.focus();
    });
    if (panel.querySelector('.errorlist')) setOpen(true);
  });
})();
