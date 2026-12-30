const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

async function page({ payload, fail = false, pickup = false, empty = false, payment = 'cod', savedAddresses = null, placementError, coupon = null }) {
  function element(value = '') {
    return {
      value, dataset: {}, attributes: {}, hidden: false, disabled: false, children: [], textContent: '', listeners: {},
      validationMessage: '',
      append(...nodes) { nodes.forEach(child => { child.parent = this; this.children.push(child); }); },
      setAttribute(name, value) { this.attributes[name] = value; },
      removeAttribute(name) { delete this.attributes[name]; },
      getAttribute(name) { return this.attributes[name] ?? null; },
      removeAttribute(name) { delete this.attributes[name]; },
      remove() { this.parent.children = this.parent.children.filter(child => child !== this); },
      setCustomValidity(message) { this.validationMessage = message; },
      reportValidity() { return true; },
      closest(selector) {
        const key = selector === '[data-checkout-action]' ? 'checkoutAction' : 'checkoutId';
        return this.dataset[key] != null ? this : this.parent?.closest(selector);
      },
      querySelector(selector) {
        const action = selector.match(/data-checkout-action="(.*?)"/)?.[1];
        const nodes = this.children.flatMap(child => [child, ...descendants(child)]);
        return nodes.find(child => action ? child.dataset.checkoutAction === action : child.className === selector.slice(1));
      },
      replaceChildren() { this.children = []; this.textContent = ''; },
      addEventListener(type, callback) { this.listeners[type] = callback; },
      focus() { this.focused = true; }, querySelectorAll() { return []; },
    };
  }
  function descendants(node) { return node.children.flatMap(child => [child, ...descendants(child)]); }
  const nodes = new Map();
  const node = selector => { if (!nodes.has(selector)) nodes.set(selector, element()); return nodes.get(selector); };
  const form = node('#checkout-form');
  form.dataset = { quoteUrl: '/checkout/quote/', reviewUrl: '/checkout/review/', enabled: 'true' };
  const paymentRadios = [element('cod'), element('bank_transfer')];
  paymentRadios.forEach(radio => {
    radio.name = 'payment_method';
    radio.checked = radio.value === payment;
  });
  const transactionInput = element('');
  nodes.set('#id_payment_transaction_id', transactionInput);
  const transactionDialog = node('#checkout-transaction-dialog');
  transactionDialog.open = false;
  transactionDialog.showModal = () => { transactionDialog.open = true; };
  transactionDialog.close = () => { transactionDialog.open = false; };
  const closeButtons = [element(), element()];
  form.elements = {
    csrfmiddlewaretoken: element('test-token'), city: element('Lahore'), address: element('Address'),
    delivery_method: element(pickup ? 'pickup' : 'delivery'),
    *[Symbol.iterator]() { yield* Object.values(this); },
    payment_method: element(payment),
    payment_transaction_id: transactionInput,
  };
  form.reportValidity = () => true;
  const phone = element('invalid');
  phone.name = 'phone';
  phone.parentElement = element();
  phone.parentElement.append(phone);
  phone.setAttribute('aria-describedby', 'phone-hint');
  form.elements.phone = phone;
  if (coupon != null) form.elements.coupon_code = element(coupon);
  if (savedAddresses) {
    for (const name of ['landmark', 'postal_code', 'notes', 'save_address', 'address_label']) {
      form.elements[name] = element();
    }
    node('#checkout-saved-addresses').textContent = JSON.stringify(savedAddresses);
  }
  const deliverySection = element();
  deliverySection.querySelectorAll = () => [form.elements.city, form.elements.address];
  let request;
  const records = empty ? [] : [['live-11:4', { name: 'Milk', price: 10000, salePrice: 7500,
    quantity: 2, stock: 5, image: '/products/photos/1/' }]];
  let stored = JSON.stringify(records);
  const edits = [];
  const requests = [];
  const assigned = [];
  const runtime = {
    document: {
      querySelector: selector => {
        if (selector === '#checkout-draft-values') return null;
        if (selector === '#checkout-address-choice' && !savedAddresses) return null;
        return node(selector);
      },
      createElement: element,
      querySelectorAll: selector => selector === '.checkout-delivery-only' ? [deliverySection]
        : selector === '[name="payment_method"]' ? paymentRadios
        : selector === '[data-close-transaction-dialog]' ? closeButtons : [],
      addEventListener() {},
      dispatchEvent(event) { if (event.type === 'snapshot:edit-cart') edits.push(event.detail); },
    },
    CustomEvent: class { constructor(type, options) { this.type = type; this.detail = options.detail; } },
    FormData: class {
      constructor(target) {
        this.entries = Object.entries(target.elements).map(([name, field]) => [name, field.value]);
      }
      [Symbol.iterator]() { return this.entries[Symbol.iterator](); }
    },
    window: { location: { assign(url) { assigned.push(url); } } },
    sessionStorage: {
      getItem(key) { return key === 'retail-preview-basket-v2' ? stored : null; },
      setItem(key, value) { if (key === 'retail-preview-basket-v2') stored = value; },
      removeItem() {},
    },
    clearTimeout() {},
    setTimeout() {},
    fetch: async (url, options) => {
      request = JSON.parse(options.body);
      requests.push({ url, data: request });
      if (fail) throw Error('Network unavailable');
      if (url === form.dataset.reviewUrl && placementError) {
        return { ok: false, headers: { get() { return 'application/json'; } }, json: async () => placementError };
      }
      const response = url === form.dataset.reviewUrl
        ? { review_url: '/checkout/review/' }
        : payload;
      return { ok: true, headers: { get() { return 'application/json'; } }, json: async () => response };
    },
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../catalog/static/catalog/cart_quantity.js'), 'utf8'), runtime);
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../catalog/static/catalog/checkout/checkout.js'), 'utf8'), runtime);
  await new Promise(resolve => setImmediate(resolve));
  return {
    node, form, get request() { return request; }, deliverySection, edits, requests, assigned,
    transactionInput, transactionDialog,
    changePayment(value) {
      paymentRadios.forEach(radio => { radio.checked = radio.value === value; });
      form.elements.payment_method.value = value;
      const radio = paymentRadios.find(item => item.value === value);
      radio?.listeners.change?.({ target: radio });
    },
    async submit() {
      await form.listeners.submit({ preventDefault() {} });
      await new Promise(resolve => setImmediate(resolve));
    },
  };
}

function quote(canPlace = true) {
  return {
    items: [{ id: 'live-11:4', stock: 5, name: 'Milk', quantity: 2, unit_price: '75.00', regular_price: '100.00', line_total: '150.00', image: '/products/photos/1/' }],
    subtotal: '150.00', delivery_fee: '200.00', tax: '0.00', total: '350.00',
    free_delivery_threshold: '5000.00', free_delivery_remaining: '4850.00',
    can_place_order: canPlace, error: canPlace ? '' : 'The minimum order is PKR 1500.00.', quote_token: 'test-quote',
  };
}

test('below-minimum carts keep their authoritative summary visible', async () => {
  const ui = await page({ payload: quote(false) });
  assert.equal(ui.node('#checkout-items').children.length, 1);
  assert.equal(ui.node('#checkout-subtotal').textContent, 'PKR 150.00');
  assert.equal(ui.node('#checkout-total').textContent, 'PKR 350.00');
  assert.equal(ui.node('#checkout-submit').disabled, true);
  assert.match(ui.node('#checkout-feedback').textContent, /minimum order/);
});

test('network failure preserves cart item preview without inventing verified totals', async () => {
  const ui = await page({ fail: true });
  assert.equal(ui.node('#checkout-items').children.length, 1);
  assert.equal(ui.node('#checkout-item-count').textContent, 'Total items in cart: 2');
  assert.equal(ui.node('#checkout-delivery-fee').textContent, 'Pending');
  assert.equal(ui.node('#checkout-submit').disabled, true);
  assert.equal(ui.node('#checkout-feedback').textContent, 'Network unavailable');
});

test('pickup quotes send fulfillment choice and do not require a delivery address', async () => {
  const data = quote();
  Object.assign(data, { delivery_fee: '0.00', total: '150.00', free_delivery_threshold: null, free_delivery_remaining: null });
  const ui = await page({ pickup: true, payload: data });
  assert.equal(ui.request.delivery_method, 'pickup');
  assert.equal(ui.request.items[0].quantity, '2');
  assert.equal(ui.form.elements.address.required, false);
  assert.equal(ui.form.elements.city.disabled, true);
  assert.equal(ui.deliverySection.hidden, true);
  assert.equal(ui.node('#checkout-delivery-progress').hidden, true);
  assert.equal(ui.node('#checkout-submit').disabled, false);
  assert.equal(ui.node('#checkout-delivery-fee').textContent, 'Free');
});

test('empty cart shows recovery text rather than a blank summary', async () => {
  const ui = await page({ empty: true });
  assert.match(ui.node('#checkout-items').textContent, /cart is empty/);
  assert.equal(ui.node('#checkout-item-count').textContent, 'Total items in cart: 0');
  assert.equal(ui.node('#checkout-submit').disabled, true);
});

test('summary quantity and delete controls send edits to the shared cart', async () => {
  const ui = await page({ payload: quote() });
  const row = ui.node('#checkout-items').children[0];
  const plus = row.querySelector('[data-checkout-action="increase"]');
  ui.node('#checkout-items').listeners.click({ target: plus });
  assert.equal(ui.edits[0].action, 'increase');
  assert.equal(ui.edits[0].id, 'live-11:4');
  assert.equal(ui.edits[0].limit, 5);
  const remove = row.querySelector('[data-checkout-action="remove"]');
  assert.equal(remove.children[0].className, 'far fa-trash-alt');
  ui.node('#checkout-items').listeners.click({ target: remove });
  assert.equal(ui.edits[1].action, 'remove');
  ui.node('#checkout-clear-cart').listeners.click();
  assert.equal(ui.edits[2].action, 'clear');
});

test('stock limit disables increase and eligible shipping is labelled Free', async () => {
  const data = quote();
  data.items[0].stock = 2;
  data.delivery_fee = '0.00';
  data.free_delivery_remaining = '0.00';
  const ui = await page({ payload: data });
  const plus = ui.node('#checkout-items').children[0].querySelector('[data-checkout-action="increase"]');
  assert.equal(plus.disabled, true);
  ui.node('#checkout-items').listeners.click({ target: plus });
  assert.equal(ui.edits.length, 0);
  assert.equal(ui.node('#checkout-delivery-fee').textContent, 'Free');
  assert.equal(ui.node('#checkout-tax-row').hidden, true);
});

test('choosing and clearing a saved address updates delivery fields and requotes', async () => {
  const ui = await page({ payload: quote(), savedAddresses: [
    { id: '7', address: 'Office street', city: 'Karachi', postal_code: '75500' },
  ] });
  const picker = ui.node('#checkout-address-choice');
  picker.value = '7';
  picker.listeners.change();
  assert.equal(ui.form.elements.address.value, 'Office street');
  assert.equal(ui.form.elements.city.value, 'Karachi');
  assert.equal(ui.form.elements.postal_code.value, '75500');
  picker.value = '';
  picker.listeners.change();
  assert.equal(ui.form.elements.address.value, '');
  assert.equal(ui.form.elements.city.value, '');
});

test('checkout enables eligible orders without a phone verification control', async () => {
  const ui = await page({ payload: quote() });
  assert.equal(ui.node('#checkout-submit').disabled, false);
});

test('placement validation highlights and focuses a rejected field until it is edited', async () => {
  const message = 'Enter a valid phone number, including its country code.';
  const ui = await page({ payload: quote(), placementError: {
    error: 'Please correct the highlighted fields.', fields: { phone: [{ message }] },
  } });
  await ui.form.listeners.submit({ preventDefault() {} });
  const phone = ui.form.elements.phone;
  assert.equal(phone.getAttribute('aria-invalid'), 'true');
  assert.equal(phone.getAttribute('aria-describedby'), 'phone-hint checkout-field-error-phone');
  assert.equal(phone.parentElement.children[1].textContent, message);
  assert.equal(phone.focused, true);
  assert.equal(ui.node('#checkout-feedback').textContent, message);

  phone.value = '+923001234567';
  ui.form.listeners.input({ target: phone });
  assert.equal(phone.getAttribute('aria-invalid'), null);
  assert.equal(phone.getAttribute('aria-describedby'), 'phone-hint');
  assert.equal(phone.parentElement.children.length, 1);
});

test('selecting bank transfer reveals details without opening the dialog until its button is clicked', async () => {
  const ui = await page({ payload: quote() });
  assert.equal(ui.form.elements.payment_method.value, 'cod');
  assert.equal(ui.node('#checkout-bank-details').hidden, true);
  assert.equal(ui.node('#checkout-submit').disabled, false);

  ui.changePayment('bank_transfer');
  assert.equal(ui.node('#checkout-bank-details').hidden, false);
  assert.equal(ui.node('#checkout-transaction-dialog').open, false);
  assert.equal(ui.node('#checkout-bank-id-status').textContent, 'Transaction ID required before placing your order.');
  assert.equal(ui.node('#checkout-payment-requirement').hidden, false);
  assert.equal(ui.node('#checkout-submit').disabled, true);

  ui.node('[data-open-transaction-dialog]').listeners.click();
  assert.equal(ui.node('#checkout-transaction-dialog').open, true);
  await ui.submit();
  assert.equal(ui.requests.filter(item => item.url === ui.form.dataset.orderUrl).length, 0);
  assert.equal(ui.node('#checkout-transaction-dialog').open, true);

  ui.transactionInput.value = '   ';
  ui.node('#checkout-transaction-save').listeners.click();
  assert.equal(ui.node('#checkout-transaction-dialog').open, true);
  assert.match(ui.node('#checkout-transaction-error').textContent, /transaction ID/i);
  assert.equal(ui.node('#checkout-submit').disabled, true);
  assert.equal(ui.assigned.length, 0);

  ui.transactionInput.value = '  TXN-42  ';
  ui.node('#checkout-transaction-save').listeners.click();
  assert.equal(ui.node('#checkout-transaction-dialog').open, false);
  assert.equal(ui.transactionInput.value, 'TXN-42');
  assert.equal(ui.node('#checkout-bank-id-status').textContent, 'Transaction ID: TXN-42');
  assert.equal(ui.node('#checkout-payment-requirement').hidden, true);
  assert.equal(ui.node('#checkout-submit').disabled, false);
  await ui.submit();
  const reviewRequest = ui.requests.find(item => item.url === ui.form.dataset.reviewUrl);
  assert.ok(reviewRequest);
  assert.equal(reviewRequest.data.details.payment_method, 'bank_transfer');
  assert.equal(reviewRequest.data.details.payment_transaction_id, 'TXN-42');
  assert.equal(ui.assigned[0], '/checkout/review/');
});

test('bank transfer selected on load waits for its button and switching to cash continues without an ID', async () => {
  const ui = await page({ payload: quote(), payment: 'bank_transfer' });
  assert.equal(ui.node('#checkout-transaction-dialog').open, false);
  assert.equal(ui.node('#checkout-bank-details').hidden, false);
  assert.equal(ui.node('#checkout-bank-id-status').textContent, 'Transaction ID required before placing your order.');
  assert.equal(ui.node('#checkout-submit').disabled, true);

  ui.node('[data-open-transaction-dialog]').listeners.click();
  assert.equal(ui.node('#checkout-transaction-dialog').open, true);
  ui.changePayment('cod');
  assert.equal(ui.node('#checkout-transaction-dialog').open, false);
  assert.equal(ui.node('#checkout-bank-details').hidden, true);
  assert.equal(ui.node('#checkout-payment-requirement').hidden, true);
  assert.equal(ui.node('#checkout-bank-id-status').textContent, '');
  assert.equal(ui.node('#checkout-submit').disabled, false);
  await ui.submit();
  const reviewRequest = ui.requests.find(item => item.url === ui.form.dataset.reviewUrl);
  assert.ok(reviewRequest);
  assert.equal(reviewRequest.data.details.payment_method, 'cod');
  assert.equal(reviewRequest.data.details.payment_transaction_id, '');
});

test('transaction dialog saves with Enter and cancel restores the saved ID', async () => {
  const ui = await page({ payload: quote(), payment: 'bank_transfer' });
  assert.equal(ui.node('#checkout-transaction-dialog').open, false);
  ui.node('[data-open-transaction-dialog]').listeners.click();
  assert.equal(ui.node('#checkout-transaction-dialog').open, true);
  ui.transactionInput.value = 'DRAFT';
  ui.transactionInput.listeners.keydown({ key: 'Enter', preventDefault() {} });
  assert.equal(ui.node('#checkout-transaction-dialog').open, false);
  assert.equal(ui.transactionInput.value, 'DRAFT');
  assert.equal(ui.node('#checkout-submit').disabled, false);

  ui.node('[data-open-transaction-dialog]').listeners.click();
  assert.equal(ui.node('#checkout-transaction-dialog').open, true);
  assert.equal(ui.transactionInput.value, 'DRAFT');
  ui.transactionInput.value = 'CHANGED';
  ui.node('#checkout-transaction-dialog').listeners.cancel({ preventDefault() {} });
  assert.equal(ui.node('#checkout-transaction-dialog').open, false);
  assert.equal(ui.transactionInput.value, 'DRAFT');
  assert.equal(ui.node('#checkout-bank-id-status').textContent, 'Transaction ID: DRAFT');
  assert.equal(ui.node('#checkout-submit').disabled, false);
});


async function reviewPage({ checked = false, fail = false, refused = { error: 'Order failed.' } }) {
  function element(value = '') {
    return {
      value, checked, hidden: false, disabled: false, textContent: '', dataset: { placeUrl: '/checkout/place/', reviewItems: JSON.stringify([{ id: 'live-11:4', quantity: '2' }]) },
      listeners: {}, attributes: {}, elements: {},
      addEventListener(type, callback) { this.listeners[type] = callback; },
      focus() {}, reportValidity() { return true; },
      setAttribute(name, value) { this.attributes[name] = value; },
      removeAttribute(name) { delete this.attributes[name]; },
    };
  }
  const form = element();
  form.elements = {
    csrfmiddlewaretoken: element('test-token'),
    accept_terms: element(),
    accept_returns: element(),
  };
  form.elements.accept_terms.checked = checked;
  form.elements.accept_returns.checked = checked;
  const feedback = element();
  const agreementError = element();
  const submit = element();
  const note = element();
  const nodes = {
    '#review-place-form': form,
    '#review-feedback': feedback,
    '#review-agreement-error': agreementError,
    '#review-place-order': submit,
    '#review-submit-note': note,
  };
  const assigned = [];
  const requests = [];
  const storage = { 'retail-preview-basket-v2': JSON.stringify([['live-11:4', { quantity: 2, unit: 'each' }], ['live-99:1', { quantity: 1, unit: 'each' }]]) };
  const runtime = {
    document: {
      querySelector: selector => nodes[selector] || null,
      addEventListener() {},
    },
    window: { location: { assign(url) { assigned.push(url); } } },
    sessionStorage: {
      getItem(key) { return Object.prototype.hasOwnProperty.call(storage, key) ? storage[key] : null; },
      setItem(key, value) { storage[key] = value; },
    },
    fetch: async (url, options) => {
      requests.push({ url, body: JSON.parse(options.body) });
      if (fail) return { ok: false, headers: { get() { return 'application/json'; } }, json: async () => refused };
      return { ok: true, headers: { get() { return 'application/json'; } }, json: async () => ({ confirmation_url: '/checkout/orders/done/' }) };
    },
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../catalog/static/catalog/checkout/review.js'), 'utf8'), runtime);
  return { form, feedback, agreementError, submit, note, assigned, requests, storage };
}

test('review blocks placement until both agreements are checked', async () => {
  const ui = await reviewPage({ checked: false });
  await ui.form.listeners.submit({ preventDefault() {} });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(ui.requests.length, 0);
  assert.match(ui.agreementError.textContent, /Terms & Conditions/);
  assert.match(ui.agreementError.textContent, /Return Policy/);
  assert.equal(ui.agreementError.hidden, false);
});

test('review submits agreements and clears purchased cart items on success', async () => {
  const ui = await reviewPage({ checked: true });
  await ui.form.listeners.submit({ preventDefault() {} });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(ui.requests.length, 1);
  assert.deepEqual(ui.requests[0].body, { accept_terms: true, accept_returns: true });
  assert.equal(ui.assigned[0], '/checkout/orders/done/');
  const remaining = JSON.parse(ui.storage['retail-preview-basket-v2']);
  assert.deepEqual(remaining, [['live-99:1', { quantity: 1, unit: 'each' }]]);
});

test('review loads again with the new total when prices change', async () => {
  const ui = await reviewPage({ checked: true, fail: true, refused: { error: 'Prices changed.', review_url: '/checkout/review/' } });
  const basket = ui.storage['retail-preview-basket-v2'];
  await ui.form.listeners.submit({ preventDefault() {} });
  assert.deepEqual(ui.assigned, ['/checkout/review/']);
  assert.equal(ui.storage['retail-preview-basket-v2'], basket);
});

test('review shows the reason when an order is refused', async () => {
  const ui = await reviewPage({ checked: true, fail: true });
  await ui.form.listeners.submit({ preventDefault() {} });
  assert.deepEqual(ui.assigned, []);
  assert.equal(ui.feedback.textContent, 'Order failed.');
  assert.equal(ui.submit.disabled, false);
});

const discounted = {
  ...quote(), coupon: { code: 'SAVE10', title: 'Ten off', description: 'Weekend offer', percent: '10' },
  coupon_discount: '15.00', coupon_error: '', total: '335.00',
};

test('applying a coupon sends the code, shows the saving and submits it for review', async () => {
  const ui = await page({ payload: discounted, coupon: '' });
  ui.node('#checkout-coupon-input').value = ' save10 ';
  await ui.node('#checkout-coupon-apply').listeners.click();
  assert.equal(ui.request.coupon_code, 'save10');
  assert.equal(ui.request.phone, ui.form.elements.phone.value);
  assert.equal(ui.form.elements.coupon_code.value, 'SAVE10');
  assert.equal(ui.node('#checkout-coupon-title').textContent, 'SAVE10: Ten off');
  assert.equal(ui.node('#checkout-coupon-description').textContent, 'Weekend offer');
  assert.equal(ui.node('#checkout-coupon-discount-row').hidden, false);
  assert.equal(ui.node('#checkout-coupon-discount').textContent, '-PKR 15.00');
  assert.equal(ui.node('#checkout-total').textContent, 'PKR 335.00');
  await ui.submit();
  assert.equal(ui.request.details.coupon_code, 'SAVE10');
});

test('a rejected coupon is explained and cleared without blocking checkout', async () => {
  const payload = { ...quote(), coupon: null, coupon_discount: '0.00', coupon_error: 'This coupon code is not valid.' };
  const ui = await page({ payload, coupon: '' });
  ui.node('#checkout-coupon-input').value = 'NOPE';
  await ui.node('#checkout-coupon-apply').listeners.click();
  assert.equal(ui.node('#checkout-coupon-message').textContent, 'This coupon code is not valid.');
  assert.equal(ui.node('#checkout-coupon-input').attributes['aria-invalid'], 'true');
  assert.equal(ui.form.elements.coupon_code.value, '');
  assert.equal(ui.node('#checkout-coupon-discount-row').hidden, true);
  assert.equal(ui.node('#checkout-submit').disabled, false);
});

test('a saved coupon is quoted on load and can be removed', async () => {
  const ui = await page({ payload: discounted, coupon: 'SAVE10' });
  assert.equal(ui.request.coupon_code, 'SAVE10');
  assert.equal(ui.node('#checkout-coupon-applied').hidden, false);
  await ui.node('#checkout-coupon-remove').listeners.click();
  assert.equal(ui.request.coupon_code, '');
});

test('an empty coupon box asks for a code instead of requesting a quote', async () => {
  const ui = await page({ payload: quote(), coupon: '' });
  const before = ui.requests.length;
  await ui.node('#checkout-coupon-apply').listeners.click();
  assert.equal(ui.requests.length, before);
  assert.equal(ui.node('#checkout-coupon-message').textContent, 'Enter a coupon code.');
});
