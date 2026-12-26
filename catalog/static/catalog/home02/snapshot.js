/* Local interactions for the captured UI. No WordPress/AJAX services run here. */
(() => {
  'use strict';
  const dialog = document.querySelector('#snapshot-dialog');
  const title = document.querySelector('#snapshot-dialog-title');
  const message = document.querySelector('#snapshot-dialog-message');
  const quantities = globalThis.retailQuantity;
  const gallery = document.querySelector('.deal-thumbnails');
  gallery?.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    const image = button.querySelector('img');
    const main = document.querySelector('.deal-main-photo');
    main.src = image.src;
    main.alt = image.alt;
    gallery.querySelectorAll('button').forEach(option =>
      option.setAttribute('aria-pressed', String(option === button)));
  });
  const bundleCount = document.querySelector('[data-bundle-count]');
  function updateBundleTotal() {
    const price = cartPriceCents(document.querySelector('.deal-detail-card [data-cart-id]').dataset.cartSalePrice);
    document.querySelector('[data-bundle-total]').textContent = bundleCount.checkValidity()
      ? formatCartPrice(price * bundleCount.valueAsNumber) : 'Choose an available quantity';
  }
  if (bundleCount) {
    bundleCount.addEventListener('input', updateBundleTotal);
    document.addEventListener('DOMContentLoaded', updateBundleTotal);
  }
  const basket = new Map();
  const basketStorageKey = 'retail-preview-basket-v2';
  const cartDrawer = document.querySelector('#homepage-cart-drawer');
  const ownedCartUrl = cartDrawer?.dataset?.ownedCartUrl;
  const transferKey = 'retail-browser-cart-transfer';
  let ownedVersion;
  let ownedItems = [];
  let cartBusy = false;
  globalThis.retailBasketRecords = () => [...basket];
  globalThis.retailOwnedBasket = Boolean(ownedCartUrl);
  let staleBasket = false;
  try {
    staleBasket = !!sessionStorage.getItem('retail-preview-basket-v1');
    if (staleBasket) sessionStorage.removeItem('retail-preview-basket-v1');
    const saved = JSON.parse(sessionStorage.getItem(basketStorageKey) || '[]');
    if (!ownedCartUrl && Array.isArray(saved)) saved.forEach(record => {
      if (!Array.isArray(record) || record.length !== 2) return;
      const [id, item] = record;
      if (typeof id !== 'string' || !item || typeof item.name !== 'string') return;
      const unit = item.unit ?? 'each';
      const quantity = quantities.ticks(item.quantity, unit);
      if (!quantity || quantity > quantities.maximum
        || (item.stock != null && !quantities.ticks(item.stock, unit))
        || [item.price, item.salePrice].some(price => price != null
          && (!Number.isSafeInteger(price) || price < 0))) return;
      basket.set(id, { ...item, unit, quantity: quantities.number(
        Math.min(quantity, quantities.limit(item.stock, unit))) });
    });
  } catch { /* Storage may be blocked; the current-page preview still works. */ }
  function notifyBasketChanged() {
    if (typeof CustomEvent !== 'undefined') document.dispatchEvent(new CustomEvent('snapshot:basket-changed'));
  }
  function updateOwnedBasket(items) {
    basket.clear();
    items.forEach(([id, item]) => basket.set(id, { ...item }));
    renderCartDrawer();
    notifyBasketChanged();
  }
  async function ownedCartRequest(payload) {
    const response = await fetch(ownedCartUrl, payload ? {
      method: 'POST', credentials: 'same-origin', keepalive: true,
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': cartDrawer.dataset.cartCsrf },
      body: JSON.stringify(payload),
    } : { credentials: 'same-origin', cache: 'no-store' });
    if (!response.headers.get('Content-Type')?.includes('application/json')) {
      throw Error('Your saved cart is temporarily unavailable. Try refreshing the page.');
    }
    const data = await response.json();
    if (Array.isArray(data.items)) {
      ownedVersion = data.version;
      ownedItems = data.items;
      updateOwnedBasket(ownedItems);
    }
    if (!response.ok) throw Error(data.error || 'The cart could not be saved.');
    if (data.issues?.length) status(data.issues.join(' '));
  }
  async function loadOwnedBasket() {
    if (cartBusy) return;
    cartBusy = true;
    try {
      let saved = [];
      let token = '';
      try {
        saved = JSON.parse(sessionStorage.getItem(basketStorageKey) || '[]');
        token = sessionStorage.getItem(transferKey) || '';
      } catch { /* A disabled browser store leaves only the saved account cart. */ }
      const items = Array.isArray(saved) ? saved.flatMap(record => {
        const [id, item] = Array.isArray(record) ? record : [];
        if (typeof id !== 'string' || !item) return [];
        const amount = quantities.ticks(item.quantity, item.unit);
        return amount > 0 ? [{ id, quantity: quantities.text(amount) }] : [];
      }) : [];
      if (items.length) {
        if (!token) {
          token = globalThis.crypto.randomUUID();
          sessionStorage.setItem(transferKey, token);
        }
        await ownedCartRequest({ transfer: token, items: items.slice(0, 100) });
        sessionStorage.removeItem(basketStorageKey);
        sessionStorage.removeItem(transferKey);
        if (items.length > 100) status('Only the first 100 browser cart lines could be transferred.');
      } else await ownedCartRequest();
    } catch {
      status('Your saved cart could not be loaded. Open the cart to try again.');
    } finally {
      cartBusy = false;
    }
  }
  function cartCanEdit() {
    if (!ownedCartUrl || (ownedVersion !== undefined && !cartBusy)) return true;
    status(cartBusy ? 'Your cart is being updated.' : 'Loading your saved cart. Try again in a moment.');
    if (!cartBusy) void loadOwnedBasket();
    return false;
  }
  function saveBasket() {
    if (ownedCartUrl) {
      cartBusy = true;
      const items = [...basket].map(([id, item]) => ({
        id, quantity: quantities.text(quantities.ticks(item.quantity, item.unit)),
      }));
      void ownedCartRequest({ items, version: ownedVersion })
        .catch(error => {
          updateOwnedBasket(ownedItems);
          status(error.message === 'Failed to fetch' ? 'The cart could not be saved. Try again.' : error.message);
        })
        .finally(() => { cartBusy = false; });
      return;
    }
    try { sessionStorage.setItem(basketStorageKey, JSON.stringify([...basket])); }
    catch { /* Keep the current-page basket usable when storage is unavailable. */ }
    notifyBasketChanged();
  }
  function addBasketItem(id, item) {
    const unit = item.unit ?? 'each';
    const amount = quantities.ticks(item.quantity, unit);
    if (!amount) return false;
    const current = basket.get(id);
    const previous = quantities.ticks(current?.quantity ?? 0, unit);
    const total = Math.min(previous + amount, quantities.limit(item.stock, unit));
    if (total <= previous) return false;
    basket.set(id, { ...current, ...item, unit, quantity: quantities.number(total) });
    return true;
  }
  const favourites = new Map();
  const comparisons = new Map();
  let statusTimer;
  if (staleBasket) status('Your cart was updated. Add your items again from Shop.');

  const cartTriggers = document.querySelectorAll('.rtsb-cart-float-inner, .storefront-header-cart');
  let currentCartTrigger;
  let previousBodyOverflow;
  const formatCartPrice = cents => `PKR ${(cents / 100).toFixed(2)}`;
  function cartPriceCents(value) {
    if (!/^\d+(\.\d{1,2})?$/.test(value || '')) return null;
    const [whole, fraction = ''] = value.split('.');
    const cents = Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
    return Number.isSafeInteger(cents) ? cents : null;
  }
  function renderCartDrawer() {
    if (!cartDrawer) return;
    const empty = basket.size === 0;
    cartDrawer.querySelector('.homepage-cart-empty').hidden = !empty;
    const list = cartDrawer.querySelector('.homepage-cart-items');
    list.hidden = empty;
    list.replaceChildren();
    let total = 0;
    let pricesKnown = true;
    basket.forEach((item, id) => {
      const row = document.createElement('li');
      row.className = 'homepage-cart-item';
      row.dataset.cartId = id;
      if (item.image) {
        const image = document.createElement('img');
        image.src = item.image;
        image.alt = item.name;
        image.width = 72;
        image.height = 88;
        image.className = 'homepage-cart-item-image';
        row.append(image);
      } else {
        const placeholder = document.createElement('span');
        placeholder.className = 'homepage-cart-item-image-missing';
        placeholder.textContent = 'No photo';
        row.append(placeholder);
      }
      const details = document.createElement('div');
      details.className = 'homepage-cart-item-details';
      const name = document.createElement('h3');
      name.textContent = item.name;
      details.append(name);
      if (item.description) {
        const description = document.createElement('p');
        description.className = 'homepage-cart-item-description';
        description.textContent = item.description;
        description.title = item.description;
        details.append(description);
      }
      const prices = document.createElement('div');
      prices.className = 'homepage-cart-item-prices';
      const unitPrice = item.salePrice ?? item.price;
      if (item.salePrice != null && item.price != null) {
        const regular = document.createElement('del');
        regular.textContent = formatCartPrice(item.price * (item.components ? item.quantity : 1));
        prices.append(regular);
      }
      const current = document.createElement('strong');
      current.textContent = unitPrice == null ? 'Price unavailable' : formatCartPrice(unitPrice * (item.components ? item.quantity : 1));
      prices.append(current);
      details.append(prices);
      if (item.components) {
        const contents = document.createElement('details');
        const heading = document.createElement('summary');
        heading.textContent = 'Included per bundle';
        contents.append(heading, document.createTextNode(item.components));
        details.append(contents);
        const saving = document.createElement('p');
        saving.textContent = 'Save ' + formatCartPrice((item.price - unitPrice) * item.quantity);
        details.append(saving);
      }
      const line = quantities.lineCents(unitPrice, item.quantity, item.unit);
      if (line === null || !Number.isSafeInteger(total + line)) pricesKnown = false;
      else total += line;
      const controls = document.createElement('div');
      controls.className = 'homepage-cart-item-controls';
      for (const action of ['decrease', 'increase', 'remove']) {
        const button = document.createElement('button');
        button.type = 'button';
        button.dataset.cartAction = action;
        button.setAttribute('aria-label', `${action === 'remove' ? 'Delete' : action === 'increase' ? 'Increase quantity of' : 'Decrease quantity of'} ${item.name}`);
        if (action === 'remove') {
          const icon = document.createElement('i');
          icon.className = 'fas fa-trash-alt';
          icon.setAttribute('aria-hidden', 'true');
          button.title = `Delete ${item.name}`;
          button.append(icon);
        } else button.textContent = action === 'increase' ? '+' : '−';
        const amount = quantities.ticks(item.quantity, item.unit);
        const step = quantities.step(item.unit);
        button.disabled = (action === 'decrease' && amount <= step)
          || (action === 'increase' && amount + step > quantities.limit(item.stock, item.unit));
        controls.append(button);
        if (action === 'decrease') {
          const quantity = document.createElement('span');
          quantity.className = 'homepage-cart-item-quantity';
          quantity.textContent = quantities.label(item.quantity, item.unit);
          quantity.setAttribute('aria-label', `Quantity: ${quantity.textContent}`);
          controls.append(quantity);
        }
      }
      details.append(controls);
      row.append(details);
      list.append(row);
    });
    document.querySelectorAll('.rtsb-cart-icon-num').forEach(counter => {
      counter.textContent = quantities.count(basket.values());
    });
    cartDrawer.querySelector('.homepage-cart-clear').disabled = empty;
    cartDrawer.querySelector('.homepage-cart-checkout')?.setAttribute('aria-disabled', String(empty));
    cartDrawer.querySelectorAll('[data-cart-subtotal], [data-cart-total]').forEach(amount => {
      amount.textContent = pricesKnown ? formatCartPrice(total) : 'Not calculated';
    });
  }
  function editBasket(action, id, limit) {
    if (!cartCanEdit()) return false;
    if (action === 'clear') basket.clear();
    else {
      const item = basket.get(id);
      if (!item) return;
      if (action === 'remove') basket.delete(id);
      else {
        const step = quantities.step(item.unit);
        const current = quantities.ticks(item.quantity, item.unit);
        const maximum = Math.min(quantities.limit(item.stock, item.unit), quantities.limit(limit, item.unit));
        if (action === 'increase' && current + step <= maximum) item.quantity = quantities.number(current + step);
        else if (action === 'decrease' && current > step) item.quantity = quantities.number(current - step);
        else return;
      }
    }
    saveBasket();
    renderCartDrawer();
    return true;
  }
  document.addEventListener('snapshot:edit-cart', event => {
    const { action, id, limit } = event.detail || {};
    editBasket(action, id, limit);
  });
  if (cartDrawer && cartTriggers.length) {
    cartDrawer.querySelector('.homepage-cart-checkout')?.addEventListener('click', event => {
      if (!basket.size || (ownedCartUrl && cartBusy)) event.preventDefault();
    });
    cartTriggers.forEach(trigger => {
      trigger.setAttribute('aria-haspopup', 'dialog');
      trigger.setAttribute('aria-controls', 'homepage-cart-drawer');
      trigger.setAttribute('aria-expanded', 'false');
      if (trigger.tagName !== 'BUTTON') {
        trigger.setAttribute('role', 'button');
        trigger.setAttribute('tabindex', '0');
        trigger.setAttribute('aria-label', 'Open basket');
        trigger.addEventListener('keydown', event => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            trigger.click();
          }
        });
      }
      trigger.addEventListener('click', () => {
        if (cartDrawer.open) return;
        if (ownedCartUrl && ownedVersion === undefined) void loadOwnedBasket();
        currentCartTrigger = trigger;
        renderCartDrawer();
        previousBodyOverflow = document.body.style.overflow;
        cartDrawer.showModal();
        document.body.style.overflow = 'hidden';
        trigger.setAttribute('aria-expanded', 'true');
        cartDrawer.querySelector('.homepage-cart-close').focus();
      });
    });
    cartDrawer.querySelector('.homepage-cart-close').addEventListener('click', () => cartDrawer.close());
    cartDrawer.querySelector('.homepage-cart-items').addEventListener('click', event => {
      const button = event.target.closest('[data-cart-action]');
      if (!button || button.disabled) return;
      const id = button.closest('[data-cart-id]').dataset.cartId;
      const action = button.dataset.cartAction;
      editBasket(action, id);
      const list = cartDrawer.querySelector('.homepage-cart-items');
      const updated = [...list.children].find(row => row.dataset.cartId === id);
      const focusTarget = updated?.querySelector(`[data-cart-action="${action}"]`);
      if (focusTarget && !focusTarget.disabled) focusTarget.focus();
      else if (updated) updated.querySelector('[data-cart-action="remove"]').focus();
      else if (list.children.length) list.children[0].querySelector('[data-cart-action="remove"]').focus();
      else cartDrawer.querySelector('.homepage-cart-shopping').focus();
      status(action === 'remove' ? 'Product removed from preview basket' : 'Preview basket quantity updated');
    });
    cartDrawer.addEventListener('click', event => {
      if (event.target !== cartDrawer) return;
      const bounds = cartDrawer.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX > bounds.right
        || event.clientY < bounds.top || event.clientY > bounds.bottom) cartDrawer.close();
    });
    cartDrawer.addEventListener('close', () => {
      document.body.style.overflow = previousBodyOverflow;
      currentCartTrigger?.setAttribute('aria-expanded', 'false');
      currentCartTrigger?.focus();
    });
    cartDrawer.querySelector('.homepage-cart-clear').addEventListener('click', () => {
      if (!editBasket('clear')) return;
      cartDrawer.querySelector('.homepage-cart-shopping').focus();
      status('Preview basket cleared');
    });
  }

  renderCartDrawer();
  if (ownedCartUrl) {
    void loadOwnedBasket();
    window.addEventListener('pageshow', event => {
      if (!event.persisted) return;
      ownedVersion = undefined;
      ownedItems = [];
      updateOwnedBasket([]);
      void loadOwnedBasket();
    });
  }

  const heroSlider = document.querySelector('#homepage-hero-slider');
  if (heroSlider && window.Swiper && heroSlider.querySelectorAll('.swiper-slide').length > 1) {
    const motionPreference = window.matchMedia('(prefers-reduced-motion: reduce)');
    let heroVisible = false;
    let heroHovered = false;
    const hero = new window.Swiper(heroSlider, {
      slidesPerView: 1,
      loop: true,
      speed: motionPreference.matches ? 0 : 650,
      autoplay: motionPreference.matches ? false : { delay: 6000, disableOnInteraction: false },
      navigation: { prevEl: heroSlider.querySelector('.homepage-hero-prev'), nextEl: heroSlider.querySelector('.homepage-hero-next') },
      pagination: { el: heroSlider.querySelector('.homepage-hero-pagination'), clickable: true },
      a11y: { enabled: true, prevSlideMessage: 'Previous promotion', nextSlideMessage: 'Next promotion' },
    });
    function updateHeroAutoplay() {
      hero.params.speed = motionPreference.matches ? 0 : 650;
      if (motionPreference.matches || document.hidden || !heroVisible || heroHovered || heroSlider.matches(':focus-within')) {
        hero.autoplay.stop();
      } else {
        hero.params.autoplay = { delay: 6000, disableOnInteraction: false };
        hero.autoplay.start();
      }
    }
    heroSlider.addEventListener('pointerenter', event => {
      if (event.pointerType !== 'mouse') return;
      heroHovered = true;
      updateHeroAutoplay();
    });
    heroSlider.addEventListener('pointerleave', () => { heroHovered = false; updateHeroAutoplay(); });
    heroSlider.addEventListener('focusin', updateHeroAutoplay);
    heroSlider.addEventListener('focusout', () => setTimeout(updateHeroAutoplay, 0));
    document.addEventListener('visibilitychange', updateHeroAutoplay);
    motionPreference.addEventListener('change', updateHeroAutoplay);
    new IntersectionObserver(entries => {
      heroVisible = entries[0].isIntersecting;
      updateHeroAutoplay();
    }).observe(heroSlider);
    updateHeroAutoplay();
  }

  const categoryTrack = document.querySelector('#homepage-category-track');
  if (categoryTrack) {
    const previous = document.querySelector('.homepage-category-arrow-prev');
    const next = document.querySelector('.homepage-category-arrow-next');
    const categoryPanel = categoryTrack.parentElement;
    const mobileCategories = window.matchMedia('(max-width: 1024px)');
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    let categoryTimer;
    let categoryHovered = false;
    let categoryDragging = false;
    let categoryVisible = false;
    function updateCategoryArrows() {
      previous.disabled = categoryTrack.scrollLeft <= 2;
      next.disabled = categoryTrack.scrollLeft + categoryTrack.clientWidth >= categoryTrack.scrollWidth - 2;
    }
    function moveCategories(direction) {
      const card = [...categoryTrack.querySelectorAll('.rtsb-category-grid')]
        .find(item => item.getClientRects().length);
      if (!card) return;
      const gap = parseFloat(getComputedStyle(categoryTrack).columnGap) || 0;
      categoryTrack.scrollBy({
        left: direction * (card.getBoundingClientRect().width + gap),
        behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
      });
    }
    function scheduleCategoryAdvance() {
      clearTimeout(categoryTimer);
      if (!mobileCategories.matches || reducedMotion.matches || document.hidden || !categoryVisible
        || categoryHovered || categoryDragging || categoryPanel.matches(':focus-within')
        || categoryTrack.scrollWidth <= categoryTrack.clientWidth + 2) return;
      categoryTimer = setTimeout(() => {
        if (next.disabled) categoryTrack.scrollTo({ left: 0, behavior: 'smooth' });
        else moveCategories(1);
        scheduleCategoryAdvance();
      }, 6000);
    }
    categoryPanel.addEventListener('pointerenter', event => {
      if (event.pointerType !== 'mouse') return;
      categoryHovered = true;
      scheduleCategoryAdvance();
    });
    categoryPanel.addEventListener('pointerleave', () => {
      categoryHovered = false;
      scheduleCategoryAdvance();
    });
    categoryPanel.addEventListener('pointerdown', () => {
      categoryDragging = true;
      scheduleCategoryAdvance();
    });
    ['pointerup', 'pointercancel'].forEach(name => window.addEventListener(name, () => {
      if (!categoryDragging) return;
      categoryDragging = false;
      scheduleCategoryAdvance();
    }));
    categoryPanel.addEventListener('focusin', scheduleCategoryAdvance);
    categoryPanel.addEventListener('focusout', () => setTimeout(scheduleCategoryAdvance, 0));
    document.addEventListener('visibilitychange', scheduleCategoryAdvance);
    mobileCategories.addEventListener('change', scheduleCategoryAdvance);
    reducedMotion.addEventListener('change', scheduleCategoryAdvance);
    new IntersectionObserver(entries => {
      categoryVisible = entries[0].isIntersecting;
      scheduleCategoryAdvance();
    }).observe(categoryTrack);
    previous.addEventListener('click', () => moveCategories(-1));
    next.addEventListener('click', () => moveCategories(1));
    categoryTrack.addEventListener('scroll', updateCategoryArrows, { passive: true });
    categoryTrack.addEventListener('keydown', event => {
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault();
        moveCategories(event.key === 'ArrowLeft' ? -1 : 1);
      }
    });
    new ResizeObserver(() => {
      updateCategoryArrows();
      scheduleCategoryAdvance();
    }).observe(categoryTrack);
    updateCategoryArrows();
  }

  document.addEventListener('snapshot:add-items', event => {
    if (!cartCanEdit()) return;
    event.detail.forEach(item => {
      addBasketItem(item.id, item);
    });
    saveBasket();
    document.querySelectorAll('.rtsb-cart-icon-num').forEach(counter => {
      counter.textContent = quantities.count(basket.values());
    });
    if (cartDrawer?.open) renderCartDrawer();
    status('Selected options added to preview basket');
  });

  function showDialog(heading, description) {
    title.textContent = heading;
    message.textContent = description;
    dialog.querySelectorAll('.snapshot-product-image').forEach(image => image.remove());
    if (!dialog.open) dialog.showModal();
  }

  function status(text) {
    const output = document.querySelector('#snapshot-status');
    if (!output) return;
    output.textContent = text;
    output.hidden = false;
    clearTimeout(statusTimer);
    statusTimer = setTimeout(() => { output.hidden = true; }, 2500);
  }

  function initializeProductCarousel(element) {
    const options = JSON.parse(element.dataset.options || '{}');
    const widget = element.closest('.rtsb-elementor-container');
    const nextEl = widget.querySelector('.swiper-button-next');
    const prevEl = widget.querySelector('.swiper-button-prev');
    if (nextEl && prevEl) options.navigation = { nextEl, prevEl };
    options.a11y = { enabled: true };
    if (window.Swiper) {
      const slider = new window.Swiper(element, options);
      if (options.autoplay) {
        const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
        let visible = false;
        let hovered = false;
        function updateAutoplay() {
          slider.params.speed = reducedMotion.matches ? 0 : options.speed;
          if (slider.isLocked || reducedMotion.matches || !visible || hovered
            || document.hidden || element.matches(':focus-within')) {
            slider.autoplay.stop();
          } else {
            slider.autoplay.start();
          }
        }
        element.addEventListener('pointerenter', event => {
          if (event.pointerType !== 'mouse') return;
          hovered = true;
          updateAutoplay();
        });
        element.addEventListener('pointerleave', () => { hovered = false; updateAutoplay(); });
        element.addEventListener('focusin', updateAutoplay);
        element.addEventListener('focusout', () => setTimeout(updateAutoplay, 0));
        document.addEventListener('visibilitychange', updateAutoplay);
        reducedMotion.addEventListener('change', updateAutoplay);
        slider.on('lock unlock', updateAutoplay);
        new IntersectionObserver(([entry]) => {
          visible = entry.isIntersecting;
          updateAutoplay();
        }).observe(element);
        updateAutoplay();
      }
      element.classList.add('rtsb-swiper-initialized');
    }
    element.classList.remove('slider-loading');
  }
  document.querySelectorAll('.rtsb-carousel-slider').forEach(initializeProductCarousel);

  const categoryFeed = document.querySelector('[data-homepage-category-feed]');
  if (categoryFeed) {
    const urls = JSON.parse(categoryFeed.querySelector('#homepage-category-section-urls').textContent);
    const loader = categoryFeed.querySelector('[data-homepage-category-loader]');
    const message = loader.querySelector('[role="status"]');
    const button = loader.querySelector('button');
    const floatingBasket = document.querySelector('#rtsb-cart-float-menu');
    const weeklyGrid = document.querySelector('#deal-of-the-week .homepage-deals-collection');
    const header = document.querySelector('#masthead');
    let loading = false;
    let cartShift = 0;
    let cartFrame = 0;

    function keepCategoryArtworkClickable() {
      if (!floatingBasket || cartFrame) return;
      cartFrame = window.requestAnimationFrame(() => {
        cartFrame = 0;
        const basket = floatingBasket.getBoundingClientRect();
        if (!basket.height) return;
        const originalTop = basket.top - cartShift;
        const gap = 8;
        const artwork = Array.from(categoryFeed.querySelectorAll('.retail-banner-category'));
        if (weeklyGrid) artwork.push(weeklyGrid);
        const banners = artwork.map(banner => banner.getBoundingClientRect())
          .filter(box => box.right > basket.left && box.left < basket.right
            && box.bottom > 0 && box.top < window.innerHeight);
        const overlaps = top => banners.some(box =>
          top < box.bottom + gap && top + basket.height > box.top - gap);
        let shift = 0;
        if (overlaps(originalTop)) {
          // Move to the closest gap that keeps the basket clear of the sticky header.
          const minTop = Math.max(0, header?.getBoundingClientRect().bottom ?? 0) + gap;
          const maxTop = window.innerHeight - basket.height - gap;
          const candidates = banners.flatMap(box => [box.top - basket.height - gap, box.bottom + gap]);
          const nearest = candidates
            .filter(top => top >= minTop && top <= maxTop && !overlaps(top))
            .sort((left, right) => Math.abs(left - originalTop) - Math.abs(right - originalTop))[0];
          if (nearest !== undefined) shift = nearest - originalTop;
        }
        if (shift !== cartShift) {
          cartShift = shift;
          floatingBasket.style.setProperty('--category-cart-shift', `${shift}px`);
        }
      });
    }
    keepCategoryArtworkClickable();
    window.addEventListener('scroll', keepCategoryArtworkClickable, { passive: true });
    window.addEventListener('resize', keepCategoryArtworkClickable);
    const observer = window.IntersectionObserver ? new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) loadNextCategory();
    }, { rootMargin: '0px 0px 160px' }) : null;

    async function loadNextCategory() {
      if (loading || !urls.length) return;
      loading = true;
      observer?.unobserve(loader);
      button.disabled = true;
      message.textContent = '';
      const indicatorTimer = setTimeout(() => {
        loader.classList.add('is-loading');
        message.textContent = 'Loading categories…';
      }, 250);
      try {
        const response = await fetch(urls[0]);
        // A category can be removed or emptied after the homepage is rendered.
        if (response.status !== 204 && response.status !== 404) {
          if (!response.ok) throw new Error('Category request failed');
          const template = document.createElement('template');
          template.innerHTML = await response.text();
          const section = template.content.firstElementChild;
          const carousel = section?.querySelector('.rtsb-carousel-slider');
          if (!section?.matches('.homepage-category-section') || !carousel) {
            throw new Error('Invalid category section');
          }
          loader.before(section);
          initializeProductCarousel(carousel);
          keepCategoryArtworkClickable();
        }
        urls.shift();
      } catch {
        message.textContent = 'Could not load the next category.';
        button.textContent = 'Retry';
        button.hidden = false;
        return;
      } finally {
        clearTimeout(indicatorTimer);
        loader.classList.remove('is-loading');
        loading = false;
        button.disabled = false;
      }
      message.textContent = '';
      button.textContent = 'Load next category';
      button.hidden = !!observer;
      if (urls.length) observer?.observe(loader);
      else loader.remove();
    }

    loader.hidden = false;
    button.hidden = !!observer;
    button.addEventListener('click', loadNextCategory);
    observer?.observe(loader);
  }

  document.querySelectorAll('.elementor-invisible').forEach(element => {
    element.classList.remove('elementor-invisible');
  });
  document.body.classList.replace('woocommerce-no-js', 'woocommerce-js');
  document.querySelectorAll('.rtsb-products-container .price-wrapper').forEach(host => {
    if (host.querySelector('.retail-price-line') || !host.querySelector('.rtsb-promotion')) return;
    const line = document.createElement('div');
    line.className = 'retail-price-line';
    line.append(...host.childNodes);
    host.append(line);
  });
  const priceLines = [...document.querySelectorAll('.retail-price-line')];
  function fitPriceLine(line) {
    // Measure the unwrapped group before choosing the two-line sale layout.
    line.classList.remove('retail-price-wrap');
    const available = line.parentElement.clientWidth;
    const natural = line.offsetWidth;
    if (!document.body.classList.contains('page-id-178')) {
      if (available > 0 && natural > 0) {
        line.style.setProperty('--retail-price-scale', Math.min(1, available / natural));
      }
      return;
    }
    line.classList.toggle('retail-price-wrap', available > 0 && natural > available
      && !!line.querySelector('.rtsb-promotion'));
  }
  const priceObserver = new ResizeObserver(entries => {
    entries.forEach(entry => {
      const line = entry.target.querySelector('.retail-price-line');
      if (line) fitPriceLine(line);
    });
  });
  priceLines.forEach(line => {
    line.parentElement.classList.add('retail-price-host');
    priceObserver.observe(line.parentElement);
    fitPriceLine(line);
  });
  document.fonts.ready.then(() => priceLines.forEach(fitPriceLine));
  document.querySelectorAll(
    '#rtsb-container-973080080 .product-title a, '
    + '#rtsb-container-973080080 .rtsb-single-cat a, '
    + '#rtsb-container-973080080 .price-wrapper, '
    + '#rtsb-container-973080080 .homepage-stock, '
    + '#rtsb-container-882578271 .product-title a'
  ).forEach(element => {
    element.title = element.textContent.replace(/\s+/g, ' ').trim();
  });
  const bestSelling = document.querySelector('.elementor-element-9f402fa');
  const bestSellingHeading = document.querySelector('.elementor-element-7fe13bc');
  const trending = document.querySelector('.elementor-element-2744989');
  const trendingHeading = document.querySelector('.elementor-element-0756d00');
  if (bestSelling && bestSellingHeading && trending && trendingHeading) {
    const desktop = window.matchMedia('(min-width: 1025px)');
    function matchProductSectionHeights() {
      if (!desktop.matches) {
        bestSelling.style.removeProperty('--best-selling-height');
        return;
      }
      const height = trending.getBoundingClientRect().bottom
        - bestSellingHeading.getBoundingClientRect().top
        - bestSellingHeading.getBoundingClientRect().height;
      bestSelling.style.setProperty('--best-selling-height', `${Math.max(0, height)}px`);
    }
    const sectionObserver = new ResizeObserver(matchProductSectionHeights);
    [trending, trendingHeading, bestSellingHeading,
      document.querySelector('.elementor-element-bf7cf88'),
      document.querySelector('.elementor-element-dd67aff')
    ].filter(Boolean).forEach(element => sectionObserver.observe(element));
    desktop.addEventListener('change', matchProductSectionHeights);
    window.addEventListener('resize', matchProductSectionHeights);
    matchProductSectionHeights();
  }
  document.querySelectorAll('.rtsb-cart-icon-num').forEach(counter => {
    counter.textContent = quantities.count(basket.values());
  });
  document.querySelectorAll('.sidebarBtn').forEach(toggle => {
    toggle.setAttribute('role', 'button');
    toggle.setAttribute('tabindex', '0');
    toggle.setAttribute('aria-label', 'Toggle mobile navigation');
    toggle.setAttribute('aria-expanded', 'false');
    toggle.addEventListener('keydown', event => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        toggle.click();
      }
    });
  });

  function filterProducts(category, query = '') {
    const widget = document.querySelector('[data-layout="zilly-slider-layout1"]');
    if (!widget) return;
    let shown = 0;
    widget.querySelectorAll('.rtsb-product').forEach(product => {
      const name = product.querySelector('.product-title')?.textContent.toLowerCase() || '';
      const matches = (!category || product.dataset.categoryId === String(category))
        && name.includes(query.toLowerCase());
      product.toggleAttribute('data-snapshot-hidden', !matches);
      if (matches) shown++;
    });
    const slider = widget.querySelector('.rtsb-carousel-slider');
    slider?.swiper?.update();
    slider?.swiper?.slideTo(0, 0);
    widget.scrollIntoView({ behavior: 'smooth', block: 'start' });
    status(shown ? `${shown} matching products` : 'No matching preview products. Select All to reset.');
  }

  document.querySelectorAll('.rtsb-filter-button-item:not(a)').forEach(button => {
    button.setAttribute('role', 'button');
    button.tabIndex = 0;
    button.addEventListener('keydown', event => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        button.click();
      }
    });
  });
  document.addEventListener('submit', event => {
    if (event.target.hasAttribute('data-shop-filters') ||
        event.target.hasAttribute('data-checkout-form') ||
        event.target.hasAttribute('data-live-form')) return;
    event.preventDefault();
    const search = event.target.querySelector('input[name="s"], input[name="q"]');
    if (search) {
      const category = event.target.querySelector('[name="category"], [name="product_cat"]')?.value || '';
      if (event.target.dataset.liveCatalogue) {
        const parameters = new URLSearchParams({ q: search.value.trim() });
        if (category) parameters.set('category', category);
        window.location.href = `${event.target.dataset.liveCatalogue}?${parameters}#products`;
        return;
      }
      filterProducts(category, search.value.trim());
    } else {
      showDialog('Store integration pending', 'This preview does not submit information. The form will be connected during dynamic integration.');
    }
  }, true);

  function closeCategoryMenus(except = null) {
    document.querySelectorAll('.category-search-dropdown-js .dropdown').forEach(dropdown => {
      if (dropdown === except) return;
      dropdown.querySelector('.rt-drop-menu')?.classList.remove('show');
      dropdown.querySelector('.cat-toggle')?.setAttribute('aria-expanded', 'false');
    });
  }
  const mobileMenuToggle = document.querySelector('.sidebarBtn');
  function setMobileMenu(open) {
    document.body.classList.toggle('snapshot-menu-open', open);
    mobileMenuToggle?.setAttribute('aria-expanded', String(open));
  }
  document.addEventListener('keydown', event => {
    const dropdown = event.target.closest('.category-search-dropdown-js .dropdown');
    if (event.key === 'Escape' && event.target.closest('#storefront-mobile-menu')
      && !dropdown?.querySelector('.rt-drop-menu.show')) {
      setMobileMenu(false);
      mobileMenuToggle?.focus();
      return;
    }
    if (!dropdown) return;
    if (event.key === 'Escape') {
      closeCategoryMenus();
      dropdown.querySelector('.cat-toggle').focus();
    } else if (event.key === 'ArrowDown' && event.target.closest('.cat-toggle')) {
      event.preventDefault();
      if (event.target.closest('.cat-toggle').getAttribute('aria-expanded') !== 'true') {
        event.target.closest('.cat-toggle').click();
      }
      dropdown.querySelector('.rt-drop-menu a')?.focus();
    }
  });
  document.addEventListener('click', event => {
    if (!event.target.closest('.category-search-dropdown-js .dropdown')) closeCategoryMenus();
    const categoryToggle = event.target.closest('.cat-toggle');
    if (categoryToggle) {
      const dropdown = categoryToggle.closest('.dropdown');
      closeCategoryMenus(dropdown);
      const menu = dropdown.querySelector('.rt-drop-menu');
      const open = menu.classList.toggle('show');
      categoryToggle.setAttribute('aria-expanded', String(open));
      return;
    }
    const categoryOption = event.target.closest('[data-search-category]');
    if (categoryOption && !(event.ctrlKey || event.metaKey || event.shiftKey || event.altKey)) {
      const form = categoryOption.closest('form') || document.querySelector('#shop-header-search');
      const query = form?.querySelector('[name="q"]');
      if (!query?.value.trim()) return;
      event.preventDefault();
      const category = form.querySelector('[name="category"]');
      category.value = categoryOption.dataset.searchCategory;
      category.disabled = !category.value;
      const label = categoryOption.closest('.dropdown, .menu-product-category').querySelector('.cat-label');
      label.textContent = categoryOption.textContent.trim();
      label.title = label.textContent;
      closeCategoryMenus();
      query.focus();
      return;
    }
    if (event.target.closest('.snapshot-dialog-close')) { dialog.close(); return; }
    const mobileToggle = event.target.closest('.sidebarBtn');
    if (mobileToggle) {
      setMobileMenu(!document.body.classList.contains('snapshot-menu-open'));
      return;
    }
    if (event.target.closest('#storefront-mobile-menu nav a')) setMobileMenu(false);
    const filter = event.target.closest('.rtsb-filter-button-item');
    if (filter) {
      if (filter.hasAttribute('data-live-catalogue')) return;
      event.preventDefault();
      const group = filter.closest('.rtsb-filter-item-wrap');
      group.querySelectorAll('.selected').forEach(item => item.classList.remove('selected'));
      filter.classList.add('selected');
      const term = filter.dataset.term;
      filterProducts(term === 'all' ? '' : term);
      return;
    }
    const control = event.target.closest('a, button');
    if (!control || control.closest('#snapshot-dialog, #homepage-cart-drawer')) return;
    if (control.closest('#product-lightbox')) return;
    if (control.closest('.product-page') && !control.closest('.similar-products .shop-product')) return;
    if (control.hasAttribute('data-product-page')) return;
    if (control.hasAttribute('data-live-catalogue') || control.hasAttribute('data-live-shop')) return;
    const href = control.getAttribute('href') || '';
    const classes = control.className || '';
    const product = control.closest('.rtsb-product, .shop-product');
    const productTitle = product?.querySelector('.product-title')?.textContent.trim() || 'Product';
    const id = product?.dataset.id || productTitle;

    if (/add_to_cart|add-to-cart/.test(classes + href)) {
      event.preventDefault();
      if (!cartCanEdit()) return;
      const data = control.closest('.homepage-card-actions')?.dataset || product?.dataset;
      if (control.dataset?.cartId?.startsWith('deal-')) {
        const dealCard = control.closest('.homepage-deal-card, .deal-detail-card');
        if (bundleCount && !bundleCount.reportValidity()) return;
        const item = {
          name: dealCard?.querySelector('h3, h1')?.textContent.trim() || 'Bundle deal',
          unit: 'each',
          quantity: bundleCount?.valueAsNumber ?? 1,
          components: control.dataset.components,
          description: control.dataset.cartDescription || '',
          image: (dealCard?.querySelector('.homepage-deal-image img, .deal-thumbnails button:first-child img') || dealCard?.querySelector('.deal-main-photo'))?.src || '',
          price: cartPriceCents(control.dataset.cartPrice),
          salePrice: cartPriceCents(control.dataset.cartSalePrice),
          stock: control.dataset.cartStock == null ? null : Number(control.dataset.cartStock),
        };
        const dealId = control.dataset.cartId;
        if ((basket.get(dealId)?.quantity || 0) + item.quantity > item.stock || !addBasketItem(dealId, item)) {
          status('Available bundle limit reached');
          return;
        }
        saveBasket();
        document.querySelectorAll('.rtsb-cart-icon-num').forEach(counter => {
          counter.textContent = quantities.count(basket.values());
        });
        status('Added bundle deal to preview basket');
        return;
      }
      // Cached templates and older cards may lack the new data attributes.
      // Read their already-rendered prices without recalculating discounts.
      const priceHost = product?.querySelector('.homepage-featured-price, .product-price');
      const displayedPrice = selector => {
        const label = priceHost?.querySelector(selector)?.textContent || '';
        return cartPriceCents(label.replace(/^\s*PKR\s*/, '').replace(/,/g, '').trim());
      };
      const unit = data?.cartUnit ?? 'each';
      const item = {
        name: productTitle, unit, quantity: 1,
        description: data?.cartDescription || '',
        image: product?.querySelector('.homepage-featured-photo img, .rtsb-product-image, .rtsb-product-img img')?.src || '',
        price: cartPriceCents(data?.cartPrice) ?? displayedPrice('del .amount, .price > .amount'),
        salePrice: data?.cartSalePrice !== undefined
          ? cartPriceCents(data.cartSalePrice) : displayedPrice('ins .amount'),
        stock: data?.cartStock == null ? null : Number(data.cartStock),
      };
      if (!addBasketItem(id, item)) {
        status('Available stock limit reached');
        return;
      }
      saveBasket();
      document.querySelectorAll('.rtsb-cart-icon-num').forEach(counter => {
        counter.textContent = quantities.count(basket.values());
      });
      status('Added to preview basket');
      return;
    }
    if (product && /wishlist/.test(classes)) {
      event.preventDefault();
      if (favourites.has(id)) favourites.delete(id); else favourites.set(id, productTitle);
      control.setAttribute('aria-pressed', String(favourites.has(id)));
      document.querySelectorAll('.rtsb-wishlist-counter').forEach(counter => { counter.textContent = favourites.size; });
      status(favourites.has(id) ? 'Added to wishlist' : 'Removed from wishlist');
      return;
    }
    if (product && control.classList.contains('rtsb-compare-btn')) {
      event.preventDefault();
      comparisons.set(id, `${productTitle}\n${product.querySelector('.product-price')?.textContent.trim() || ''}`);
      showDialog('Compare products', [...comparisons.values()].join('\n\n'));
      return;
    }
    if (/cart-icon|cart-float/.test(classes) || /\/cart\//.test(href)) {
      event.preventDefault();
      if (cartDrawer && cartTriggers.length) {
        if (!cartDrawer.open) cartTriggers[0].click();
        return;
      }
      showDialog('Your basket', basket.size ? [...basket.values()].map(item => `${item.name} × ${item.quantity}`).join('\n\n') : 'Your basket is empty.');
      return;
    }
    if (/\/wishlist\//.test(href)) {
      event.preventDefault();
      showDialog('Your wishlist', favourites.size ? [...favourites.values()].join('\n\n') : 'Your wishlist is empty.');
      return;
    }
    if (href.includes('/product-category/')) {
      event.preventDefault();
      filterProducts(href.split('/product-category/')[1].split('/')[0]);
      return;
    }
    if (product && (control.hasAttribute('data-product-detail') || href.includes('/product/') || /quick-view|quickview/.test(classes))) {
      event.preventDefault();
      showDialog(productTitle, product.querySelector('.product-price')?.textContent.trim() || 'Product preview');
      const image = product.querySelector('.rtsb-product-image');
      if (image) {
        const preview = image.cloneNode();
        preview.className = 'snapshot-product-image';
        preview.removeAttribute('srcset');
        title.after(preview);
      }
      return;
    }
    if (href === '#' || href.startsWith('javascript:')) {
      event.preventDefault();
      return;
    }
    if (href && !href.startsWith('#')) {
      event.preventDefault();
      if (/home-02\/index.html$/.test(href) || href === '../index.html') {
        window.location.href = '/';
      } else if (/\/shop\//.test(href)) {
        window.location.href = '/shop/';
      } else {
        showDialog(control.textContent.trim() || 'Store page', 'This destination will be connected when the static storefront becomes dynamic.');
      }
    }
  });

  dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
})();
