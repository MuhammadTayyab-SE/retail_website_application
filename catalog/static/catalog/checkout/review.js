(() => {
  'use strict';
  const form = document.querySelector('#review-place-form');
  if (!form) return;
  const feedback = document.querySelector('#review-feedback');
  const agreementError = document.querySelector('#review-agreement-error');
  const submit = document.querySelector('#review-place-order');
  const note = document.querySelector('#review-submit-note');
  const terms = form.elements.accept_terms;
  const returns = form.elements.accept_returns;

  function showFeedback(message) {
    if (!feedback) return;
    feedback.textContent = message || '';
    feedback.hidden = !message;
    feedback.className = message ? 'review-feedback--error' : '';
    if (message) feedback.focus();
  }

  function showAgreementError(message) {
    if (!agreementError) return;
    agreementError.textContent = message || '';
    agreementError.hidden = !message;
  }

  function agreementsChecked() {
    return Boolean(terms?.checked && returns?.checked);
  }

  function updateAgreementState() {
    const missing = [];
    if (!terms?.checked) missing.push('Terms & Conditions');
    if (!returns?.checked) missing.push('Return Policy');
    if (!missing.length) {
      showAgreementError('');
      return true;
    }
    showAgreementError(`Please agree to the ${missing.join(' and ')} before placing your order.`);
    return false;
  }

  document.querySelector('[data-open-cart]')?.addEventListener('click', event => {
    const drawer = document.querySelector('.rtsb-cart-float-inner');
    if (drawer) {
      event.preventDefault();
      drawer.click();
    }
  });

  [terms, returns].forEach(field => {
    field?.addEventListener('change', () => {
      if (agreementsChecked()) showAgreementError('');
    });
  });

  async function post(url, data) {
    const response = await fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': form.elements.csrfmiddlewaretoken.value,
      },
      body: JSON.stringify(data),
    });
    if (!response.headers.get('Content-Type')?.includes('application/json')) {
      throw Error('The server could not place your order. Please try again.');
    }
    const payload = await response.json();
    if (!response.ok && !payload.review_url) throw Error(payload.error || 'The order could not be placed.');
    return payload;
  }

  function basketMatchesReview() {
    const quantityApi = globalThis.retailQuantity;
    const records = globalThis.retailBasketRecords?.();
    if (!quantityApi || !records) return false;
    let items;
    try { items = JSON.parse(form.dataset.reviewItems || '[]'); } catch { return false; }
    const basket = new Map(records);
    return basket.size === items.length && items.every(({ id, quantity }) => {
      const item = basket.get(id);
      return item && quantityApi.ticks(item.quantity, item.unit) === quantityApi.ticks(quantity, item.unit);
    });
  }

  function clearPurchasedItems() {
    // The server has already removed the purchased items from a signed-in customer's cart.
    if (globalThis.retailOwnedBasket) return;
    let items;
    try {
      items = JSON.parse(form.dataset.reviewItems || '[]');
    } catch {
      return;
    }
    if (!Array.isArray(items) || !items.length) return;
    const purchased = new Map(items.map(item => [item.id, item.quantity]));
    try {
      const quantityApi = globalThis.retailQuantity;
      const remaining = JSON.parse(sessionStorage.getItem('retail-preview-basket-v2') || '[]')
        .map(([id, item]) => {
          const bought = purchased.get(id);
          if (bought == null) return [id, item];
          if (quantityApi) {
            const left = quantityApi.ticks(item.quantity, item.unit) - quantityApi.ticks(bought, item.unit);
            return [id, { ...item, quantity: quantityApi.number(Math.max(0, left)) }];
          }
          const left = Number(item.quantity) - Number(bought);
          return [id, { ...item, quantity: left }];
        })
        .filter(([, item]) => Number(item.quantity) > 0);
      sessionStorage.setItem('retail-preview-basket-v2', JSON.stringify(remaining));
    } catch {
      /* The order exists even if browser storage became unavailable. */
    }
  }

  let cartChanged = false;
  document.addEventListener('snapshot:basket-changed', () => {
    // A signed-in customer's saved cart also announces itself when it finishes loading.
    if (!cartChanged && basketMatchesReview()) return;
    cartChanged = true;
    showFeedback('Your cart changed. Return to checkout to review the updated items and total.');
    submit.disabled = false;
    submit.textContent = 'Back to checkout';
    if (note) note.textContent = 'Your cart was changed after this review was loaded. Go back to checkout to continue.';
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (cartChanged) {
      window.location.assign(form.dataset.checkoutUrl || '/checkout/');
      return;
    }
    showFeedback('');
    if (!agreementsChecked()) {
      updateAgreementState();
      (terms?.checked ? returns : terms)?.focus();
      return;
    }
    if (!form.reportValidity()) return;
    submit.disabled = true;
    submit.textContent = 'Placing order…';
    if (note) note.textContent = 'Placing your order securely. Please do not refresh this page.';
    try {
      const data = await post(form.dataset.placeUrl, {
        accept_terms: Boolean(terms?.checked),
        accept_returns: Boolean(returns?.checked),
      });
      if (data.review_url) {
        // The price changed, so load the review again with the new total.
        window.location.assign(data.review_url);
        return;
      }
      clearPurchasedItems();
      window.location.assign(data.confirmation_url);
    } catch (error) {
      submit.disabled = false;
      submit.removeAttribute('aria-busy');
      submit.textContent = 'Place order';
      if (note) note.textContent = 'By placing your order, you confirm your details and the total shown above.';
      showFeedback(error.message);
    }
  });
})();
