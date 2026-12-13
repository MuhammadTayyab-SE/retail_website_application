(() => {
  'use strict';
  const section = document.querySelector('[data-similar-products-url]');
  if (!section) return;
  const cards = section.querySelector('.products');
  const status = document.querySelector('[data-similar-products-status]');
  let request = 0;

  async function loadSimilarProducts() {
    const current = ++request;
    section.hidden = true;
    section.setAttribute('aria-busy', 'true');
    cards.replaceChildren();
    status.textContent = 'Loading similar products';
    try {
      const response = await fetch(section.dataset.similarProductsUrl, {
        mode: 'same-origin', cache: 'no-store', headers: { Accept: 'application/json' },
      });
      if (!response.ok) return;
      const { count, html } = await response.json();
      if (current !== request || !Number.isInteger(count) || count < 1 || count > 8
          || typeof html !== 'string' || !html.trim()) return;
      cards.innerHTML = html;
      section.hidden = false;
    } catch {
      // Recommendations are optional. The product page remains usable.
    } finally {
      if (current === request) {
        section.setAttribute('aria-busy', 'false');
        status.textContent = '';
      }
    }
  }

  loadSimilarProducts();
  window.addEventListener('pageshow', event => {
    if (event.persisted) loadSimilarProducts();
  });
})();
