(() => {
  const sidebar = document.getElementById('sidebar');
  const trigger = document.getElementById('mobile-menu-btn');
  const backdrop = document.getElementById('mobile-backdrop');
  const closeButton = document.getElementById('close-menu');
  const media = window.matchMedia('(max-width: 768px)');
  const setOpen = (open, restoreFocus = true) => {
    sidebar.classList.toggle('open', open);
    backdrop.classList.toggle('hidden', !open);
    trigger.setAttribute('aria-expanded', String(open));
    document.body.style.overflow = open ? 'hidden' : '';
    sidebar.inert = media.matches && !open;
    document.querySelector('.app-frame').inert = open;
    if (open) closeButton.focus();
    else if (restoreFocus && media.matches) trigger.focus();
  };
  trigger.addEventListener('click', () => setOpen(true));
  closeButton.addEventListener('click', () => setOpen(false));
  backdrop.addEventListener('click', () => setOpen(false));
  document.addEventListener('keydown', event => {
    if (!sidebar.classList.contains('open')) return;
    if (event.key === 'Escape') setOpen(false);
    if (event.key === 'Tab') {
      const items = [...sidebar.querySelectorAll('a,button')].filter(el => el.getClientRects().length);
      const first = items[0], last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {event.preventDefault(); last.focus();}
      else if (!event.shiftKey && document.activeElement === last) {event.preventDefault(); first.focus();}
    }
  });
  media.addEventListener('change', () => setOpen(false, false));
  setOpen(false, false);
  // Existing forms share wrapper-based labels. Associate them without changing field names.
  document.querySelectorAll('label:not([for])').forEach((label, index) => {
    let wrapper = label.parentElement;
    let field = wrapper.querySelector('input:not([type=hidden]),select,textarea');
    if (!field) field = wrapper.parentElement.querySelector('input:not([type=hidden]),select,textarea');
    if (field) {field.id ||= `field-${index}`; label.htmlFor = field.id;}
  });
  document.querySelectorAll('[id$="Modal"]').forEach(modal => {
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    const heading = modal.querySelector('h3');
    if (heading) {heading.id ||= `${modal.id}-title`; modal.setAttribute('aria-labelledby', heading.id);}
    const close = modal.querySelector('button');
    if (close) close.setAttribute('aria-label', 'Close edit dialog');
    let previousFocus, wasOpen = false;
    new MutationObserver(() => {
      const open = !modal.classList.contains('hidden');
      if (open === wasOpen) return;
      wasOpen = open;
      if (open) {
        previousFocus = document.activeElement;
        modal.querySelector('input:not([type=hidden]),select,textarea,button')?.focus();
      } else previousFocus?.focus();
      document.body.style.overflow = open ? 'hidden' : '';
    }).observe(modal, {attributes:true, attributeFilter:['class']});
    modal.addEventListener('keydown', event => {
      if (event.key === 'Escape') {event.preventDefault(); close?.click();}
      if (event.key !== 'Tab') return;
      const fields = [...modal.querySelectorAll('button,input:not([type=hidden]),select,textarea,a[href]')].filter(el => !el.disabled && el.getClientRects().length);
      const first=fields[0], last=fields[fields.length-1];
      if (event.shiftKey && document.activeElement===first) {event.preventDefault();last.focus();}
      else if (!event.shiftKey && document.activeElement===last) {event.preventDefault();first.focus();}
    });
  });
})();
