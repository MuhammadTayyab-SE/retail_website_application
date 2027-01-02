// The "notifications on this device" switch, shared by the admin and customer pages.
(() => {
  const config = document.currentScript.dataset;
  const supported = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
  const storage = {
    get() { try { return localStorage.getItem('push-person'); } catch { return null; } },
    set(value) {
      try { value ? localStorage.setItem('push-person', value) : localStorage.removeItem('push-person'); } catch { /* Private browsing. */ }
    },
  };

  const keyBytes = text => Uint8Array.from(
    atob(text.replace(/-/g, '+').replace(/_/g, '/')), character => character.charCodeAt(0));

  async function post(url, data = {}) {
    const response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': config.csrf },
      body: JSON.stringify(data),
    });
    if (!response.ok) throw new Error('The store could not save this. Please try again.');
  }

  async function currentSubscription() {
    const registration = await navigator.serviceWorker.getRegistration('/');
    return registration ? registration.pushManager.getSubscription() : null;
  }

  async function turnOn() {
    if (await Notification.requestPermission() !== 'granted') {
      throw new Error(Notification.permission === 'denied'
        ? 'Notifications are blocked for this website. Allow them in your browser settings, then try again.'
        : 'Notifications stay off because you did not allow them.');
    }
    await navigator.serviceWorker.register(config.worker, { scope: '/' });
    const registration = await navigator.serviceWorker.ready;
    const options = { userVisibleOnly: true, applicationServerKey: keyBytes(config.key) };
    let subscription;
    try {
      subscription = await registration.pushManager.subscribe(options);
    } catch (error) {
      // The store's key changed since this browser was set up.
      const old = await registration.pushManager.getSubscription();
      if (!old) throw new Error('This browser could not connect to its notification service.');
      await old.unsubscribe();
      subscription = await registration.pushManager.subscribe(options);
    }
    await post(config.on, subscription.toJSON());
    storage.set(config.person);
  }

  async function turnOff() {
    const subscription = await currentSubscription();
    await post(config.off);
    if (subscription) await subscription.unsubscribe();
    storage.set(null);
  }

  // After signing in again, the same person keeps the choice they made on this device.
  async function restore() {
    if (!supported || config.linked === 'yes' || Notification.permission !== 'granted') return;
    if (storage.get() !== config.person) return;
    const subscription = await currentSubscription();
    if (subscription) await post(config.on, subscription.toJSON());
  }

  async function setUp(panel) {
    const toggle = panel.querySelector('[data-push-toggle]');
    const status = panel.querySelector('[data-push-status]');
    const test = panel.querySelector('[data-push-test]');
    const say = (text, problem = false) => {
      status.textContent = text;
      status.classList.toggle('is-problem', problem);
    };
    const show = on => {
      toggle.checked = on;
      if (test) test.hidden = !on;
      say(on ? 'On for this device.' : 'Off for this device.');
    };
    const isIPhone = /iPhone|iPad/.test(navigator.userAgent) ||
      (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    if (!supported) {
      say(isIPhone
        ? 'On an iPhone or iPad, first tap Share, then "Add to Home Screen". Open the store from that icon and turn this on.'
        : window.isSecureContext ? 'This browser does not support notifications.' : 'Notifications need a secure (HTTPS) address.', true);
      return;
    }
    show(Notification.permission === 'granted' && storage.get() === config.person && Boolean(await currentSubscription()));
    if (Notification.permission === 'denied') {
      say('Notifications are blocked for this website. Allow them in your browser settings, then reload this page.', true);
    }
    toggle.disabled = false;
    toggle.addEventListener('change', async () => {
      const wanted = toggle.checked;
      toggle.disabled = true;
      say('Please wait…');
      try {
        await (wanted ? turnOn() : turnOff());
        show(wanted);
      } catch (error) {
        show(!wanted);
        say(error.message, true);
      }
      toggle.disabled = false;
      toggle.focus();
    });
    test?.addEventListener('click', async () => {
      test.disabled = true;
      try { await post(config.test); say('Test sent. It should appear within a few seconds.'); }
      catch (error) { say(error.message, true); }
      test.disabled = false;
    });
  }

  restore().catch(() => { /* Tried again on the next page. */ }).then(() =>
    document.querySelectorAll('[data-push-panel]').forEach(setUp));
})();
