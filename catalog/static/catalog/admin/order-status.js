(() => {
  const form = document.querySelector('.orders-status-form');
  if (!form) return;
  const status = form.querySelector('select[name="status"]');
  const cancellationPanel = form.querySelector('[data-cancellation-confirmation]');
  const confirmCancellation = form.querySelector('input[name="confirm_cancellation"]');
  const reason = form.querySelector('textarea[name="cancellation_reason"]');
  const receivedPanel = form.querySelector('[data-goods-received-confirmation]');
  const received = form.querySelector('input[name="goods_received"]');

  function refresh() {
    const cancelling = status.value === 'cancelled';
    const returning = status.value === 'returned';
    if (cancellationPanel) {
      cancellationPanel.hidden = !cancelling;
      confirmCancellation.disabled = !cancelling;
      confirmCancellation.required = cancelling;
      reason.disabled = !cancelling;
      reason.required = cancelling;
    }
    if (receivedPanel) {
      receivedPanel.hidden = !(cancelling || returning);
      received.disabled = !(cancelling || returning);
      received.required = cancelling || returning;
    }
  }
  status.addEventListener('change', refresh);
  window.addEventListener('pageshow', refresh);
  refresh();
})();
