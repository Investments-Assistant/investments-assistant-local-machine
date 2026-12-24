/* All publisher content and account names stay text, even in a local import. */
(() => {
  const el = id => document.getElementById(id);
  const text = (id, value) => { el(id).textContent = value; };
  const time = stamp => stamp ? new Date(stamp).toLocaleString() : 'never';
  const symbols = id => el(id).value.toUpperCase().split(/[\s,]+/).filter(Boolean);
  const add = (parent, tag, value, cls) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    node.textContent = value;
    parent.append(node);
    return node;
  };
  let auth, lastFeed, lastAuth, offline, polling = false, initialized = false, generation = 0;
  let authorityRequest = 0, feedRequest = 0;
  const feedback = message => text('monitor-feedback', message);

  async function api(path, body) {
    const options = {cache: 'no-store'};
    if (body) Object.assign(options, {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken()},
      body: JSON.stringify(body)
    });
    const res = await fetch('/api/' + path, options);
    if (res.status === 401) { polling = false; window.location.assign('/login'); }
    const result = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Check your inputs and connection.');
    return result;
  }

  function action(id, callback, event = 'click') {
    el(id).addEventListener(event, async e => {
      e.preventDefault();
      const button = e.submitter || el(id);
      button.disabled = true;
      feedback('');
      try { await callback(); }
      catch (error) { feedback(error.message); }
      finally { button.disabled = false; }
    });
  }

  function displayEvent(item) {
    const box = document.createElement('article');
    box.className = 'monitor-event';
    box.dataset.revision = item.revision_id;
    const row = add(box, 'div', '', 'monitor-row');
    add(row, 'strong', [item.symbol, item.verification, item.manual ? 'Private scenario' : item.kind].join(' · '));
    add(row, 'time', time(item.received_at));
    add(box, 'h3', item.headline);
    const source = add(box, 'small', item.source + ' · Published ' + time(item.published_at));
    if (!offline && /^https:\/\/[a-z0-9.-]+\//i.test(item.link)) {
      const link = add(source, 'a', ' Open source ↗');
      Object.assign(link, {href:item.link, target:'_blank', rel:'noopener noreferrer'});
    }
    const a = item.assessment;
    if (a) {
      add(box, 'strong', [a.outcome, a.reason, item.decision].filter(Boolean).join(' · '));
      if (a.inference) {
        add(box, 'p', 'Inference · ' + a.inference + ' ' + a.contrary);
        if (a.price) add(box, 'p', [a.price.feed, a.price.midpoint + ' ' + a.price.currency,
          a.price.move_pct !== null ? a.price.move_pct + '% from reference' : 'Missing reference',
          a.price.stale ? 'Stale at review' : 'At review', time(a.price.observed_at)].join(' · '));
        const evidence = add(box, 'details', '');
        add(evidence, 'summary', 'Evidence and uncertainty');
        add(evidence, 'p', [a.horizon, a.uncertainty, a.invalidation].join(' · '));
        if (a.missing.length) add(evidence, 'p', 'Missing ' + a.missing.join(', '));
        for (const [label, value] of Object.entries(a.exposure)) add(evidence, 'p', label.replaceAll('_', ' ') + ' ' + value);
        add(evidence, 'small', 'Evidence ' + a.evidence_ids.join(', '));
        add(evidence, 'small', 'Alert saved ' + item.receipt_to_alert_ms + ' ms after receipt');
        add(evidence, 'small', 'Assessed ' + time(item.ready_at) + ' · Decided ' + time(item.decided_at));
      }
    } else add(box, 'p', 'Local assessment queued');
    if (item.status === 'open') {
      const ack = add(box, 'button', 'Acknowledge', 'dashboard-btn');
      ack.onclick = async () => {
        try { await api('alerts/' + encodeURIComponent(item.id) + '/acknowledge', {}); await fetchFeed(); }
        catch (error) { feedback(error.message); }
      };
    } else add(box, 'small', item.status);
    return box;
  }

  async function fetchFeed() {
    const request = ++feedRequest;
    const items = await api('monitor/feed');
    if (request !== feedRequest) return;
    const changed = JSON.stringify(items);
    if (changed === lastFeed) return;
    lastFeed = changed;
    const target = el('monitor-events');
    const open = new Set([...target.querySelectorAll('details[open]')].map(d => d.parentNode.dataset.revision));
    target.replaceChildren(...items.map(displayEvent));
    for (const d of target.querySelectorAll('details')) d.open = open.has(d.parentNode.dataset.revision);
    if (!items.length) target.textContent = 'No recent alerts. Watch a company or import a private scenario.';
    const latest = items.find(item => item.status === 'open');
    el('monitor-tab').classList.toggle('new-event', !!latest);
    el('monitor-banner').hidden = !latest;
    if (latest) text('monitor-banner', [latest.symbol, latest.verification, latest.headline, latest.source, time(latest.received_at)].join(' · '));
    if (items.length) await refreshAuthority();
  }

  const limits = [
    ['capital', 'Allocation ($)'], ['max_order', 'Per order ($)'], ['max_position', 'Per position ($)'],
    ['daily_loss', 'Daily loss ($)'], ['drawdown', 'Drawdown ($)'], ['fee_ceiling', 'Fee ceiling ($)', '0'],
    ['max_orders_per_day', 'Orders per day', 4], ['quote_age_seconds', 'Quote age (s)', 30],
    ['max_spread_bps', 'Spread (bps)', 50]
  ];
  for (const [name, label, initial] of limits) {
    const input = add(add(el('authority-limits'), 'label', label), 'input', '');
    Object.assign(input, {name, type:'number', id:'limit-' + name, step:typeof initial === 'number' ? '1' : '0.0001',
      min:['max_spread_bps','fee_ceiling'].includes(name) ? '0' : typeof initial === 'number' ? '1' : '0.0001', required:true, value:initial ?? ''});
  }
  let acceptedForward = null;
  function resetConsent() {
    acceptedForward = null;
    el('authority-accept').checked = el('authority-approved').checked = false;
  }
  function clearForward() {
    resetConsent();
    lastAuth = null;
    el('authority-accept').disabled = true;
    text('authority-forward', 'Forward evidence unavailable');
  }
  function displayAuthority(a) {
    ++authorityRequest;
    if (el('authority-environment').value === 'live' && auth?.forward_hash !== a.forward_hash) resetConsent();
    auth = a;
    const key = JSON.stringify(a);
    if (key === lastAuth) return;
    lastAuth = key;
    const status = [a.mode === 'auto' ? 'Auto' : 'Recommend', a.environment || 'No mandate',
      a.monitoring ? 'Monitoring on' : 'Monitoring off', a.reason || 'Eligible for checks'].join(' · ');
    text('monitor-shortcut', status);
    text('authority-effective', status + (a.account_id ? ' · ' + a.account_id : ''));
    const holdings = Object.entries(a.positions).map(([ticker, quantity]) => quantity + ' ' + ticker);
    text('authority-balance', ['Allocated cash $' + a.cash, ...holdings, 'Reconciled ' + time(a.last_reconciliation)].join(' · '));
    text('authority-latest', 'Last decision · ' + (a.last_decision || 'None'));
    el('authority-review').hidden = !a.mandate_id;
    if (a.mandate_id) {
      const l = a.limits;
      text('authority-terms', [l.version, l.symbols.join(', '), l.currency, l.session, 'Expires ' + time(l.expires_at),
        ...limits.map(([key, label]) => label + ' ' + l[key])].join(' · '));
    }
    const list = el('authority-orders');
    list.replaceChildren();
    for (const order of a.orders) {
      const row = add(list, 'div', [order.side, order.quantity, order.symbol, '@ $' + order.limit, order.status].join(' '));
      if (a.environment !== 'simulator' && ['acknowledged','partial','uncertain'].includes(order.status)) {
        const cancel = add(row, 'button', 'Request cancellation', 'dashboard-btn');
        cancel.onclick = async () => {
          try { await api('authority/cancel', {order_id:order.id}); await refreshAuthority(); }
          catch (error) { feedback(error.message); }
        };
      }
    }
    el('authority-revoke').hidden = !a.mandate_id;
    el('authority-setup').hidden = !!a.mandate_id;
    el('authority-confirm').hidden = !a.proposal_id || !a.proposal || a.mode !== 'recommend';
    if (a.proposal) {
      const p = a.proposal;
      text('authority-confirm', ['Confirm', p.side, p.quantity, p.symbol, '@ $' + p.limit, 'fee $' + p.fee, 'until', time(p.expires_at)].join(' '));
    }
    const f = a.forward;
    el('authority-accept').disabled = !el('authority-account').value || !a.forward_hash || !f.sessions;
    text('authority-forward', ['Forward evidence ' + f.status, f.version, f.sessions + ' sessions',
      'return ' + (f.net_return == null ? 'unknown' : f.net_return + '%'),
      'costs ' + (f.costs == null ? 'unknown' : f.costs + ' USD'),
      'drawdown ' + (f.drawdown == null ? 'unknown' : f.drawdown + ' USD'),
      f.evidence_sha256 && 'Evidence SHA-256 ' + f.evidence_sha256].filter(Boolean).join(' · '));
  }
  window.refreshAuthority = async () => {
    const request = ++authorityRequest;
    const id = el('authority-account').value;
    try {
      const a = await api('authority' + (id ? '?account_id=' + encodeURIComponent(id) : ''));
      if (request === authorityRequest && id === el('authority-account').value) displayAuthority(a);
    } catch (error) {
      if (request !== authorityRequest) return;
      clearForward();
      auth = null;
      text('monitor-shortcut', 'Authority status unavailable');
      text('authority-effective', error.message);
    }
  };

  function selectEnvironment() {
    const env = el('authority-environment').value;
    const select = el('authority-account');
    el('authority-account-label').hidden = env === 'simulator';
    select.required = env !== 'simulator';
    select.replaceChildren(new Option('Choose an account', ''));
    for (const account of brokerAccounts.filter(a => a.broker === 'ibkr')) select.add(new Option(account.display_name, account.id));
    el('authority-accept-label').hidden = env !== 'live';
    el('authority-accept').required = env === 'live';
    clearForward();
    refreshAuthority();
  }
  el('authority-environment').onchange = selectEnvironment;
  el('authority-account').onchange = () => {
    clearForward();
    refreshAuthority();
  };
  function mandateTerms() {
    const environment = el('authority-environment').value;
    const values = {environment, symbols:symbols('authority-symbols')};
    for (const [name, , initial] of limits) {
      const value = el('limit-' + name).value;
      values[name] = typeof initial === 'number' ? Number(value) : value;
    }
    if (environment !== 'simulator') values.account_id = el('authority-account').value;
    return values;
  }
  el('authority-symbols').oninput = resetConsent;
  el('authority-limits').oninput = resetConsent;
  el('authority-accept').onchange = event => {
    acceptedForward = event.target.checked ? {hash:auth?.forward_hash, terms:JSON.stringify(mandateTerms())} : null;
  };
  action('authority-form', async () => {
    const values = mandateTerms();
    if (values.environment === 'live') {
      if (!el('authority-accept').checked || el('authority-accept').disabled || !acceptedForward?.hash ||
          acceptedForward.hash !== auth?.forward_hash || acceptedForward.terms !== JSON.stringify(values)) {
        resetConsent();
        throw new Error('Review the current forward results and limits before approving.');
      }
      values.accept_forward = true;
      values.forward_hash = acceptedForward.hash;
    }
    values.approved = el('authority-approved').checked;
    displayAuthority(await api('authority/approve', values));
    el('authority-setup').open = false;
    resetConsent();
    feedback('Mandate approved.');
  }, 'submit');
  action('authority-revoke', async () => {
    displayAuthority(await api('authority/revoke', {mandate_id:auth.mandate_id}));
    feedback('Mandate revoked. Resting orders still require cancellation and reconciliation.');
  });
  action('authority-confirm', async () => {
    await api('authority/confirm', {decision_id:auth.proposal_id,confirmed:true});
    await refreshAuthority();
  });

  window.refreshMonitor = async () => {
    const request = ++generation;
    try {
      const data = await api('monitor');
      if (request !== generation) return;
      offline = data.offline;
      const c = data.collection, d = data.discord, q = data.quote;
      if (!initialized) {
        initialized = true;
        el('monitor-enabled').checked = data.monitoring;
        el('monitor-sources').checked = c.enabled;
        el('monitor-discovery').checked = data.discovery;
        el('monitor-symbols').value = data.symbols.join(', ');
        text('monitor-registry', 'Available · ' + data.registry.join(', '));
      }
      text('monitor-health', [offline ? 'Offline' : 'Online', data.model.loaded ? 'Local model ready' : 'Local model unavailable',
        data.monitoring ? 'Monitoring on' : 'Monitoring off'].join(' · '));
      text('monitor-queue', [data.queue + ' waiting', 'oldest ' + data.oldest_seconds + 's', data.model_failures + ' model failures'].join(' · '));
      text('monitor-egress', [offline ? 'External traffic blocked' : c.enabled ? 'Reviewed feeds enabled' : 'Starter feeds disabled',
        data.broker_writes ? 'Broker grant configured' : 'Broker writes disabled', data.live ? 'Live gate enabled' : 'Live disabled'].join(' · '));
      text('monitor-quote', q ? [q.feed, q.venue, q.midpoint + ' ' + q.currency, time(q.observed_at), q.stale ? 'Stale' : 'Recent'].join(' · ') : 'No quote observed');
      el('monitor-feeds').replaceChildren();
      for (const s of c.sources) {
        const row = add(el('monitor-feeds'), 'div', '', 'monitor-feed');
        add(row,'strong',s.name + ' · ' + s.status);
        add(row,'small',['Last success ' + time(s.last_success), s.requests_today + '/' + s.budget + ' requests',
          s.stale ? 'Stale' : 'Recent', s.last_published && 'Latest publication ' + time(s.last_published),
          s.next_due && 'Next poll ' + time(s.next_due), s.gap || ''].filter(Boolean).join(' · '));
      }
      const test = d.test_receipt;
      text('discord-status', [d.state, d.attempts_today + '/' + d.daily_limit + ' attempts', d.pending + ' pending',d.uncertain + ' uncertain',d.message_id && 'Receipt ' + d.message_id,
        d.acknowledged_at && time(d.acknowledged_at), test && 'Latest test', test?.state,
        test?.message_id && 'Receipt ' + test.message_id, test?.acknowledged_at && time(test.acknowledged_at)
      ].filter(Boolean).join(' · '));
      el('discord-test').disabled = offline || !d.enabled;
      el('authority-environment').options[1].disabled = !data.broker_writes;
      el('authority-environment').options[2].disabled = !data.broker_writes || !data.live;
      await refreshAuthority();
    } catch (error) { text('monitor-health', 'Status unavailable. ' + error.message); }
  };
  action('monitor-settings', async () => {
    await api('monitor/settings', {monitoring:el('monitor-enabled').checked, sources:el('monitor-sources').checked,
      discovery:el('monitor-discovery').checked, symbols:symbols('monitor-symbols')});
    await refreshMonitor(true);
    feedback('Monitoring saved.');
  }, 'submit');
  action('monitor-refresh', () => refreshMonitor());
  action('monitor-load', async () => {
    const file = el('monitor-file').files[0];
    if (!file || file.size > 16000) throw new Error('Choose a JSON file up to 16 KB.');
    const result = await api('monitor/import', JSON.parse(await file.text()));
    feedback(result.duplicate ? 'Already imported.' : 'Private import saved.');
    el('monitor-file').value = '';
    await refreshMonitor();
  });
  for (const kind of ['save','disable','test']) {
    action('discord-' + kind, async () => {
      const url = el('discord-url').value.trim();
      el('discord-url').value = '';
      await api('monitor/discord', kind === 'test' ? {test:true} : {url:kind === 'disable' ? null : url});
      await refreshMonitor();
      feedback(kind === 'test' ? 'Test queued.' : 'Delivery settings saved.');
    });
  }

  async function poll() {
    if (!polling) return;
    try {
      if (!document.hidden) await fetchFeed();
    } catch (_) { text('monitor-queue', 'Connection interrupted. Retrying locally…'); }
    if (polling) setTimeout(poll, 800);
  }
  window.addEventListener('DOMContentLoaded', async () => {
    if (!csrfToken()) return;
    polling = true;
    await refreshMonitor(true);
    poll();
    setInterval(() => { if (!document.hidden && !el('monitor-view').hidden && polling) refreshMonitor(); }, 12000);
  });
})();
