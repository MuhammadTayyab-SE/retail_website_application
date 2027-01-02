const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const source = fs.readFileSync(path.join(__dirname, '../catalog/static/catalog/wishlist.js'), 'utf8');
const settle = () => new Promise(resolve => setImmediate(resolve));

async function openWishlist(count, search) {
  const store = { 'retail-wishlist': JSON.stringify(Array.from({ length: count }, (_, i) => i + 1)) };
  const element = extra => ({ hidden: false, style: {}, setAttribute() {}, focus() {}, ...extra });
  const parts = {
    '[data-wishlist-page]': element(),
    '[data-wishlist-previous]': element(),
    '[data-wishlist-next]': element(),
  };
  const pages = element({ querySelector: selector => parts[selector] });
  const requested = [];
  const grid = element({
    dataset: { wishlistGrid: '/wishlist/products/', pageSize: '10' },
    children: [],
    contains: () => true,
    querySelectorAll: () => [],
  });
  const elements = {
    '#storefront-wishlist-state': { dataset: {} },
    '[data-wishlist-grid]': grid,
    '[data-wishlist-pages]': pages,
  };
  const listeners = {};
  const document = {
    querySelector: selector => elements[selector] ?? (elements[selector] = element()),
    querySelectorAll: () => [],
    addEventListener: (type, handler) => { listeners[type] = handler; },
  };
  vm.runInNewContext(source, {
    document, URL, URLSearchParams, clearTimeout() {}, setTimeout() {},
    location: { href: `https://shop.test/wishlist/${search}`, search },
    localStorage: { getItem: key => store[key], setItem(key, value) { store[key] = value; } },
    MutationObserver: class { observe() {} },
    window: { addEventListener() {} },
    fetch: async url => {
      requested.push(url.searchParams.get('ids').split(',').map(Number));
      return { ok: true, text: async () => '' };
    },
  });
  await settle();
  const remove = async id => {
    const card = { remove() {} };
    const button = { dataset: { wishProduct: String(id) }, closest: () => card };
    await listeners.click({ target: { closest: () => button } });
  };
  return { pages, parts, requested, remove };
}

test('only the requested page of ten products is loaded', async () => {
  const { pages, parts, requested } = await openWishlist(23, '?page=2');
  assert.deepEqual(requested, [[11, 12, 13, 14, 15, 16, 17, 18, 19, 20]]);
  assert.equal(pages.hidden, false);
  assert.equal(parts['[data-wishlist-page]'].textContent, 'Page 2 of 3');
  assert.equal(parts['[data-wishlist-previous]'].href, '?page=1');
  assert.equal(parts['[data-wishlist-next]'].href, '?page=3');
});

test('page links stay hidden when everything fits on one page', async () => {
  const { pages, requested } = await openWishlist(10, '?page=abc');
  assert.equal(requested[0].length, 10);
  assert.equal(pages.hidden, true);
});

test('removing a product refills the page from the next one', async () => {
  const { requested, remove } = await openWishlist(12, '');
  await remove(3);
  assert.deepEqual(requested.at(-1), [1, 2, 4, 5, 6, 7, 8, 9, 10, 11]);
});

test('removing the only product on the last page steps back a page', async () => {
  const { pages, requested, remove } = await openWishlist(11, '?page=2');
  assert.deepEqual(requested, [[11]]);
  await remove(11);
  assert.deepEqual(requested.at(-1), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
  assert.equal(pages.hidden, true);
});
