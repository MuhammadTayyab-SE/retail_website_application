(() => {
  'use strict';

  // Without this script the links open full pages and the quantity buttons reload the list.
  const result = document.querySelector('[data-list-result]');
  if (result) {
    result.close();
    result.showModal();
  }

  document.addEventListener('click', event => {
    const opener = event.target.closest('[data-list-dialog]');
    if (opener && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
      event.preventDefault();
      document.getElementById(opener.dataset.listDialog).showModal();
      return;
    }
    const dialog = event.target.closest('.customer-list-dialog');
    if (dialog && event.target.closest('[data-list-close]')) {
      event.preventDefault();
      dialog.close();
    }
    const headerCart = document.querySelector('.storefront-header-cart');
    if (headerCart && event.target.closest('[data-list-view-cart]')) {
      event.preventDefault();
      dialog?.close();
      headerCart.click();
    }
  });

  document.querySelectorAll('[data-list-quantity]').forEach(form => {
    const input = form.elements.quantity;
    const error = form.closest('.customer-list-item').querySelector('[role="alert"]');
    let saved = input.value;
    let queue = Promise.resolve();

    async function save(step) {
      const data = new FormData(form);
      if (step) data.set('step', step);
      const response = await fetch(form.action, {
        method: 'POST', body: data, headers: { Accept: 'application/json' },
      });
      if (!response.headers.get('Content-Type')?.includes('application/json')) {
        // The session ended or the item was removed elsewhere, so show the current page.
        location.reload();
        return;
      }
      const result = await response.json();
      error.textContent = result.error ?? '';
      error.hidden = response.ok;
      if (response.ok) saved = result.quantity;
      input.value = saved;
    }

    // Quick presses are saved one after another so none is lost.
    const enqueue = step => {
      queue = queue.then(() => save(step)).catch(() => {
        input.value = saved;
        error.textContent = 'The quantity could not be saved. Check your connection and try again.';
        error.hidden = false;
      });
    };

    form.addEventListener('submit', event => {
      event.preventDefault();
      enqueue(event.submitter?.value);
    });
    input.addEventListener('change', () => { if (input.value !== saved) enqueue(); });
  });
})();
