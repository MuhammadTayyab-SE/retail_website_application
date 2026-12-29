(() => {
  const config = document.querySelector('#storefront-wishlist-state');
  if (!config) return;
  const storageKey = 'retail-wishlist';
  const grid = document.querySelector('[data-wishlist-grid]');
  const status = document.querySelector('#storefront-wishlist-status');
  const server = config.dataset.url;
  let saved = new Set();
  let busy = false;
  let ready = !server;
  let renderId = 0;
  let statusTimer;

  function announce(message) {
    clearTimeout(statusTimer);
    status.hidden = false;
    status.textContent = message;
    statusTimer = setTimeout(() => { status.hidden = true; }, 3500);
  }

  function browserWishlist() {
    try {
      const products = JSON.parse(localStorage.getItem(storageKey) || '[]');
      return new Set(Array.isArray(products) ? products.filter(id => Number.isSafeInteger(id) && id > 0) : []);
    } catch {
      return new Set();
    }
  }

  function paint(root = document) {
    root.querySelectorAll('[data-wish-product]').forEach(button => {
      const isSaved = saved.has(Number(button.dataset.wishProduct));
      const label = isSaved ? 'Remove from wishlist' : 'Save to wishlist';
      button.setAttribute('aria-pressed', String(isSaved));
      button.setAttribute('aria-label', label + ': ' + button.dataset.wishName);
      button.title = label;
      const text = button.querySelector('[data-wish-label]');
      if (text) text.textContent = isSaved ? 'Saved to wishlist' : label;
    });
    if (root !== document) return;
    document.querySelectorAll('[data-wishlist-count]').forEach(count => {
      count.textContent = saved.size;
      if (count.classList.contains('storefront-wishlist-badge')) {
        count.hidden = !saved.size;
        count.closest('a').setAttribute('aria-label', 'Wishlist, ' + saved.size + ' saved products');
      }
    });
  }

  async function requestState(payload) {
    const response = await fetch(server, payload ? {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRFToken': config.dataset.csrf},
      body: JSON.stringify(payload),
    } : { cache: 'no-store' });
    if (!response.ok || response.redirected) throw Error('Wishlist could not be updated.');
    return new Set((await response.json()).products);
  }

  async function loadCards() {
    if (!grid) return;
    const current = ++renderId;
    const ids = [...saved];
    const error = document.querySelector('[data-wishlist-error]');
    const empty = document.querySelector('[data-wishlist-empty]');
    grid.setAttribute('aria-busy', 'true');
    try {
      const groups = [];
      for (let i = 0; i < ids.length; i += 100) {
        const url = new URL(grid.dataset.wishlistGrid, location.href);
        url.searchParams.set('ids', ids.slice(i, i + 100).join(','));
        const response = await fetch(url);
        if (!response.ok) throw Error('Products could not be loaded.');
        groups.push(await response.text());
      }
      if (current !== renderId) return;
      grid.innerHTML = groups.join('');
      empty.hidden = Boolean(ids.length);
      error.hidden = true;
      paint(grid);
    } catch {
      if (current === renderId) error.hidden = false;
    } finally {
      if (current === renderId) grid.setAttribute('aria-busy', 'false');
    }
  }

  async function initialize() {
    if (busy) return;
    if (!server) {
      saved = browserWishlist();
    } else {
      busy = true;
      try {
        const guest = [...browserWishlist()];
        if (guest.length) {
          for (let i = 0; i < guest.length; i += 100) {
            saved = await requestState({add: guest.slice(i, i + 100)});
          }
          const remaining = browserWishlist();
          for (const id of guest) remaining.delete(id);
          localStorage.setItem(storageKey, JSON.stringify([...remaining]));
        } else {
          saved = await requestState();
        }
        ready = true;
      } catch {
        announce('Could not load your wishlist. Try refreshing the page.');
        if (grid) {
          document.querySelector('[data-wishlist-error]').hidden = false;
          grid.setAttribute('aria-busy', 'false');
        }
        return;
      } finally {
        busy = false;
      }
    }
    paint();
    await loadCards();
  }

  document.addEventListener('click', async event => {
    const button = event.target.closest('button[data-wish-product], button[data-wish-remove]');
    if (!button) return;
    if (busy || !ready) {
      announce('Your wishlist is loading.');
      if (!busy) void initialize();
      return;
    }
    const id = Number(button.dataset.wishProduct || button.dataset.wishRemove);
    const remove = saved.has(id) || Boolean(button.dataset.wishRemove);
    busy = true;
    try {
      if (server) {
        saved = await requestState(remove ? {remove: [id]} : {add: [id]});
        if (!remove && !saved.has(id)) throw Error('The product is no longer listed.');
      } else {
        const updated = browserWishlist();
        if (remove) updated.delete(id); else updated.add(id);
        localStorage.setItem(storageKey, JSON.stringify([...updated]));
        saved = updated;
      }
      announce(remove ? 'Removed from wishlist.' : 'Saved to wishlist.');
      paint();
      if (grid && remove) {
        const card = button.closest('article');
        const next = card?.nextElementSibling || card?.previousElementSibling;
        card?.remove();
        document.querySelector('[data-wishlist-empty]').hidden = Boolean(saved.size);
        (next?.querySelector('[data-wish-product], [data-wish-remove]') ||
          document.querySelector('.storefront-wishlist-heading a'))?.focus();
      }
    } catch (error) {
      announce(error.message || 'Wishlist could not be updated.');
    } finally {
      busy = false;
    }
  });
  window.addEventListener('storage', event => {
    if (!server && event.key === storageKey) void initialize();
  });
  window.addEventListener('pageshow', event => { if (event.persisted) void initialize(); });
  new MutationObserver(records => {
    for (const record of records) for (const node of record.addedNodes) {
      if (node.nodeType === Node.ELEMENT_NODE) paint(node);
    }
  }).observe(document.body, {childList: true, subtree: true});
  void initialize();
})();
