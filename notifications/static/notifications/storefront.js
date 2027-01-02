// Countdowns on offers, and the campaign pop-up.
(() => {
  const config = document.currentScript.dataset;

  function remaining(milliseconds) {
    const seconds = Math.ceil(milliseconds / 1000);
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor(seconds / 3600) % 24;
    const minutes = Math.floor(seconds / 60) % 60;
    if (days) return `${days} day${days === 1 ? '' : 's'} ${hours} h ${minutes} min`;
    const pad = number => String(number).padStart(2, '0');
    return `${pad(hours)}:${pad(minutes)}:${pad(seconds % 60)}`;
  }

  // Count with the store's clock, because a phone's own clock can be wrong.
  const clocks = new WeakMap();
  function tick() {
    document.querySelectorAll('.offer-countdown[data-ends]').forEach(timer => {
      if (!clocks.has(timer)) clocks.set(timer, Date.parse(timer.dataset.now) - performance.now());
      const left = Date.parse(timer.dataset.ends) - clocks.get(timer) - performance.now();
      if (left > 0) { timer.textContent = `Ends in ${remaining(left)}`; return; }
      timer.textContent = 'This offer has ended';
      timer.removeAttribute('data-ends');
      const offer = timer.closest('[data-offer]');
      offer?.classList.add('offer-ended');
      offer?.querySelectorAll('.homepage-deal-add, [data-bundle-count], [data-campaign-copy]').forEach(control => { control.disabled = true; });
      offer?.dispatchEvent(new CustomEvent('offer-ended'));
    });
  }
  const startClock = () => { tick(); setInterval(tick, 1000); };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', startClock);
  else startClock();

  if (!config.popup) return;
  const CHECK_AGAIN = 10 * 60 * 1000;
  const read = (area, key) => { try { return JSON.parse(area.getItem(key)); } catch { return null; } };
  const write = (area, key, value) => { try { area.setItem(key, JSON.stringify(value)); } catch { /* Private browsing. */ } };
  let areas;
  try { areas = { local: window.localStorage, session: window.sessionStorage }; } catch { return; }

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  function button(className, text, label) {
    const node = element('button', className, text);
    node.type = 'button';
    // Keeps the page's own click handling away from it.
    node.setAttribute('data-live-catalogue', '');
    if (label) node.setAttribute('aria-label', label);
    return node;
  }

  function show(campaign, now) {
    const dialog = element('dialog', 'campaign-popup');
    dialog.setAttribute('data-offer', '');
    dialog.setAttribute('aria-labelledby', 'campaign-popup-title');
    const close = button('campaign-popup-close', '×', 'Close');
    close.addEventListener('click', () => dialog.close());
    dialog.append(close);
    if (campaign.image) {
      const image = element('img', 'campaign-popup-image');
      image.src = campaign.image;
      image.alt = '';
      dialog.append(image);
    }
    const body = element('div', 'campaign-popup-body');
    const title = element('h2', '', campaign.title);
    title.id = 'campaign-popup-title';
    // Start reading at the message instead of at the close button.
    title.tabIndex = -1;
    title.autofocus = true;
    body.append(title, element('p', '', campaign.message));
    if (campaign.code) {
      const coupon = element('div', 'campaign-popup-coupon');
      const text = element('div');
      text.append(element('strong', '', campaign.code), element('small', '', `${campaign.discount}. Enter it at checkout.`));
      const copy = button('campaign-popup-copy', 'Copy code');
      copy.setAttribute('data-campaign-copy', '');
      copy.setAttribute('aria-live', 'polite');
      copy.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(campaign.code);
          copy.textContent = 'Copied';
        } catch {
          // Without clipboard access, select the code so it can be copied by hand.
          getSelection().selectAllChildren(coupon.querySelector('strong'));
        }
      });
      coupon.append(text, copy);
      body.append(coupon);
    }
    if (campaign.ends_at) {
      const timer = element('p', 'offer-countdown');
      timer.setAttribute('role', 'timer');
      timer.dataset.ends = campaign.ends_at;
      timer.dataset.now = now;
      body.append(timer);
    }
    const link = element('a', 'campaign-popup-link', campaign.button);
    link.href = campaign.url;
    link.setAttribute('data-live-catalogue', '');
    link.addEventListener('click', () => navigator.sendBeacon(`/campaigns/${campaign.id}/opened/`));
    body.append(link);
    dialog.append(body);
    dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
    dialog.addEventListener('offer-ended', () => dialog.close());
    dialog.addEventListener('close', () => dialog.remove());
    document.body.append(dialog);
    dialog.showModal();
    tick();
    navigator.sendBeacon(`/campaigns/${campaign.id}/seen/`);
  }

  async function check() {
    // Another window, such as the cart, is open. Ask again on the next page.
    if (document.querySelector('dialog[open]')) return;
    const last = read(areas.session, 'campaign-check');
    if (last && last.visitor === config.visitor && Date.now() - last.at < CHECK_AGAIN) return;
    const seen = read(areas.local, 'campaigns-seen') || [];
    const response = await fetch(`${config.popup}?seen=${seen.join(',')}`);
    if (!response.ok) return;
    const { campaign, now } = await response.json();
    write(areas.session, 'campaign-check', { visitor: config.visitor, at: Date.now() });
    if (!campaign || document.querySelector('dialog[open]')) return;
    write(areas.local, 'campaigns-seen', [campaign.id, ...seen].slice(0, 50));
    show(campaign, now);
  }
  window.addEventListener('load', () => setTimeout(() => check().catch(() => { /* Only marketing. */ }), 1200));
})();
