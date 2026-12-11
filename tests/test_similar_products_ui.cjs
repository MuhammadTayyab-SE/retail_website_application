const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const source = fs.readFileSync(
  path.join(__dirname, '../catalog/static/catalog/product/similar_products.js'), 'utf8',
);

function setup() {
  const cards = { innerHTML: '', replaceChildren() { this.innerHTML = ''; } };
  const status = { textContent: '' };
  const section = {
    hidden: true,
    dataset: { similarProductsUrl: '/shop/product/12/similar/' },
    querySelector: () => cards,
    attributes: {},
    setAttribute(name, value) { this.attributes[name] = value; },
  };
  const requests = [];
  const listeners = {};
  vm.runInNewContext(source, {
    document: {
      querySelector: selector => selector === '[data-similar-products-url]' ? section : status,
    },
    window: { addEventListener(type, handler) { listeners[type] = handler; } },
    fetch: (url, options) => new Promise((resolve, reject) => {
      requests.push({ url, options, resolve, reject });
    }),
  });
  return { cards, status, section, requests, listeners };
}

const flush = () => new Promise(resolve => setImmediate(resolve));
const payload = html => ({ ok: true, json: async () => ({ count: html ? 1 : 0, html }) });

test('the recommendation section stays hidden while loading, then uses the returned cards', async () => {
  const { cards, status, section, requests } = setup();
  assert.equal(requests[0].url, '/shop/product/12/similar/');
  assert.equal(requests[0].options.cache, 'no-store');
  assert.equal(section.hidden, true);
  assert.equal(section.attributes['aria-busy'], 'true');
  assert.equal(status.textContent, 'Loading similar products');
  requests[0].resolve(payload('<li>Recommended product</li>'));
  await flush();
  assert.equal(cards.innerHTML, '<li>Recommended product</li>');
  assert.equal(section.hidden, false);
  assert.equal(section.attributes['aria-busy'], 'false');
  assert.equal(status.textContent, '');
});

test('empty results, bad responses and network failures leave the section hidden', async () => {
  for (const complete of [
    request => request.resolve(payload('')),
    request => request.resolve({ ok: false }),
    request => request.resolve({ ok: true, json: async () => null }),
    request => request.reject(new Error('offline')),
  ]) {
    const { cards, status, section, requests } = setup();
    complete(requests[0]);
    await flush();
    assert.equal(section.hidden, true);
    assert.equal(cards.innerHTML, '');
    assert.equal(section.attributes['aria-busy'], 'false');
    assert.equal(status.textContent, '');
  }
});

test('a restored page requests fresh recommendations and discards an older response', async () => {
  const { cards, section, requests, listeners } = setup();
  listeners.pageshow({ persisted: false });
  assert.equal(requests.length, 1);
  listeners.pageshow({ persisted: true });
  assert.equal(requests.length, 2);

  requests[1].resolve(payload('<li>Fresh result</li>'));
  await flush();
  requests[0].resolve(payload('<li>Old result</li>'));
  await flush();
  assert.equal(cards.innerHTML, '<li>Fresh result</li>');
  assert.equal(section.hidden, false);
});
