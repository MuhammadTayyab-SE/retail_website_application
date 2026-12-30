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

  function showPages(page, pages) {
    const container = document.querySelector('[data-wishlist-pages]');
    container.hidden = pages < 2;
    container.querySelector('[data-wishlist-page]').textContent = 'Page ' + page + ' of ' + pages;
    for (const [selector, target] of [['[data-wishlist-previous]', page - 1], ['[data-wishlist-next]', page + 1]]) {
      const link = container.querySelector(selector);
      link.style.display = target < 1 || target > pages ? 'none' : '';
      link.href = '?page=' + target;
    }
  }

  async function loadCards() {
    if (!grid) return;
    const current = ++renderId;
    const pageSize = Number(grid.dataset.pageSize);
    const pages = Math.max(1, Math.ceil(saved.size / pageSize));
    const requested = Number.parseInt(new URLSearchParams(location.search).get('page'), 10) || 1;
    // Removing products can leave the requested page past the end.
    const page = Math.min(Math.max(requested, 1), pages);
    const ids = [...saved].slice((page - 1) * pageSize, page * pageSize);
    const error = document.querySelector('[data-wishlist-error]');
    const empty = document.querySelector('[data-wishlist-empty]');
    grid.setAttribute('aria-busy', 'true');
    try {
      let cards = '';
      if (ids.length) {
        const url = new URL(grid.dataset.wishlistGrid, location.href);
        url.searchParams.set('ids', ids.join(','));
        const response = await fetch(url);
        if (!response.ok) throw Error('Products could not be loaded.');
        cards = await response.text();
      }
      if (current !== renderId) return;
      grid.innerHTML = cards;
      showPages(page, pages);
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
    const button = event.target.closest('button[data-wish-product]');
    if (!button) return;
    if (busy || !ready) {
      announce('Your wishlist is loading.');
      if (!busy) void initialize();
      return;
    }
    const id = Number(button.dataset.wishProduct);
    const remove = saved.has(id);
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
      if (remove && grid?.contains(button)) {
        const card = button.closest('article');
        const position = [...grid.children].indexOf(card);
        const restoreFocus = document.activeElement === button;
        card?.remove();
        const empty = document.querySelector('[data-wishlist-empty]');
        empty.hidden = Boolean(saved.size);
        // Refill this page from the next one, or step back when the last page is now empty.
        if (saved.size >= Number(grid.dataset.pageSize)) await loadCards();
        const next = grid.children[Math.min(position, grid.children.length - 1)];
        if (restoreFocus) (next?.querySelector('[data-wish-product]') ?? empty).focus();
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
