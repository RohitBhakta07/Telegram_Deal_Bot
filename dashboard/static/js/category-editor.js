/* Cascading category editor. Labels use textContent; IDs, never names, identify nodes. */
(() => {
  'use strict';
  let state = {nodes: [], revision: 0}, path = [], busy = false;
  const drafts = new Map();
  const lockedControls = new Map();
  document.body.classList.add('category-editor-page');
  const $ = id => document.getElementById(id);
  const node = id => state.nodes.find(n => n.id === id);
  const children = id => state.nodes.filter(n => n.parent_id === id);
  function el(tag, cls, text) {
    const result = document.createElement(tag);
    if (cls) result.className = cls;
    if (text !== undefined) result.textContent = text;
    return result;
  }
  function button(text, fn, cls = 'ce-button ce-secondary') {
    const b = el('button', cls, text); b.type = 'button'; b.addEventListener('click', fn); return b;
  }
  function feedback(message, error = false) {
    $('ce-feedback').textContent = message;
    $('ce-feedback').className = error ? 'ce-message ce-error' : 'ce-message';
  }
  async function api(url, data) {
    const response = await fetch(url, data === undefined ? {} : {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || result.message || 'Request failed. Reload and sign in if needed.');
    return result;
  }
  function parentPath(id) {
    const result = [], visited = new Set();
    while (id !== null && node(id) && !visited.has(id)) {
      visited.add(id); result.unshift(id); id = node(id).parent_id;
    }
    return result;
  }
  function field(form, label, name, value, type = 'text', opts = null) {
    const wrap = el('label', 'ce-field'); wrap.append(el('span', '', label));
    const input = el(opts ? 'select' : 'input'); input.name = name;
    if (opts) for (const [v, text] of opts) { const o = el('option', '', text); o.value = v; input.append(o); }
    else input.type = type;
    input.value = value ?? '';
    wrap.append(input); form.append(wrap); return input;
  }
  function toggle(form, label, name, checked, help) {
    const wrap = el('label', 'ce-toggle'), input = el('input');
    input.type = 'checkbox'; input.name = name; input.checked = checked;
    const copy = el('span'); copy.append(el('strong', '', label), el('small', '', help));
    wrap.append(input, copy); form.append(wrap);
  }
  function read(form) {
    const value = name => form.elements.namedItem(name).value;
    return {id: Number(form.dataset.id), name: value('name'),
      priority_weight: value('priority_weight') === '' ? null : Number(value('priority_weight')),
      min_discount: value('discount_mode') === 'default' ? null : (value('min_discount') === '' ? '' : Number(value('min_discount'))),
      enabled: form.elements.enabled.checked, children_enabled: form.elements.children_enabled.checked,
      search_role: value('search_role'), search_text: value('search_text'), query_mode: value('query_mode'),
      aliases: value('aliases').split(/[,\n]/).map(s => s.trim()).filter(Boolean),
      parent_id: value('parent_id') === '' ? null : Number(value('parent_id')),
      post_format: value('post_format'), post_format_mode: value('post_format_mode'),
      variants: [...form.querySelectorAll('.ce-variant')].map(row => ({
        ...(row.dataset.id ? {id: Number(row.dataset.id)} : {}),
        query_text: row.querySelector('input[type=text]').value,
        enabled: row.querySelector('input[type=checkbox]').checked
      })).filter(v => v.query_text.trim())};
  }
  function capture() {
    for (const f of $('ce-panels').querySelectorAll('form.ce-card')) {
      if (f.dataset.dirty === 'true') drafts.set(Number(f.dataset.id), read(f));
    }
    const saveAllBtn = $('ce-save-all');
    if (saveAllBtn) {
      saveAllBtn.style.display = drafts.size ? 'inline-block' : 'none';
      saveAllBtn.textContent = `💾 Save all changes (${drafts.size})`;
    }
  }
  async function saveAllDrafts() {
    capture();
    if (!drafts.size) return true;
    setBusy(true);
    try {
      for (const [id, data] of Array.from(drafts.entries())) {
        state = await api('/category/editor/save', {...data, revision: state.revision});
        drafts.delete(id);
      }
      feedback('All changes saved successfully.');
      render();
      return true;
    } catch (error) {
      feedback(error.message, true);
      return false;
    } finally {
      setBusy(false);
    }
  }
  async function confirmSaveDrafts() {
    capture();
    if (!drafts.size) return true;
    const names = Array.from(drafts.values()).map(d => d.name).join(', ');
    const saveNow = confirm(`You have unsaved changes in: ${names}.\n\nClick OK to Save Changes now, or Cancel to discard.`);
    if (saveNow) {
      return await saveAllDrafts();
    } else {
      drafts.clear();
      return true;
    }
  }
  async function select(id) {
    if (busy) return;
    const ok = await confirmSaveDrafts();
    if (!ok) return;
    path = parentPath(id); render();
    requestAnimationFrame(() => {
      $('ce-panels').scrollLeft = $('ce-panels').scrollWidth;
      $('ce-panels').lastElementChild?.querySelector('[name=name]')?.focus({preventScroll: true});
    });
  }
  function setBusy(value) {
    busy = value;
    document.querySelector('.ce-workspace').setAttribute('aria-busy', String(value));
    if (value) {
      for (const control of document.querySelectorAll('.ce-workspace input, .ce-workspace button, .ce-workspace select, .ce-workspace textarea')) {
        lockedControls.set(control, control.disabled); control.disabled = true;
      }
    } else {
      for (const [control, disabled] of lockedControls) if (control.isConnected) control.disabled = disabled;
      lockedControls.clear();
    }
  }
  async function mutate(url, data, after, status) {
    if (busy) return;
    capture(); setBusy(true);
    try {
      state = await api(url, {...data, revision: state.revision});
      if (after) after(state);
      render(); feedback(status || 'Saved.');
    } catch (error) { feedback(error.message, true); throw error; }
    finally { setBusy(false); }
  }
  function chip(n) {
    const b = button(n.name, () => select(n.id), 'ce-chip' + (!n.reachable ? ' off' : ''));
    b.setAttribute('aria-pressed', String(path.includes(n.id)));
    b.title = n.reachable ? 'Open ' + n.name : `${n.name}: ${n.blocked_reason}. You can still edit it.`;
    const count = children(n.id).length;
    if (count) b.append(el('span', 'ce-child-count', String(count)));
    return b;
  }
  function addInput(parent, container) {
    const row = el('div', 'ce-inline-form'), input = el('input');
    input.placeholder = 'shirt, jeans, running shoes'; input.setAttribute('aria-label', 'Add child keywords');
    const add = async () => {
      if (!input.value.trim() || busy) return;
      const text = input.value;
      input.value = '';
      try { await mutate('/category/editor/children', {parent_id: parent, text}, null, 'Keywords saved. Duplicate entries were ignored.'); }
      catch (_) { input.value = text; }
    };
    input.addEventListener('keydown', event => {
      if (!event.isComposing && (event.key === 'Enter' || event.key === ',')) { event.preventDefault(); add(); }
    });
    row.append(input, button('+ Add', add)); container.append(row);
    container.append(el('small', '', 'Comma or Enter adds blocks. Spaces stay inside a phrase.'));
  }
  function panel(id, index) {
    const saved = node(id), n = drafts.get(id) || saved;
    const form = el('form', 'ce-card'); form.dataset.id = id; form.dataset.dirty = String(drafts.has(id));
    form.setAttribute('aria-label', 'Edit ' + saved.name);
    const head = el('div', 'ce-card-head');
    head.append(el('span', 'ce-step', index === 0 ? 'MAIN CATEGORY' : `LEVEL ${index + 1}`));
    const close = button('×', async () => { const ok = await confirmSaveDrafts(); if (!ok) return; path = path.slice(0, index); render(); }, 'ce-close');
    close.setAttribute('aria-label', 'Close ' + saved.name + ' panel'); head.append(close); form.append(head);
    const name = field(form, 'Category / keyword name', 'name', n.name); name.required = true;
    const priority = field(form, 'Priority · blank = 50', 'priority_weight', n.priority_weight, 'number');
    priority.min = 1; priority.max = 100; priority.step = 1; priority.placeholder = 'Default';
    const disc = el('div', 'ce-discount-input');
    const mode = field(disc, 'Minimum discount', 'discount_mode', n.min_discount === null ? 'default' : 'explicit', 'text', [['default', 'Default'], ['explicit', 'Explicit %']]);
    const percent = field(disc, 'Percentage', 'min_discount', n.min_discount, 'number');
    percent.min = 0; percent.max = 100; percent.step = 1;
    function discountMode() { percent.disabled = mode.value === 'default'; percent.required = !percent.disabled; }
    mode.addEventListener('change', discountMode); discountMode(); form.append(disc);
    const source = node(saved.discount_source_id);
    form.append(el('p', 'ce-effective', `Saved minimum: ${saved.effective_min_discount}% · ${source ? source.name : 'global default'}`));
    toggle(form, 'Branch enabled', 'enabled', n.enabled, 'OFF excludes this node and every descendant.');
    toggle(form, 'Explore children', 'children_enabled', n.children_enabled, 'OFF searches this node only, when it has a usable query.');
    const keywords = el('section', 'ce-keywords'); keywords.append(el('h3', '', 'Keywords in this level'));
    const chips = el('div', 'ce-chips'); for (const child of children(id)) chips.append(chip(child));
    if (!children(id).length) chips.append(el('p', 'ce-pending', 'Add the next level here.'));
    keywords.append(chips); addInput(id, keywords); form.append(keywords);
    const advanced = el('details', 'ce-advanced'); advanced.append(el('summary', '', 'Advanced search settings'));
    field(advanced, 'Search role', 'search_role', n.search_role, 'text', [['group', 'Group · no search words'], ['product', 'Product · most specific phrase'], ['brand', 'Brand · combined with product'], ['modifier', 'Modifier · extra description']]);
    field(advanced, 'Search text · blank uses the name', 'search_text', n.search_text);
    field(advanced, 'Aliases · comma separated', 'aliases', n.aliases.join(', '));
    field(advanced, 'Query mode', 'query_mode', n.query_mode, 'text', [['compose', 'Combine selected path'], ['exact', 'Use exact variants']]);
    advanced.append(el('p', 'ce-pending', 'Exact queries remain saved in either mode. Enabled children are explored first; this node is the fallback.'));
    const variants = el('div', 'ce-variants');
    function variant(v = {query_text: '', enabled: true}) {
      const row = el('div', 'ce-variant'); if (v.id) row.dataset.id = v.id;
      const check = el('input'); check.type = 'checkbox'; check.checked = v.enabled; check.setAttribute('aria-label', 'Enable exact query');
      const text = el('input'); text.type = 'text'; text.value = v.query_text; text.setAttribute('aria-label', 'Exact query');
      const remove = button('×', () => { row.remove(); form.dispatchEvent(new Event('input')); }, 'ce-close'); remove.setAttribute('aria-label', 'Remove exact query');
      row.append(check, text, remove); variants.append(row); return text;
    }
    for (const v of n.variants) variant(v);
    advanced.append(variants, button('+ Exact query', () => { variant().focus(); form.dispatchEvent(new Event('input')); }));
    const parentOptions = [['', 'No parent · main category'], ...state.nodes.filter(x => !parentPath(x.id).includes(id)).map(x => [String(x.id), parentPath(x.id).map(i => node(i).name).join(' › ')])];
    field(advanced, 'Move under', 'parent_id', n.parent_id, 'text', parentOptions);
    field(advanced, 'Post format setting', 'post_format_mode', n.post_format_mode, 'text', [['inherit', 'Inherit'], ['default', 'App default'], ['explicit', 'Explicit']]);
    field(advanced, 'Explicit post format', 'post_format', n.post_format, 'text', [['default', 'App default'], ['hot_deal', 'Hot deal'], ['mega_loot', 'Mega loot']]);
    const preview = el('output', 'ce-query-output');
    preview.textContent = saved.blocked_reason || (saved.preview_queries.length ? saved.preview_queries.join('\n') : 'No usable query. Choose a product role or add an exact query.');
    advanced.append(el('p', 'ce-pending', 'Saved query preview · Save to refresh. When this node has usable children, search continues into them.'), preview);
    form.append(advanced);
    const actions = el('div', 'ce-card-actions'), save = el('button', 'ce-button', 'Save changes'); save.type = 'submit';
    const status = el('span', 'ce-message', drafts.has(id) ? 'Unsaved changes' : 'Saved'); status.setAttribute('role', 'status');
    const deletion = button('Delete branch', async () => {
      if (!confirm(`Delete “${saved.name}” and all its descendants? This deletes saved categories. Closing × does not.`)) return;
      try { await mutate('/category/editor/delete', {id}, () => { path = path.filter(i => node(i)); for (const key of drafts.keys()) if (!node(key)) drafts.delete(key); }, 'Branch deleted.'); } catch (_) { /* error shown */ }
    }, 'ce-button ce-danger');
    actions.append(save, deletion); form.append(actions, status);
    form.addEventListener('input', () => { form.dataset.dirty = 'true'; status.textContent = 'Unsaved changes'; });
    form.addEventListener('change', () => { form.dataset.dirty = 'true'; status.textContent = 'Unsaved changes'; });
    form.addEventListener('submit', async event => {
      event.preventDefault(); if (!form.reportValidity()) return;
      status.textContent = 'Saving…'; save.disabled = true;
      try { await mutate('/category/editor/save', read(form), () => { drafts.delete(id); path = parentPath(path.at(-1) || id); }, `${read(form).name} saved.`); }
      catch (error) { status.textContent = error.message; status.classList.add('ce-error'); }
      finally { save.disabled = false; }
    });
    return form;
  }
  function render() {
    $('ce-revision').textContent = `REV #${state.revision}`;
    $('ce-root-chips').replaceChildren(...children(null).map(chip));
    path = path.filter(id => node(id));
    $('ce-panels').replaceChildren(...path.map(panel));
    const crumbs = [];
    if (path.length > 1) crumbs.push(button('← Back', async () => { const ok = await confirmSaveDrafts(); if (!ok) return; path.pop(); render(); }));
    for (const id of path) crumbs.push(button(node(id).name, () => select(id)));
    $('ce-breadcrumb').replaceChildren(...crumbs);
    $('ce-empty').hidden = !!path.length;
    const saveAllBtn = $('ce-save-all');
    if (saveAllBtn) {
      saveAllBtn.style.display = drafts.size ? 'inline-block' : 'none';
      saveAllBtn.textContent = `💾 Save all changes (${drafts.size})`;
    }
  }
  $('ce-add-root').addEventListener('submit', async event => {
    event.preventDefault(); const input = $('ce-root-input'); if (!input.value.trim()) return;
    try { await mutate('/category/editor/children', {parent_id: null, text: input.value}, data => { input.value = ''; if (data.added_ids.length) path = [data.added_ids[0]]; }, 'Main categories saved.'); } catch (_) { /* error shown */ }
  });
  $('ce-root-input').addEventListener('keydown', event => { if (!event.isComposing && event.key === ',') { event.preventDefault(); $('ce-add-root').requestSubmit(); } });
  $('ce-refresh').addEventListener('click', async () => {
    if (busy) return; capture(); setBusy(true);
    try { state = await api('/category/editor/state'); render(); feedback(drafts.size ? 'Tree refreshed. Your unsaved drafts were kept; review them against the saved values before saving.' : 'Saved tree refreshed.'); }
    catch (error) { feedback(error.message, true); }
    finally { setBusy(false); }
  });
  let trendRequest = 0;
  $('ce-trend-input').addEventListener('input', () => { trendRequest += 1; $('ce-trend-result').textContent = ''; });
  $('ce-trend-form').addEventListener('submit', async event => {
    event.preventDefault(); const output = $('ce-trend-result'); output.textContent = 'Checking saved tree…';
    const ticket = ++trendRequest;
    try {
      const result = await api('/category/preview_trend', {trend_phrase: $('ce-trend-input').value});
      if (ticket !== trendRequest) return;
      // A running dashboard without hot reload may still serve the older API.
      if (!Array.isArray(result.routes)) throw new Error('The dashboard backend needs a restart to load the updated trend preview.');
      const lines = [`Trend: ${result.trend_phrase}`];
      if (result.outcome === 'unmatched') {
        lines.push('No configured category, alias or keyword matches this trend.', 'Add a matching alias or keyword in Advanced, then save and preview again.');
      } else {
        for (const match of result.matches || []) lines.push(`${match.is_blocked ? 'Blocked' : 'Matched'}: ${match.path_names.join(' › ')}${match.is_blocked ? ' · ' + match.blocked_reason : ''}`);
        if (result.outcome === 'no_query') lines.push('The matched branch has no usable query. Check search roles and enabled exact variants.');
        if (result.routes.length) {
          lines.push('', 'Possible queries from the matched branch:');
          for (const route of result.routes) lines.push(`• ${route.query}`, `  ${route.path_names.join(' › ')} · minimum ${route.min_discount}% (${route.discount_source})`);
          if (result.total_queries > result.routes.length) lines.push(`Showing ${result.routes.length} of ${result.total_queries} possible queries.`);
        }
      }
      lines.push('', 'Saved configuration only. No search or post was sent; pending retries and cooldowns are unchanged.');
      output.textContent = lines.join('\n');
    } catch (error) { if (ticket === trendRequest) output.textContent = error.message; }
  });
  window.addEventListener('beforeunload', event => { capture(); if (drafts.size) { event.preventDefault(); event.returnValue = ''; } });

  $('ce-save-all')?.addEventListener('click', async () => { await saveAllDrafts(); });
  document.querySelectorAll('a.nav-item, nav a, .sidebar a').forEach(link => {
    link.addEventListener('click', async event => {
      capture();
      if (drafts.size && link.getAttribute('href') !== '/categories') {
        event.preventDefault();
        const names = Array.from(drafts.values()).map(d => d.name).join(', ');
        const saveNow = confirm(`You have unsaved changes in: ${names}.\n\nClick OK to save changes before leaving, or Cancel to leave without saving.`);
        if (saveNow) {
          const ok = await saveAllDrafts();
          if (ok) window.location.href = link.href;
        } else {
          drafts.clear();
          window.location.href = link.href;
        }
      }
    });
  });

  const stateEl = $('ce-state');
  if (stateEl && stateEl.textContent.trim() && stateEl.textContent.trim() !== '{}') {
    try {
      const parsed = JSON.parse(stateEl.textContent);
      if (parsed && Array.isArray(parsed.nodes) && parsed.nodes.length) {
        state = parsed;
        render();
      }
    } catch (_) {}
  }
  if (!state.nodes || !state.nodes.length) {
    api('/category/editor/state').then(data => { state = data; render(); }).catch(error => feedback(error.message, true));
  }
})();
