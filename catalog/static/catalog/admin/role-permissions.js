// Counts and the "Turn all on" shortcut for each group of role permissions.
document.querySelectorAll('[data-permission-group]').forEach((group) => {
  const switches = [...group.querySelectorAll('input[role=switch]')];
  const count = group.querySelector('[data-group-count]');
  const toggle = group.querySelector('[data-group-toggle]');
  const update = () => {
    const on = switches.filter((input) => input.checked).length;
    count.textContent = `${on} of ${switches.length} on`;
    toggle.textContent = on === switches.length ? 'Turn all off' : 'Turn all on';
  };
  toggle.addEventListener('click', () => {
    const turnOn = switches.some((input) => !input.checked);
    switches.forEach((input) => { input.checked = turnOn; });
    update();
  });
  group.addEventListener('change', update);
  // A browser can restore earlier choices when someone comes back to the page.
  window.addEventListener('pageshow', update);
  toggle.hidden = false;
  update();
});
